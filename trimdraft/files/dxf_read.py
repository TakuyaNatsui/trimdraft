"""DXFの読み込み。

モデル空間の2次元の要素を、図形に直す。ブロックは、置いてある向きと大きさで線に分ける。
寸法は、ファイルに入っている見た目のとおりの線と文字にする。
"""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from unicodedata import east_asian_width

from ..geometry import (
    TOL,
    Arc,
    Chain,
    Curve,
    Line,
    Motion,
    Point,
    bbox_of,
    combine,
    dist,
    nurbs,
    tangent_arc,
)
from ..model import (
    BLACK,
    SCALES,
    SIZES,
    CurveShape,
    Dimension,
    Document,
    LinearDim,
    PresetShape,
    RadialDim,
    RegionShape,
    Shape,
    Sheet,
    Style,
    TextShape,
    as_rect,
    shape_from_chain,
    shapes_from_regions,
)
from .aci import color_of
from .affine import Affine
from .dxf_tags import Entity, Unreadable, parse, plain_paragraph, plain_text, section
from .errors import FileError

UNITS = {  # 長さの単位の番号と、mmに直す倍率
    1: ("インチ", 25.4),
    2: ("フィート", 304.8),
    5: ("cm", 10.0),
    6: ("m", 1000.0),
    8: ("マイクロインチ", 2.54e-5),
    9: ("ミル", 0.0254),
    10: ("ヤード", 914.4),
    13: ("μm", 1e-3),
    14: ("dm", 100.0),
}
DEFAULT_WIDTH = 0.25  # 太さが「既定」の線 [mm]
MAX_DEPTH = 20  # ブロックの入れ子の深さ
MAX_SHAPES = 100_000
MAX_ENTITIES = 1_000_000  # ブロックの中も含めて調べる、要素の数

# 図形にならないので、読めなかった数に含めない要素
SILENT = {"VIEWPORT", "ATTDEF", "SECTION", "ENDSEC", "EOF"}
NAMES = {
    "POINT": "点",
    "MULTILEADER": "引出線",
    "LEADER": "引出線",
    "DIMENSION": "寸法",
    "HATCH": "ハッチング",
    "INSERT": "ブロック",
    "TOLERANCE": "幾何公差",
    "IMAGE": "画像",
    "OLE2FRAME": "埋め込み",
    "WIPEOUT": "ワイプアウト",
    "XLINE": "構築線",
    "RAY": "放射線",
    "MLINE": "マルチライン",
    "3DSOLID": "3次元の立体",
    "3DFACE": "3次元の面",
    "REGION": "リージョン",
    "SPLINE": "スプライン",
    "TEXT": "文字",
    "MTEXT": "文字",
}


@dataclass(frozen=True)
class Imported:
    doc: Document
    note: str  # 読み込んだ結果の説明


@dataclass(frozen=True)
class _Place:
    """ブロックを置いた位置と、中の要素が受け継ぐ書式。"""

    map: Affine
    layer: str = "0"
    color: str = BLACK
    width: float = DEFAULT_WIDTH
    dash: str = "solid"
    within: tuple[str, ...] = ()  # 外側から順に、いま中にいるブロックの名前


def from_dxf(data: bytes) -> Imported:
    return _Reader(parse(data)).read()


