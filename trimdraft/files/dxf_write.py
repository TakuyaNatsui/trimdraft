"""DXF（AutoCAD 2004形式）の書き出し。

座標は図面のまま（実寸のmm）で、円弧は折れ線にしない。図枠も図面の座標で書く。
寸法と中心線は、線と文字に分ける。回路の記号はブロックになる。
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace

from ..geometry import (
    SLIVER,
    Arc,
    Chain,
    Line,
    Point,
    bbox_of,
    contains,
    intersections,
    overlaps,
)
from ..model import (
    BLACK,
    DASHES,
    SYMBOLS,
    CenterLine,
    CenterMark,
    Dimension,
    Document,
    Picture,
    PresetShape,
    Shape,
    SymbolShape,
    Text,
    TextShape,
    WireShape,
    dot_pictures,
    picture_of,
    sheet_pictures,
)
from .aci import color_of, nearest
from .errors import FileError

VERSION = "AC1018"
CODEPAGE = "cp932"  # 日本語のCADで、昔から使われている文字コード
FONT = "msgothic.ttc"
LINETYPES = {  # 線種の名前。多くのCADに、同じ名前の線種がある
    "solid": "Continuous",
    "dash": "DASHED",
    "dot": "DOT",
    "chain": "CENTER",
    "chain2": "PHANTOM",
}
# 使える線の太さ [1/100 mm]
WEIGHTS = (
    0, 5, 9, 13, 15, 18, 20, 25, 30, 35, 40, 50, 53, 60, 70, 80, 90, 100, 106, 120, 140, 158, 200, 211,
)  # fmt: skip
# ハッチングの模様。CADに標準である模様の名前、回す角度、線の角度
PATTERNS = {
    (45,): ("ANSI31", 0),
    (135,): ("ANSI31", 90),
    (45, 135): ("ANSI37", 0),
}
PATTERN_PITCH = 3.175  # 標準の模様の、線の間隔 [mm]

SHAPES, FACES, NOTES = "図形", "塗りとハッチング", "寸法"
CENTERS, TEXTS, WIRES, PARTS, FRAME = "中心線", "文字", "配線", "記号", "図枠"


@dataclass(frozen=True)
class _Pen:
    """線の書式。colorがNoneなら、ブロックを置くときの書式に従う。"""

    layer: str
    color: str | None = None
    width: float = 0.0  # 用紙の上のmm
    dash: str = "solid"
    stretch: float = 1.0  # 破線の長さの倍率


def to_dxf(doc: Document) -> bytes:
    if doc.bounds is None:
        raise FileError("図形がありません")
    return _Writer(doc).file().encode(CODEPAGE)


class _Writer:
    MODEL, PAPER = "1F", "1B"  # モデル空間とペーパー空間のハンドル

    def __init__(self, doc: Document) -> None:
        self.doc = doc
        self.unit = doc.sheet.unit
        self.lines: list[str] = []
        self.owner = self.MODEL
        self.layers = {"0"}
        self.blocks: dict[str, str] = {}  # 使った記号の名前と、そのハンドル
        self._handle = 0x100
        # 背景のある文字の、重なり順と範囲
        self._covers = [
            (i, Chain(s.curves, True))
            for i, s in enumerate(doc.shapes)
            if isinstance(s, TextShape) and s.style.fill
        ]

    # --- 値の書き方 ---

    def put(self, *pairs: tuple[int, object]) -> None:
        for code, value in pairs:
            text = _number(value) if isinstance(value, float) else str(value)
            self.lines.append(f"{code}\n{text}\n")

    def point(self, p: Point, code: int = 10, flat: bool = False) -> None:
        self.put((code, float(p[0])), (code + 10, float(p[1])))
        if not flat:
            self.put((code + 20, 0.0))

    def handle(self) -> str:
        self._handle += 1
        return f"{self._handle:X}"

    # --- ファイル全体 ---

    def file(self) -> str:
        entities = self._captured(self._entities)
        blocks = self._captured(self._blocks)
        tables = self._captured(self._tables)
        self.lines = []
        self._header()
        for name, body in (
            ("CLASSES", []),
            ("TABLES", tables),
            ("BLOCKS", blocks),
            ("ENTITIES", entities),
            ("OBJECTS", self._captured(self._objects)),
        ):
            self.put((0, "SECTION"), (2, name))
            self.lines += body
            self.put((0, "ENDSEC"))
        self.put((0, "EOF"))
        return "".join(self.lines)

    def _captured(self, write) -> list[str]:
        """writeが書く行を、別に取っておく。"""
        kept, self.lines = self.lines, []
        write()
        kept, self.lines = self.lines, kept
        return kept

    def _header(self) -> None:
        x0, y0, x1, y1 = self.doc.bounds
        self.put((0, "SECTION"), (2, "HEADER"))
        self.put((9, "$ACADVER"), (1, VERSION), (9, "$DWGCODEPAGE"), (3, "ANSI_932"))
        self.put((9, "$INSBASE"))
        self.point((0.0, 0.0))
        self.put((9, "$EXTMIN"))
        self.point((x0, y0))
        self.put((9, "$EXTMAX"))
        self.point((x1, y1))
        self.put((9, "$LTSCALE"), (40, 1.0))
        self.put((9, "$HANDSEED"), (5, "FFFFF"))
        self.put((9, "$MEASUREMENT"), (70, 1), (9, "$INSUNITS"), (70, 4))
        self.put((9, "$LWDISPLAY"), (290, 1))  # 線の太さを表示する
        self.put((0, "ENDSEC"))

    # --- 表 ---

    def _tables(self) -> None:
        self._table("VPORT", [("*Active", self._view)])
        self._table("LTYPE", [
            ("ByBlock", lambda: self._linetype("", ())),
            ("ByLayer", lambda: self._linetype("", ())),
            *(
                (name, lambda dash=dash: self._linetype(dash, DASHES[dash]))
                for dash, name in LINETYPES.items()
            ),
        ])  # fmt: skip
        self._table("LAYER", [(name, self._layer) for name in sorted(self.layers)])
        self._table("STYLE", [("Standard", self._font)])
        self._table("VIEW", [])
        self._table("UCS", [])
        self._table("APPID", [("ACAD", lambda: self.put((70, 0)))])
        self._table("DIMSTYLE", [("Standard", lambda: self.put((70, 0)))])
        records = [("*Model_Space", self.MODEL), ("*Paper_Space", self.PAPER), *self.blocks.items()]
        self._table(
            "BLOCK_RECORD", [(name, lambda: self.put((340, "0"))) for name, _ in records],
            [handle for _, handle in records],
        )  # fmt: skip

    RECORDS = {
        "VPORT": "Viewport", "LTYPE": "Linetype", "LAYER": "Layer", "STYLE": "TextStyle",
        "APPID": "RegApp", "DIMSTYLE": "DimStyle", "BLOCK_RECORD": "Block",
    }  # fmt: skip

    def _table(self, name: str, rows: Sequence, handles: Sequence[str] | None = None) -> None:
        table = self.handle()
        self.put((0, "TABLE"), (2, name), (5, table), (330, "0"), (100, "AcDbSymbolTable"))
        self.put((70, len(rows)))
        if name == "DIMSTYLE":
            self.put((100, "AcDbDimStyleTable"), (71, 0))
        for i, (key, write) in enumerate(rows):
            handle = handles[i] if handles else self.handle()
            # 寸法スタイルだけは、5番がほかの意味に使われている
            self.put((0, name), (105 if name == "DIMSTYLE" else 5, handle), (330, table))
            self.put((100, "AcDbSymbolTableRecord"))
            self.put((100, f"AcDb{self.RECORDS[name]}TableRecord"), (2, key))
            write()
        self.put((0, "ENDTAB"))

    def _view(self) -> None:
        """開いたときに、図面全体が見えるようにする。"""
        x0, y0, x1, y1 = self.doc.bounds
        height = max(y1 - y0, (x1 - x0) / 1.6, 1.0) * 1.1
        self.put((70, 0))
        self.point((0.0, 0.0), 10, flat=True)
        self.point((1.0, 1.0), 11, flat=True)
        self.point(((x0 + x1) / 2, (y0 + y1) / 2), 12, flat=True)
        self.point((0.0, 0.0), 13, flat=True)
        self.point((10.0, 10.0), 14, flat=True)
        self.point((10.0, 10.0), 15, flat=True)
        self.put((16, 0.0), (26, 0.0), (36, 1.0), (17, 0.0), (27, 0.0), (37, 0.0))
        self.put((40, height), (41, 1.6), (42, 50.0), (43, 0.0), (44, 0.0), (50, 0.0), (51, 0.0))
        self.put((71, 0), (72, 100), (73, 1), (74, 3), (75, 0), (76, 0), (77, 0), (78, 0))

    def _linetype(self, description: str, dash: Sequence[float]) -> None:
        self.put((70, 0), (3, description), (72, 65), (73, len(dash)), (40, float(sum(dash))))
        for i, length in enumerate(dash):
            self.put((49, float(-length if i % 2 else length)), (74, 0))

    def _layer(self) -> None:
        self.put((70, 0), (62, 7), (6, "Continuous"), (370, -3))

    def _font(self) -> None:
        self.put((70, 0), (40, 0.0), (41, 1.0), (50, 0.0), (71, 0), (42, 2.5), (3, FONT), (4, ""))

    def _objects(self) -> None:
        root, groups = self.handle(), self.handle()
        for handle, owner in ((root, "0"), (groups, root)):
            self.put((0, "DICTIONARY"), (5, handle), (330, owner), (100, "AcDbDictionary"), (281, 1))
            if handle == root:
                self.put((3, "ACAD_GROUP"), (350, groups))

    # --- ブロック ---

    def _blocks(self) -> None:
        for name, record in (("*Model_Space", self.MODEL), ("*Paper_Space", self.PAPER)):
            self._block(name, record)
        for name, record in self.blocks.items():
            self._block(name, record, _symbol_name(name))

    def _block(self, name: str, record: str, symbol: str | None = None) -> None:
        self.owner = record
        self._common("BLOCK", "0")
        self.put((100, "AcDbBlockBegin"), (2, name), (70, 0))
        self.point((0.0, 0.0))
        self.put((3, name), (1, ""))
        if symbol:
            # 画層0に、色も線の太さもブロックに従うように書くと、置いたときの書式になる
            pen = _Pen("0")
            for chain in SYMBOLS[symbol].lines:
                self._chain(chain, pen)
            for chain in SYMBOLS[symbol].solids:
                self._solid([chain], pen)
        self._common("ENDBLK", "0")
        self.put((100, "AcDbBlockEnd"))

    # --- 図形 ---

    def _entities(self) -> None:
        for p in sheet_pictures(self.doc):
            self._picture(p, FRAME)
        for i, s in enumerate(self.doc.shapes):
            self._shape(s, [c for k, c in self._covers if k > i])
        for p in dot_pictures(self.doc):
            self._solid(p.loops, _Pen(WIRES, p.fill))

    def _shape(self, s: Shape, covers: Sequence[Chain]) -> None:
        picture = picture_of(s, self.unit, exact=True)
        if isinstance(s, SymbolShape):
            self._insert(s)
            # 文字とその上の線は、記号を回しても回らないので、ブロックには入れない
            picture = Picture(lines=s.bars, texts=picture.texts, stroke=picture.stroke, width=picture.width)
        elif isinstance(s, TextShape):
            if s.style.fill and s.style.fill != "#ffffff":
                self._solid([picture.frame], _Pen(FACES, s.style.fill))
            if "\n" in s.content:
                self._paragraph(s)
                return
        elif not s.closed and covers:
            # 背景のある文字に隠れる部分を切り取る。隠すための面は、黒い背景では使えない
            lines = tuple(part for c in picture.lines for part in _uncovered(c, covers))
            picture = replace(picture, lines=lines)
        elif isinstance(s, PresetShape) and s.name == "ellipse":
            self._faces(picture)
            if s.style.stroke:
                self._ellipse(s)
            return
        self._picture(picture, _layer_of(s), s.style.dash)

    def _picture(self, p: Picture, layer: str, dash: str = "solid") -> None:
        self._faces(p)
        if not p.stroke:
            return
        pen = self._pen(p, layer, dash)
        for chain in (*p.loops, *p.lines):
            self._chain(chain, pen)
        for head in p.heads:
            if head.filled:
                self._solid([head.outline], pen)
            else:
                self._chain(head.outline, replace(pen, dash="solid"))
        for text in p.texts:
            self._text(text, _Pen(TEXTS if layer == PARTS else layer, p.stroke))

    def _pen(self, p: Picture, layer: str, dash: str) -> _Pen:
        # 線種は、太さ1mmのときの長さで決めてある
        return _Pen(layer, p.stroke, p.width / self.unit, dash, p.width)

    def _faces(self, p: Picture) -> None:
        if p.fill and p.loops:
            self._solid(p.loops, _Pen(FACES, p.fill))
        if p.hatch:
            pen = _Pen(FACES, p.hatch.color, p.hatch.width / self.unit)
            self._hatch(p.loops, pen, p.hatch.angles, p.hatch.pitch)

    # --- 図形の要素 ---

    def _common(self, kind: str, layer: str) -> None:
        self.layers.add(layer)
        self.put((0, kind), (5, self.handle()), (330, self.owner), (100, "AcDbEntity"), (8, layer))

    def _begin(self, kind: str, pen: _Pen, subclass: str) -> None:
        self._common(kind, pen.layer)
        if pen.color is None:
            self.put((6, "ByBlock"), (62, 0), (370, -2))
        else:
            weight = min(WEIGHTS, key=lambda w: abs(w - pen.width * 100)) if pen.width else -3
            self.put((6, LINETYPES[pen.dash]), (62, nearest(pen.color)), (370, weight))
            if pen.dash != "solid":
                self.put((48, float(pen.stretch)))
            if pen.color != BLACK and color_of(nearest(pen.color)) != pen.color:
                self.put((420, int(pen.color[1:], 16)))
        self.put((100, subclass))

    def _chain(self, chain: Chain, pen: _Pen) -> None:
        c = chain.curves[0]
        if len(chain.curves) > 1:
            points = _vertices(chain)
            self._begin("LWPOLYLINE", pen, "AcDbPolyline")
            self.put((90, len(points)), (70, int(chain.closed)), (43, 0.0))
            self._bulged(points)
        elif isinstance(c, Line):
            self._begin("LINE", pen, "AcDbLine")
            self.point(c.p0)
            self.point(c.p1, 11)
        elif c.full:
            self._begin("CIRCLE", pen, "AcDbCircle")
            self.point(c.center)
            self.put((40, float(c.radius)))
        else:
            self._begin("ARC", pen, "AcDbCircle")
            self.point(c.center)
            start = c.angle if c.sweep > 0 else c.angle + c.sweep
            angles = (math.degrees(a) % 360 for a in (start, start + abs(c.sweep)))
            self.put((40, float(c.radius)), (100, "AcDbArc"), *zip((50, 51), angles))

    def _bulged(self, points: Sequence[tuple[Point, float]], always: bool = False) -> None:
        for p, bulge in points:
            self.point(p, flat=True)
            if bulge or always:
                self.put((42, float(bulge)))

    def _ellipse(self, s: PresetShape) -> None:
        a, b, turn = s.width / 2, s.height / 2, s.angle
        if b > a:
            a, b, turn = b, a, turn + math.pi / 2
        self._begin("ELLIPSE", self._pen(picture_of(s, self.unit), SHAPES, s.style.dash), "AcDbEllipse")
        self.point(s.center)
        self.point((a * math.cos(turn), a * math.sin(turn)), 11)
        self.put((210, 0.0), (220, 0.0), (230, 1.0), (40, b / a), (41, 0.0), (42, math.tau))

    def _solid(self, loops: Sequence[Chain], pen: _Pen) -> None:
        """塗った面。3角形と4角形の1つだけなら、どのCADでも読めるSOLIDにする。"""
        pen = replace(pen, dash="solid", width=0.0)
        loops = [loop for loop in loops if loop.encloses]
        if not loops:
            return
        first, *rest = loops
        if rest or len(first.curves) > 4 or any(isinstance(c, Arc) for c in first.curves):
            self._hatch(loops, pen)
            return
        a, b, c, *d = (x.p0 for x in first.curves)
        self._begin("SOLID", pen, "AcDbTrace")
        for i, p in enumerate((a, b, *(d or [c]), c)):  # 3点目と4点目は、逆の順に並べる
            self.point(p, 10 + i)

    def _hatch(
        self, loops: Sequence[Chain], pen: _Pen, angles: Sequence[float] = (), pitch: float = 0.0
    ) -> None:
        """anglesがなければ、塗りつぶす。"""
        loops = [loop for loop in loops if loop.encloses]
        if not loops:
            return
        name, turn = PATTERNS[tuple(round(math.degrees(a)) for a in angles)] if angles else ("SOLID", 0)
        self._begin("HATCH", pen, "AcDbHatch")
        self.point((0.0, 0.0))
        self.put((210, 0.0), (220, 0.0), (230, 1.0))
        self.put((2, name), (70, int(not angles)), (71, 0), (91, len(loops)))
        for i, loop in enumerate(loops):
            points = _vertices(loop)
            self.put((92, 18 if i else 3), (72, 1), (73, 1), (93, len(points)))
            self._bulged(points, always=True)
            self.put((97, 0))
        self.put((75, 0), (76, 1))
        if angles:
            self.put((52, float(turn)), (41, pitch / PATTERN_PITCH), (77, 0), (78, len(angles)))
            for a in angles:
                self.put((53, math.degrees(a)), (43, 0.0), (44, 0.0))
                self.put((45, -pitch * math.sin(a)), (46, pitch * math.cos(a)), (79, 0))
        self.put((98, 1))
        self.point(loops[0].p0, flat=True)

    def _insert(self, s: SymbolShape) -> None:
        name = f"DT_{s.name.upper()}"
        if name not in self.blocks:
            self.blocks[name] = self.handle()
        pen = _Pen(PARTS, s.style.stroke, s.style.width, s.style.dash, s.style.width * self.unit)
        self._begin("INSERT", pen, "AcDbBlockReference")
        self.put((2, name))
        self.point(s.center)
        self.put((41, float(-s.scale if s.flip else s.scale)), (42, float(s.scale)), (43, float(s.scale)))
        self.put((50, math.degrees(s.angle)))

    def _text(self, t: Text, pen: _Pen) -> None:
        self._begin("TEXT", pen, "AcDbText")
        self.point(t.at)
        self.put((40, float(t.height)), (1, _escaped(t.content)), (50, math.degrees(t.angle)))
        self.put((7, "Standard"), (72, ("left", "center", "right").index(t.align)))
        self.point(t.at, 11)
        self.put((100, "AcDbText"), (73, 0))

    def _paragraph(self, s: TextShape) -> None:
        """2行以上の文字。"""
        self._begin("MTEXT", _Pen(TEXTS, s.style.stroke), "AcDbMText")
        self.point(s.at)
        self.put((40, s.height * self.unit), (41, 0.0), (71, 4 + s.ALIGNS.index(s.align)), (72, 1))
        text = re.sub(r"([\\{}])", r"\\\1", s.content)
        text = re.sub("%(?=%)", "%{}", text)  # %%で始まる書き方と区別する
        text = _escaped(text).replace("\n", "\\P")
        while len(text) > 125:  # 1つの値は250バイトまで
            self.put((3, text[:125]))
            text = text[125:]
        self.put((1, text), (7, "Standard"), (50, math.degrees(s.angle)))
        self.put((73, 2), (44, 1.8 * 3 / 5))  # 行の間隔は、文字の高さの5/3倍が基準


def _layer_of(s: Shape) -> str:
    for kinds, layer in (
        (Dimension, NOTES),
        ((CenterMark, CenterLine), CENTERS),
        (TextShape, TEXTS),
        (WireShape, WIRES),
        (SymbolShape, PARTS),
    ):
        if isinstance(s, kinds):
            return layer
    return SHAPES


def _symbol_name(block: str) -> str:
    return block.removeprefix("DT_").lower()


def _number(v: float) -> str:
    text = f"{v:.9f}".rstrip("0")
    return "0.0" if text == "-0." else text + "0" * text.endswith(".")


def _escaped(text: str) -> str:
    """CADが特別な意味に読む文字と、文字コードにない文字を書き換える。"""
    if "%%" in text:
        text = text.replace("%", "%%%")
    return "".join(map(_encoded, text.replace("^", "^ ")))


def _encoded(c: str) -> str:
    try:
        c.encode(CODEPAGE)
    except UnicodeEncodeError:
        raw = c.encode("utf-16-be")
        return "".join(f"\\U+{raw[i : i + 2].hex().upper()}" for i in range(0, len(raw), 2))
    return c


def _vertices(chain: Chain) -> list[tuple[Point, float]]:
    """頂点と、次の頂点までのふくらみ（中心角の1/4の正接）。"""
    result = []
    for c in chain.curves:
        if isinstance(c, Line):
            result.append((c.p0, 0.0))
            continue
        count = 1 if abs(c.sweep) <= math.pi else 2
        bulge = math.tan(c.sweep / count / 4)
        result += ((c.point(i / count), bulge) for i in range(count))
    return result if chain.closed else [*result, (chain.p1, 0.0)]


def _uncovered(chain: Chain, covers: Iterable[Chain]) -> list[Chain]:
    """開いた線のうち、coversの面に隠れない部分。"""
    box = bbox_of([p for c in chain.curves for p in (c.bbox[:2], c.bbox[2:])])
    near = [c for c in covers if overlaps(box, bbox_of([x.p0 for x in c.curves]), 0.0)]
    cuts = chain.distinct(
        chain.position(i, p)
        for i, a in enumerate(chain.curves)
        for cover in near
        for b in cover.curves
        for p in intersections(a, b)
    )
    ends = zip([0.0, *cuts], [*cuts, chain.length])
    parts = [chain.sub(a, b) for a, b in ends if b - a > SLIVER] if cuts else [chain]
    return [x for x in parts if not any(contains([c], x.sub(0, x.length / 2).p1) for c in near)]