class _Reader:
    def __init__(self, entities: list[Entity]) -> None:
        tables = list(section(entities, "TABLES"))
        self.layers = {e.name(2): e for e in tables if e.kind == "LAYER"}
        self.linetypes = {e.name(2): _dash_of(e) for e in tables if e.kind == "LTYPE"}
        self.header = {}
        for e in section(entities, "HEADER"):
            self.header = {a[1]: b[1] for a, b in zip(e.tags, e.tags[1:]) if a[0] == 9}
        self.blocks: dict[str, tuple[Entity, list[Entity]]] = {}
        for e in section(entities, "BLOCKS"):
            if e.kind == "BLOCK":
                self.blocks[e.name(2)] = current = (e, [])
            elif e.kind != "ENDBLK" and self.blocks:
                current[1].append(e)
        self.entities = list(section(entities, "ENTITIES"))

    def read(self) -> Imported:
        notes = []
        model = [e for e in self.entities if e.text(67).strip() != "1"]
        self._read_all(model)
        if not self.shapes and len(model) < len(self.entities):  # レイアウトにだけ描かれている
            self._read_all([e for e in self.entities if e.text(67).strip() == "1"])
            notes.append("レイアウトから読み込みました")
        if name := UNITS.get(self._unit(), ("", 1.0))[0]:
            notes.append(f"{name}をmmに換算しました")
        if self.sheet.unit > 1:
            notes.append(f"大きさに合わせて尺度を{self.sheet.scale}にしました")
        if self.skipped:
            items = "、".join(f"{NAMES.get(k, k)} {n}個" for k, n in self.skipped.most_common(6))
            notes.append(f"読めなかった要素: {items}{' など' if len(self.skipped) > 6 else ''}")
        if self.hidden:
            notes.append(f"非表示の要素 {self.hidden}個は除きました")
        if not self.shapes:
            raise FileError("。".join(["読み込める図形がありません", *notes]))
        shapes = tuple(replace(s, id=i) for i, s in enumerate(self.shapes, 1))
        doc = Document(shapes, len(shapes) + 1).with_sheet(self.sheet)
        return Imported(doc, "。".join([f"{len(shapes)}個の図形を読み込みました", *notes]))

    def _read_all(self, entities: Sequence[Entity]) -> None:
        self._read_at(Sheet(), entities)
        sheet = _fitting_sheet(self.shapes)
        if sheet != self.sheet:  # 文字の高さなどは用紙の上の長さで持つので、尺度に合わせて読み直す
            self._read_at(sheet, entities)

    def _read_at(self, sheet: Sheet, entities: Sequence[Entity]) -> None:
        self.sheet = sheet
        self.shapes: list[Shape] = []
        self.skipped: Counter[str] = Counter()  # 読めなかった要素の種類と数
        self.hidden = 0
        self.count = 0
        scale = UNITS.get(self._unit(), ("", 1.0))[1]
        for e in entities:
            self.add(e, _Place(Affine((scale, 0.0), (0.0, scale))))

    def _unit(self) -> int:
        try:
            return int(self.header.get("$INSUNITS", "0"))
        except ValueError:
            return 0

    # --- 要素ごとの処理 ---

    def add(self, e: Entity, place: _Place) -> None:
        self.count += 1
        if self.count > MAX_ENTITIES or len(self.shapes) > MAX_SHAPES:
            raise FileError(f"図形が多すぎるため読み込めません（上限{MAX_SHAPES // 10000}万個）")
        if e.kind in SILENT or e.name(8) == "DEFPOINTS":  # 印刷されない、寸法の補助の点など
            return
        read = self.READERS.get(e.kind)
        try:
            if self._hidden(e, place):
                self.hidden += 1
            elif read is None:
                raise Unreadable(e.kind)
            else:
                read(self, e, place)
        except FileError:
            raise
        except (ValueError, ArithmeticError):  # ShapeErrorなども含む
            self.skipped[e.kind] += 1

    def _layer(self, e: Entity, place: _Place) -> str:
        """画層0にあるブロックの中の要素は、ブロックを置いた画層にあるとみなす。"""
        name = e.name(8) or "0"
        return place.layer if name == "0" else name

    def _hidden(self, e: Entity, place: _Place) -> bool:
        if e.text(60).strip() == "1":
            return True
        layer = self.layers.get(self._layer(e, place))
        if layer is None:
            return False
        off = layer.integer(62, 7) < 0 and e.kind != "INSERT"  # ブロックの中身は、それぞれの画層による
        return off or bool(layer.integer(70) & 1)

    def _style(self, e: Entity, place: _Place) -> Style:
        layer = self.layers.get(self._layer(e, place), Entity("LAYER", []))
        index = e.integer(62, 256)
        if 420 in e:
            color = _true_color(e)
        elif index == 0:
            color = place.color
        elif 1 <= index <= 255:
            color = _shown(index)
        elif 420 in layer:
            color = _true_color(layer)
        else:
            color = _shown(abs(layer.integer(62, 7)) % 256)
        weight = e.integer(370, -1)
        if weight == -1:
            weight = layer.integer(370, -3)
        width = place.width if weight == -2 else DEFAULT_WIDTH if weight < 0 else max(weight, 5) / 100
        name = e.name(6) or "BYLAYER"
        if name == "BYLAYER":
            name = layer.name(6)
        dash = place.dash if name == "BYBLOCK" else self.linetypes.get(name, "solid")
        return Style(color, width, dash)

    # --- 図形を加える ---

    def _put(self, shape: Shape, style: Style) -> None:
        self.shapes.append(shape.with_style(style))

    def _line(self, curves: Sequence[Curve], closed: bool, style: Style, place: _Place) -> None:
        """つながった線。長さが0なら何もしない。"""
        if chain := _chain(place.map.curves(curves), closed):
            if chain.closed:
                self._put(as_rect(chain) or shape_from_chain(chain), style)
            else:
                stroke = BLACK if style.stroke == "#ffffff" else style.stroke  # 白い紙に見えるように
                self._put(shape_from_chain(chain), replace(style, stroke=stroke))

    def _write(
        self, content: str, at: Point, height: float, angle: float, align: str, e: Entity, place: _Place
    ) -> None:
        """atは、上下の真ん中で、左右はalignで示した位置。angleはラジアン。"""
        content = TextShape.cleaned(content)
        if not content.strip():
            return
        along = place.map.turned((math.cos(angle), math.sin(angle)))
        up = place.map.turned((-math.sin(angle), math.cos(angle)))
        turn = complex(*along) / math.hypot(*along)
        low, high = TextShape.HEIGHTS
        height = min(max(height * math.hypot(*up) / self.sheet.unit, low), high)
        text = TextShape((0.0, 0.0), content, height, align=align)
        style = Style(self._style(e, place).stroke)
        if style.stroke == "#ffffff":
            style = Style()
        turned = text.transformed(Motion(turn, 0j))  # 逆さや裏返しに置いた文字も、読める向きにする
        self._put(replace(turned, at=place.map(at)), style)

    # --- 線 ---

    def _read_line(self, e: Entity, place: _Place) -> None:
        self._line([Line(e.point(), e.point(11))], False, self._style(e, place), place)

    def _read_circle(self, e: Entity, place: _Place) -> None:
        r = e.number(40)
        if r <= 0:
            raise Unreadable("半径が0以下の円")
        shaped = _facing(e, place).map.after(Affine((r, 0.0), (0.0, r), e.point()))
        self._oval(shaped, self._style(e, place))

    def _oval(self, m: Affine, style: Style) -> None:
        """原点を中心とする半径1の円を、mで写した円か楕円。"""
        (ux, uy), (vx, vy) = m.u, m.v
        w, h = 2 * math.hypot(ux, uy), 2 * math.hypot(vx, vy)
        if abs(w - h) > TOL and abs(ux * vx + uy * vy) <= 1e-9 * w * h:
            self._put(PresetShape("ellipse", m.shift, w, h, math.atan2(uy, ux)), style)
        else:
            self._line([Arc((0.0, 0.0), 1.0, 0.0, math.tau)], True, style, _Place(m))

    def _read_arc(self, e: Entity, place: _Place) -> None:
        start = e.number(50)
        sweep = (e.number(51) - start) % 360 or 360
        arc = Arc(e.point(), e.number(40), math.radians(start), math.radians(sweep))
        self._line([arc], sweep == 360, self._style(e, place), _facing(e, place))

    def _read_ellipse(self, e: Entity, place: _Place) -> None:
        a, b = e.point(11)
        ratio = -e.number(40) if e.number(230, 1.0) < 0 else e.number(40)
        # 半径1の円を、楕円に引き伸ばす写し方
        shaped = place.map.after(Affine((a, b), (-b * ratio, a * ratio), e.point()))
        start = e.number(41, 0.0)
        sweep = (e.number(42, math.tau) - start) % math.tau
        style = self._style(e, place)
        if min(sweep, math.tau - sweep) > 1e-9:
            self._line([Arc((0.0, 0.0), 1.0, start, sweep)], False, style, _Place(shaped))
        else:
            self._oval(shaped, style)

    def _read_lwpolyline(self, e: Entity, place: _Place) -> None:
        points: list[Point] = []
        bulges: list[float] = []
        for code, value in e.tags:
            if code == 10:
                points.append((float(value), 0.0))
                bulges.append(0.0)
            elif code == 20 and points:
                points[-1] = points[-1][0], float(value)
            elif code == 42 and points:
                bulges[-1] = float(value)
        style = self._wide(e.number(43, 0.0), e, place)
        self._line(*_polyline(points, bulges, bool(e.integer(70) & 1)), style, _facing(e, place))

    def _read_polyline(self, e: Entity, place: _Place) -> None:
        flags = e.integer(70)
        if flags & (16 | 64):
            raise Unreadable("3次元の網目")
        vertices = [v for v in e.children if not v.integer(70) & 16]  # 曲線の制御点は除く
        points = [v.point() for v in vertices]
        bulges = [v.number(42, 0.0) for v in vertices]
        style = self._wide(e.number(40, 0.0), e, place)
        self._line(*_polyline(points, bulges, bool(flags & 1)), style, _facing(e, place))

    def _wide(self, width: float, e: Entity, place: _Place) -> Style:
        """幅のあるポリラインは、その太さの線にする。"""
        style = self._style(e, place)
        width *= math.hypot(*place.map.v) / self.sheet.unit
        return replace(style, width=min(width, 100.0)) if width > 0.01 else style

    def _read_spline(self, e: Entity, place: _Place) -> None:
        style, m = self._style(e, place), place.map
        flags = e.integer(70)
        flat = _Place(Affine())  # 点を先に写しておく
        if controls := [m(p) for p in e.points()]:
            curves = nurbs(e.integer(71), e.numbers(40), controls, e.numbers(41))
            self._line(curves, bool(flags & 1), style, flat)
            return
        points = [m(p) for p in e.points(11)]
        points = [p for i, p in enumerate(points) if i == 0 or dist(p, points[i - 1]) > 1e-3]
        closed = len(points) > 3 and dist(points[0], points[-1]) <= 1e-3
        if len(points) == 2:
            self._line([Line(*points)], False, style, flat)
        else:
            self._put(CurveShape(tuple(points[:-1] if closed else points), closed), style)

    def _read_leader(self, e: Entity, place: _Place) -> None:
        style = self._style(e, place)
        if e.integer(71, 1):
            style = replace(style, start="arrow")
        points = e.points()
        self._line(*_polyline(points, [0.0] * len(points), False), style, place)

    # --- 面 ---

    def _read_solid(self, e: Entity, place: _Place) -> None:
        a, b, c = e.point(), e.point(11), e.point(12)
        d = e.point(13) if 13 in e else c
        curves, _ = _polyline([a, b, d, c], [0.0] * 4, True)
        color = self._style(e, place).stroke
        self._line(curves, True, Style(stroke=None, fill=color), _facing(e, place))

    def _read_hatch(self, e: Entity, place: _Place) -> None:
        loops, angles = _hatch_data(e)
        if e.integer(75) == 2:  # 中の島を無視する
            loops = [loop for loop in loops if loop[0] & 1] or loops
        m = _facing(e, place).map
        chains = [_chain(m.curves(curves), True) for _, curves in loops]
        if not chains or not all(c and c.closed for c in chains):
            raise Unreadable("境界が閉じていません")
        parts = [as_rect(c) or shape_from_chain(c) for c in chains]
        shapes = parts
        if len(parts) > 1:
            shapes = shapes_from_regions(combine([chains], "union").regions, [RegionShape(tuple(parts))])
        if e.integer(70, 1):
            style = Style(stroke=None, fill=self._style(e, place).stroke)
        else:
            hatch = _hatch_of([m.turned((math.cos(a), math.sin(a))) for a in angles])
            style = Style(stroke=None, hatch=hatch)
        for shape in shapes:
            self._put(shape, style)

    # --- 文字 ---

    def _read_text(self, e: Entity, place: _Place) -> None:
        if e.kind == "ATTRIB" and e.integer(70) & 1:  # 表示しない属性
            return
        across, along = e.integer(72), e.integer(74 if e.kind == "ATTRIB" else 73)
        height, angle, at = e.number(40), math.radians(e.number(50, 0.0)), e.point()
        if across in (3, 5) and 11 in e:  # 2点の間に収める
            end = e.point(11)
            angle = math.atan2(end[1] - at[1], end[0] - at[0])
            at = (at[0] + end[0]) / 2, (at[1] + end[1]) / 2
        elif (across or along) and 11 in e:
            at = e.point(11)
        # 文字の下端・最下部・真ん中・上端のどれを示す点かに応じて、真ん中の位置に直す
        rise = 0.0 if across == 4 else {0: 0.5, 1: 0.8, 3: -0.5}.get(along, 0.0) * height
        at = at[0] - math.sin(angle) * rise, at[1] + math.cos(angle) * rise
        align = {0: "left", 2: "right"}.get(across, "center")
        self._write(plain_text(e.text(1)), at, height, angle, align, e, _facing(e, place))

    def _read_mtext(self, e: Entity, place: _Place) -> None:
        content = plain_paragraph("".join(v for c, v in e.tags if c in (1, 3)))
        height = e.number(40)
        content = _wrapped(TextShape.cleaned(content), e.number(41, 0.0) / height)
        angle = math.radians(e.number(50, 0.0))
        if 11 in e:
            x, y = e.point(11)
            angle = math.atan2(y, x)
        corner = e.integer(71, 1) - 1  # 左上から右下へ数えた、9つの基準の位置
        tall = height * (content.count("\n") * 1.8 + 1)
        rise = (corner // 3 - 1) * tall / 2
        x, y = e.point()
        at = x - math.sin(angle) * rise, y + math.cos(angle) * rise
        self._write(content, at, height, angle, TextShape.ALIGNS[corner % 3], e, place)

    # --- ブロックと寸法 ---

    def _inside(self, name: str, e: Entity, place: _Place, m: Affine) -> None:
        """ブロックの中身を、mで写した位置に加える。"""
        _, items = self.blocks[name]
        if name in place.within or len(place.within) >= MAX_DEPTH:
            raise Unreadable("入れ子が終わりません")
        style = self._style(e, place)
        layer, within = self._layer(e, place), (*place.within, name)
        inner = _Place(m, layer, style.stroke, style.width, style.dash, within)
        for item in items:
            self.add(item, inner)

    def _read_insert(self, e: Entity, place: _Place) -> None:
        name = e.name(2)
        if name not in self.blocks:
            raise Unreadable(name)
        base = self.blocks[name][0]
        x, y = base.number(10, 0.0), base.number(20, 0.0)
        place_ = _facing(e, place)
        rows, columns = max(e.integer(71, 1), 1), max(e.integer(70, 1), 1)
        if e.kind != "INSERT":  # 表では、ほかの意味に使われている番号
            rows = columns = 1
        turn = Affine.placing((0.0, 0.0), e.number(50, 0.0) if e.kind == "INSERT" else 0.0, 1.0, 1.0)
        sx, sy = (e.number(41, 1.0), e.number(42, 1.0)) if e.kind == "INSERT" else (1.0, 1.0)
        for row in range(rows):
            for column in range(columns):
                dx, dy = turn((column * e.number(44, 0.0), row * e.number(45, 0.0)))
                at = e.number(10) + dx, e.number(20) + dy
                m = Affine(turn((sx, 0.0)), turn((0.0, sy)), at)
                m = m.after(Affine(shift=(-x, -y)))
                self._inside(name, e, place, place_.map.after(m))
        for attribute in e.children:
            self.add(attribute, place)

    def _read_dimension(self, e: Entity, place: _Place) -> None:
        name = e.name(2)
        if self.blocks.get(name, (None, []))[1]:
            moved = Affine(shift=(e.number(12, 0.0), e.number(22, 0.0)))
            self._inside(name, e, place, place.map.after(moved))
            return
        self._put(self._dimension(e, place.map), Style(self._style(e, place).stroke, 0.18))

    def _dimension(self, e: Entity, m: Affine) -> Dimension:
        """見た目のデータがない寸法を、測る点から作り直す。"""
        text = plain_paragraph(e.text(1)).replace("\n", " ").strip()
        text = "" if text == "<>" else text[: Dimension.MAX_TEXT]
        kind = e.integer(70) & 7
        if kind in (0, 1):
            axis = None
            if kind == 0:
                angle = math.radians(e.number(50, 0.0))
                x, y = m.turned((math.cos(angle), math.sin(angle)))
                axis = math.atan2(y, x)
            return LinearDim(m(e.point(13)), m(e.point(14)), m(e.point()), axis, text=text)
        if kind in (3, 4):
            far, edge = m(e.point()), m(e.point(15))
            center = ((far[0] + edge[0]) / 2, (far[1] + edge[1]) / 2) if kind == 3 else far
            return RadialDim(center, edge, m(e.point(11)), kind == 3, text=text)
        raise Unreadable("未対応の寸法")

    READERS: dict[str, Callable[[_Reader, Entity, _Place], None]] = {
        "LINE": _read_line,
        "CIRCLE": _read_circle,
        "ARC": _read_arc,
        "ELLIPSE": _read_ellipse,
        "LWPOLYLINE": _read_lwpolyline,
        "POLYLINE": _read_polyline,
        "SPLINE": _read_spline,
        "HELIX": _read_spline,
        "LEADER": _read_leader,
        "SOLID": _read_solid,
        "TRACE": _read_solid,
        "HATCH": _read_hatch,
        "TEXT": _read_text,
        "ATTRIB": _read_text,
        "MTEXT": _read_mtext,
        "INSERT": _read_insert,
        "ACAD_TABLE": _read_insert,
        "DIMENSION": _read_dimension,
    }


def _fitting_sheet(shapes: Sequence[Shape]) -> Sheet:
    """線の太さや破線が図面の大きさに合うように、A3に収まる尺度を選ぶ。"""
    if not shapes:
        return Sheet()
    x0, y0, x1, y1 = bbox_of([p for s in shapes for p in (s.bbox[:2], s.bbox[2:])])
    short, long = sorted((x1 - x0, y1 - y0))
    a, b = (v + 1e-6 for v in sorted(SIZES["A3"]))
    sheets = sorted((Sheet(scale=scale) for scale in SCALES), key=lambda sheet: sheet.unit)
    reduced = [sheet for sheet in sheets if sheet.unit >= 1]
    return next((s for s in reduced if short <= a * s.unit and long <= b * s.unit), reduced[-1])


# --- 書式 ----------------------------------------------------------------


def _shown(index: int) -> str:
    """色番号の色。7番は背景に応じて変わる色で、紙の上では黒になる。"""
    return BLACK if index in (0, 7) else color_of(index)


def _true_color(e: Entity) -> str:
    return f"#{e.integer(420) & 0xFFFFFF:06x}"


def _hatch_of(directions: Sequence[Point]) -> str:
    """模様の線の向きから、最も近いハッチングを選ぶ。"""
    first, *rest = (complex(*d) / math.hypot(*d) for d in directions)
    if any(abs((d / first).imag) > 0.2 for d in rest):
        return "cross"
    return "right" if first.real * first.imag > -0.01 else "left"


def _dash_of(e: Entity) -> str:
    """線と空白の長さの並びから、最も近い線種を選ぶ。"""
    try:
        lengths = e.numbers(49)
    except Unreadable:
        lengths = []
    marks, gaps = [v for v in lengths if v >= 0], [-v for v in lengths if v < 0]
    if not marks or not gaps:
        return "solid"
    longest = max(marks)
    short = sum(v < longest / 2 for v in marks)
    if longest < min(gaps):
        return "dot"
    return "dash" if not short else "chain" if short == 1 else "chain2"


# --- 形 ------------------------------------------------------------------


def _facing(e: Entity, place: _Place) -> _Place:
    """裏から見た向きで書かれた要素を、左右を反転した位置に直す。"""
    if 210 not in e and 230 not in e:
        return place
    x, y, z = e.number(210, 0.0), e.number(220, 0.0), e.number(230, 1.0)
    if math.hypot(x, y) > 1e-6 * abs(z):
        raise Unreadable("傾いた面の図形")
    return place if z > 0 else replace(place, map=place.map.after(Affine(u=(-1.0, 0.0))))


def _polyline(
    points: Sequence[Point], bulges: Sequence[float], closed: bool
) -> tuple[list[Curve], bool]:
    """頂点と、次の頂点までのふくらみ（中心角の1/4の正接）で表した線。"""
    curves: list[Curve] = []
    ends = [*points[1:], *points[:1]] if closed else points[1:]
    for p, q, bulge in zip(points, ends, bulges):
        if dist(p, q) <= TOL:
            continue
        # 弦の向きから、中心角の半分だけ外側に向いて出る
        out = math.atan2(q[1] - p[1], q[0] - p[0]) - 2 * math.atan(bulge)
        curves.append(tangent_arc(p, (math.cos(out), math.sin(out)), q) if bulge else Line(p, q))
    return curves, closed


def _chain(curves: Sequence[Curve], closed: bool) -> Chain | None:
    """長さのない線を除いてつなぐ。両端が重なっていれば、閉じた線にする。"""
    if any(c.length < 0 for c in curves):
        raise Unreadable("半径が負の円弧")
    curves = [c for c in curves if c.length > TOL]
    if not curves:
        return None
    gap = dist(curves[-1].p1, curves[0].p0)
    if closed and gap > TOL:
        curves.append(Line(curves[-1].p1, curves[0].p0))
    chain = Chain(tuple(curves), closed or gap <= TOL).simplified()
    if chain.closed and not chain.encloses:  # 行って戻るだけの線
        return Chain(chain.curves, False)
    return chain


def _hatch_data(e: Entity) -> tuple[list[tuple[int, list[Curve]]], list[float]]:
    """ハッチングの、(境界の種類, 境界の線) の並びと、模様の線の角度。"""
    loops: list[tuple[int, list[tuple[int, str]]]] = []
    rest: list[tuple[int, str]] = []
    target = None
    for code, value in e.tags:
        if code == 92:
            loops.append((int(value), target := []))
        elif code == 75 and target is not None:  # 境界の並びの終わり
            target = rest
        elif target is not None:
            target.append((code, value))
    angles = [math.radians(float(v)) for c, v in rest if c == 53] or [math.pi / 4]
    result = []
    for flags, tags in loops:
        if flags & 2:
            body = Entity("", tags)
            points = body.points()
            bulges = body.numbers(42) if body.integer(72) else [0.0] * len(points)
            curves, _ = _polyline(points, bulges, True)
        else:
            curves = _edges(tags)
        if curves:
            result.append((flags, curves))
    return result, angles


def _edges(tags: Sequence[tuple[int, str]]) -> list[Curve]:
    """1本ずつの線で書かれた境界。"""
    edges: list[Entity] = []
    for code, value in tags:
        if code == 72:
            edges.append(Entity(value.strip(), []))
        elif edges and code != 330:
            edges[-1].tags.append((code, value))
    result: list[Curve] = []
    for edge in edges:
        curves = _edge(edge)
        if result and curves and dist(result[-1].p1, curves[0].p0) > dist(result[-1].p1, curves[-1].p1):
            curves = [c.reversed() for c in reversed(curves)]
        if result and curves and dist(result[-1].p1, curves[0].p0) > TOL:
            result.append(Line(result[-1].p1, curves[0].p0))
        result += curves
    return result


def _edge(e: Entity) -> list[Curve]:
    if e.kind == "1":
        return [Line(e.point(), e.point(11))]
    if e.kind == "4":
        points = e.points()
        return nurbs(e.integer(94), e.numbers(40), points, e.numbers(42))
    start, end = math.radians(e.number(50)), math.radians(e.number(51))
    way = 1 if e.integer(73, 1) else -1  # 時計回りでは、角度の符号が逆に書かれている
    if e.kind == "2":
        sweep = (end - start) % math.tau or math.tau
        return [Arc(e.point(), e.number(40), way * start, way * sweep)]
    if e.kind == "3":
        (a, b), ratio = e.point(11), e.number(40)

        def param(angle: float) -> float:
            """中心から見た角度を、円を引き伸ばす前の角度に直す。"""
            return math.atan2(math.sin(angle) / ratio, math.cos(angle))

        sweep = (param(end) - param(start)) % math.tau
        if min(sweep, math.tau - sweep) < 1e-9:
            sweep = math.tau
        arc = Arc((0.0, 0.0), 1.0, way * param(start), way * sweep)
        return Affine((a, b), (-b * ratio, a * ratio), e.point()).curves([arc])
    raise Unreadable("未対応の境界")


# --- 文字 ----------------------------------------------------------------


def _wrapped(content: str, width: float) -> str:
    """指定した幅で折り返す。幅は、文字の高さに対する倍率で、0なら折り返さない。

    書体によって幅が違うので、少しはみ出すだけなら折り返さない。
    """
    if width <= 0:
        return content

    def advance(text: str) -> float:
        return sum(1.4 if east_asian_width(c) in "WF" else 0.75 for c in text)

    lines = []
    for line in content.split("\n"):
        while advance(line) > width * 1.2:
            end = 1
            while end < len(line) and advance(line[: end + 1]) <= width:
                end += 1
            # 英単語の途中では切らず、直前の空白で切る
            space = line.rfind(" ", 1, end + 1)
            if space > 0 and line[end - 1 : end + 1].isascii():
                end = space
            lines.append(line[:end].rstrip())
            line = line[end:].lstrip()
        lines.append(line)
    return "\n".join(lines)
