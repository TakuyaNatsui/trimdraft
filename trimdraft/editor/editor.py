"""編集中の状態をまとめ、画面から届く操作（イベント）を処理する。"""

from __future__ import annotations

import math
import secrets
from collections.abc import Callable, Collection, Sequence
from dataclasses import asdict, fields, replace
from typing import Any

from ..geometry import (
    OPERATIONS,
    SLIVER,
    BBox,
    Chain,
    EditError,
    Line,
    Motion,
    Point,
    combine,
    contains,
    join,
    overlaps,
    pieces,
    split,
)
from ..model import (
    DOT,
    SCALES,
    SYMBOLS,
    Document,
    Picture,
    Shape,
    ShapeError,
    Sheet,
    Style,
    SymbolShape,
    TextShape,
    moved,
    picture_of,
    shape_from_chain,
    shapes_from_regions,
    sheet_pictures,
)
from .arrange import ALIGNMENTS, Unit, aligned, copied, distributed, movable, pasted
from .circuit_tools import SymbolTool, WireTool
from .edit_tools import CornerTool, ExtendTool, TrimTool
from .finish_tools import ChamferTool, FilletTool, OffsetTool
from .gallery import ITEMS
from .note_tools import CenterTool, DimensionTool
from .shape_tools import (
    ArrowTool,
    BezierTool,
    CurveTool,
    DoubleArrowTool,
    HatchTool,
    PaintTool,
    PolylineTool,
    ShapeTool,
)
from .snap import Snap, find_joint, find_snap, near_box
from .text_tool import TextTool
from .tools import (
    SNAP_PX,
    ArcTool,
    CenterArcTool,
    CircleTool,
    LineTool,
    Pointer,
    RectTool,
    SelectTool,
    Tool,
    pivot_of,
)

TOOLS: dict[str, type[Tool]] = {
    cls.name: cls
    for cls in (
        SelectTool, LineTool, RectTool, CircleTool, ArcTool, CenterArcTool,
        ArrowTool, DoubleArrowTool, PolylineTool, CurveTool, BezierTool,
        PaintTool, HatchTool,
        TrimTool, ExtendTool, CornerTool, FilletTool, ChamferTool, OffsetTool,
        DimensionTool, CenterTool, WireTool, TextTool,
    )
}  # fmt: skip

PICK_PX = 6.0  # 線の選択を許す画面上の距離 [px]
UNDO_LIMIT = 200

# 90°の回転と反転。(回す角度, 先に左右を反転するか)
TURNS = {
    "left": (math.pi / 2, False),
    "right": (-math.pi / 2, False),
    "flip_x": (0.0, True),
    "flip_y": (math.pi, True),  # 上下の反転は、左右を反転して180°回すのと同じ
}


class EventError(ValueError):
    """画面から届いたイベントの内容が正しくない。"""


class Editor:
    def __init__(self) -> None:
        # サーバーを再起動しても、画面側の古い版番号と一致しないようにする
        self._session = secrets.token_hex(4)
        self._serial = 0
        self.grid_size = 5.0
        self.grid_snap = True
        self.object_snap = True
        self.join_gap = 0.1  # 結合でつなぐ端点のすき間の上限 [mm]
        self.sizes = {"fillet": 5.0, "chamfer": 2.0, "offset": 5.0}  # ツールごとの寸法 [mm]
        self.style = Style()  # これから描く図形の書式
        self.paint = Style(fill="#b5cff1", hatch="right")  # 塗りとハッチングのツールで使う
        self.text_height = 3.5  # これから書く文字の高さ。用紙の上のmm
        self._clipboard = Document()
        self._pastes = 0  # 同じものを貼り付けた回数。重ならないように、少しずつずらす
        self.px = 0.2  # 画面の1pxに相当する長さ。マウスの操作が届くたびに更新する
        self.message = ""
        self.handed: Document | None = None  # 直前の操作でコピーした、ほかのソフトに渡す図
        self.reset(Document())

    # --- 図面と履歴 ---

    def reset(self, doc: Document, saved: bool = True) -> None:
        """図面を入れ替え、履歴を消す。"""
        self._undo: list[Document] = []
        self._redo: list[Document] = []
        self._saved: Document | None = doc if saved else None
        self._exported = doc
        self.selection: frozenset[int] = frozenset()
        self.first_pick: int | None = None  # 複数を選ぶとき、最初にクリックした図形
        self.tool: Tool = SelectTool(self)
        self._set_doc(doc)

    def _set_doc(self, doc: Document) -> None:
        self.doc = doc
        self.selection &= doc.ids
        self._serial += 1

    @property
    def rev(self) -> str:
        return f"{self._session}-{self._serial}"

    @property
    def dirty(self) -> bool:
        return self.doc is not self._saved

    def commit(self, doc: Document) -> None:
        self._undo = [*self._undo[-(UNDO_LIMIT - 1) :], self.doc]
        self._redo = []
        self._set_doc(doc)

    def amend(self, doc: Document) -> None:
        """直前のcommitに続く変更を、同じ1つの履歴にまとめる。"""
        self._set_doc(doc)

    def rollback(self) -> None:
        """直前のcommitを、なかったことにする。"""
        self._set_doc(self._undo.pop())

    def undo_document(self) -> None:
        if self._undo:
            self._redo.append(self.doc)
            self._set_doc(self._undo.pop())

    def redo_document(self) -> None:
        if self._redo:
            self._undo.append(self.doc)
            self._set_doc(self._redo.pop())

    def export(self) -> str:
        """保存用の文字列を返す。書き込みが済んだら画面からsavedイベントが届く。"""
        self._exported = self.doc
        return self.doc.to_json()

    # --- ツールから使う機能 ---

    @property
    def grid(self) -> float | None:
        """吸着する格子の間隔。"""
        return self.grid_size if self.grid_snap else None

    def snap(self, ev: Pointer, exclude: Collection[int] = ()) -> Snap:
        radius = SNAP_PX * ev.px if self.object_snap else 0
        return find_snap(self.doc.figures, ev.point, radius, self.grid, exclude)

    def joint(self, p: Point, px: float, exclude: Collection[int] = ()) -> Snap | None:
        """pの近くにある、配線をつなげる位置。"""
        if not self.object_snap:
            return None
        return find_joint(self.doc.figures, p, SNAP_PX * px, self.grid, exclude)

    def outlines_near(self, box: BBox) -> list[Shape]:
        return [s for s in self.doc.outlines if overlaps(s.bbox, box, SLIVER)]

    def boundaries(self, exclude: Collection[int] = (), box: BBox | None = None) -> list[Chain]:
        """線を切ったり、延ばした線を止めたりする線。線のない、塗りだけの図形は含めない。"""
        shapes = self.outlines_near(box) if box else self.doc.outlines
        return [c for s in shapes if s.id not in exclude and s.style.stroke for c in s.chains]

    def pick(self, ev: Pointer, inside: bool = False, notes: bool = True) -> int | None:
        """カーソルに最も近い線の図形。同じ距離なら手前を選び、塗りの奥に隠れた線は選ばない。

        insideなら、近くに線がないとき、カーソルの下にある塗りかハッチングの図形を選ぶ。
        notesがFalseなら、寸法などの注記は選ばない。
        """
        best: tuple[float, int] | None = None
        inner: int | None = None
        for s in reversed(self.doc.shapes if notes else self.doc.outlines):
            limit = max(PICK_PX * ev.px, s.style.width * self.doc.sheet.unit / 2)
            if not near_box(s.bbox, ev.point, limit):
                continue
            d = s.distance(ev.point)
            if d <= limit and (best is None or d < best[0]):
                best = d, s.id
            if s.covers(ev.point):
                inner = inner or s.id
                if s.style.fill:
                    break
        return best[1] if best else inner if inside else None

    def select_last(self) -> None:
        """最後に描いた図形を選び、選択ツールに戻る。"""
        self.tool = SelectTool(self)
        self.first_pick = self.doc.shapes[-1].id
        self.selection = frozenset({self.first_pick})

    # --- イベント処理 ---

    def handle(self, event: dict[str, Any]) -> None:
        self.message = ""
        self.handed = None
        kind = event.get("type")
        handler = getattr(self, f"_on_{kind}", None) if isinstance(kind, str) else None
        if handler is None:
            raise EventError(f"不明な操作です: {kind!r}")
        try:
            handler(event)
        except ShapeError as e:
            self.tool.cancel()
            self.message = str(e)

    def _on_state(self, event) -> None:
        """何もせず現在の状態を返させる。"""

    def _on_down(self, event) -> None:
        self.tool.down(self._pointer(event))

    def _on_move(self, event) -> None:
        self.tool.move(self._pointer(event))

    def _on_up(self, event) -> None:
        self.tool.up(self._pointer(event))

    def _pointer(self, event) -> Pointer:
        ev = _pointer(event)
        self.px = ev.px
        return ev

    def _on_enter(self, event) -> None:
        """続けて描いている線などを終える。"""
        self.tool.finish()

    def _on_abort(self, event) -> None:
        """操作途中のものだけを取り消す（右クリックなど）。"""
        self.tool.cancel()

    def _on_escape(self, event) -> None:
        """操作の取り消し → 選択ツールに戻る → 選択解除、の順に働く。"""
        if self.tool.cancel():
            return
        if isinstance(self.tool, SelectTool):
            self.selection = frozenset()
        else:
            self.tool = SelectTool(self)

    def _on_tool(self, event) -> None:
        name, key = event.get("name"), event.get("item")
        cls = TOOLS.get(name) if isinstance(name, str) else None
        if cls:
            tool = cls(self)
        elif name == ShapeTool.name and isinstance(key, str) and key in ITEMS:
            tool = ShapeTool(self, key, ITEMS[key])
        elif name == SymbolTool.name and isinstance(key, str) and key in SYMBOLS:
            tool = SymbolTool(self, key)
        else:
            raise EventError("不明なツールです")
        self.tool.cancel()
        self.tool = tool
        if cls is not SelectTool:
            self.selection = frozenset()

    def _on_undo(self, event) -> None:
        if not self.tool.undo():
            self.undo_document()

    def _on_redo(self, event) -> None:
        self.tool.cancel()
        self.redo_document()

    def _on_delete(self, event) -> None:
        self.tool.cancel()
        if self.selection:
            self.commit(self.doc.remove(self.selection | self.doc.texts_in(self.selection)))

    def _on_split(self, event) -> None:
        """選んだ図形を、互いの交点ですべて分割する。"""
        shapes = self._selected_outlines()
        changes = {}
        for s in shapes:
            near = [o for o in shapes if o is not s and overlaps(o.bbox, s.bbox, SLIVER)]
            pieces: list[Shape] = []
            for part, chain in zip(s.parts, s.chains):
                others = [c for o in near for c in o.chains]
                others += [c for c in s.chains if c is not chain]
                cut = split(chain, others)
                pieces += [shape_from_chain(c) for c in cut] if len(cut) > 1 else [part]
            if len(pieces) > len(s.parts):
                changes[s.id] = pieces
        if changes:
            self._replace_selected(changes)
            count = sum(len(pieces) for pieces in changes.values())
            self.message = f"{len(changes)}個の図形を{count}個に分割しました"
        elif shapes:
            self.message = "選んだ図形どうしの交点がありません"

    def _on_join(self, event) -> None:
        """選んだ線の近い端点をつなぎ、同じ直線・円弧の上で続く線をまとめる。"""
        shapes = self._selected_outlines()
        lines = [s for s in shapes if not s.closed]
        changes: dict[int, list[Shape]] = {}
        used = made = 0
        for item in join([s.chains[0] for s in lines], self.join_gap):
            first, *rest = (lines[i] for i in item.members)
            if not rest and item.chain == first.chains[0]:
                continue
            changes[first.id] = [shape_from_chain(item.chain)]
            changes.update((s.id, []) for s in rest)
            used += len(item.members)
            made += 1
        if changes:
            self._replace_selected(changes)
            self.message = f"{used}個の図形を{made}個に結合しました"
        elif shapes:
            self.message = f"つながる端点がありません（すき間 {self.join_gap:g} mm以内が対象です）"

    def _on_explode(self, event) -> None:
        """穴や飾りの線がある図形は輪郭ごとに、矩形や連続線は1本ずつの線に、記号は線と文字に分ける。"""
        shapes = self._selected_figures()
        symbols = [s for s in shapes if isinstance(s, SymbolShape)]
        changes: dict[int, list[Shape]] = {}
        for s in shapes:
            if not s.is_outline:
                continue
            if len(s.parts) > 1:
                changes[s.id] = list(s.parts)
                continue
            groups = pieces(s.chains[0])
            if len(groups) > 1:
                curves = [Chain(tuple(s.curves[i] for i in group)) for group in groups]
                changes[s.id] = [shape_from_chain(c) for c in curves]
        if changes or symbols:
            old = self.doc
            doc = old.substitute(changes)
            for s in symbols:
                doc = doc.expanded(s.id, s.pieces(doc.sheet.unit))
            used = len(changes) + len(symbols)
            count = len(doc.shapes) - len(old.shapes) + used
            self.commit(doc)
            self.selection |= doc.ids - old.ids
            self.message = f"{used}個の図形を{count}個に分解しました"
        elif shapes:
            self.message = "これ以上は分解できません"

    def _on_combine(self, event) -> None:
        """選んだ図形を面として合成する。差では、baseの図形から残りを引く。"""
        operation = event.get("operation")
        if operation not in OPERATIONS:
            raise EventError("不明な合成です")
        shapes = self._selected_outlines()
        if not shapes:
            return
        if len(shapes) < 2:
            self.message = "合成する図形を2つ以上選んでください"
            return
        if not all(s.closed for s in shapes):
            self.message = "合成できるのは閉じた図形だけです。線は「結合」で輪郭にしてください"
            return
        shapes.sort(key=lambda s: s.id != self.base)
        try:
            result = combine([s.faces for s in shapes], operation)
        except EditError as e:
            self.message = str(e)
            return
        if not result.regions:
            self.message = "図形がすべて消えるため、合成しませんでした"
            return
        new = shapes_from_regions(result.regions, shapes)
        used = [shapes[k] for k in sorted(result.used)]
        # 円柱の手前の弧のような、面の縁ではない線は、別の図形として残す
        changes = {s.id: list(s.parts[len(s.faces) :]) for s in used}
        changes[used[0].id] = new + changes[used[0].id]
        self._replace_selected(changes)
        self.message = f"{len(result.used)}個の図形を合成して{len(new)}個にしました"
        if len(result.used) < len(shapes):
            self.message += f"（重ならない{len(shapes) - len(result.used)}個はそのままです）"

    # --- 書式・向き・重なり順 ---

    def _on_style(self, event) -> None:
        """選んだ図形の書式を変える。何も選んでいなければ、これから描く図形の書式を変える。"""
        changes = {k: event[k] for k in ("width", "dash", "start", "end", "hatch") if k in event}
        changes |= {k: _color(event, k) for k in ("stroke", "fill") if k in event}
        try:
            if isinstance(self.tool, PaintTool):
                item = self.tool.item
                if item in changes:
                    self.paint = replace(self.paint, **{item: changes[item]})
            elif not self.selection:
                self.style = replace(self.style, **changes)
            else:
                self.tool.cancel()
                old = [self.doc.get(i) for i in self.selection]
                new = [s.with_style(_changed(s, changes)) for s in old]
                if new != old:
                    self.commit(self.doc.update(new))
                elif changes.get("stroke", "") is None:
                    self.message = "「線なし」にできるのは、塗りやハッチングのある図形だけです"
        except ShapeError:
            raise
        except ValueError as e:
            raise EventError(str(e)) from None

    def _on_transform(self, event) -> None:
        """選んだ図形か、これから置く記号を、90°回すか反転する。"""
        turn = event.get("turn")
        if not isinstance(turn, str) or turn not in TURNS:
            raise EventError("不明な回転です")
        if isinstance(self.tool, SymbolTool):
            self.tool.turn(*TURNS[turn])
            return
        shapes = [s for s in self._selected_shapes() if s.turnable]
        if shapes:
            motion = Motion.about(pivot_of(shapes, self.grid), *TURNS[turn])
            self.commit(moved(self.doc, self.selection, motion, self.grid).apply(self.doc))
        elif self.selection:
            self.message = "寸法と中心線は回せません。図形を選んでください"

    def _on_order(self, event) -> None:
        """選んだ図形を、最前面または最背面に移す。"""
        to = event.get("to")
        if to not in ("front", "back"):
            raise EventError("不明な並べ替えです")
        if self._selected_shapes():
            doc = self.doc.raised(self.selection, to == "front")
            if doc.shapes != self.doc.shapes:
                self.commit(doc)

    # --- 整列と複製 ---

    def _on_align(self, event) -> None:
        """選んだ図形の、端か中央をそろえる。"""
        to = event.get("to")
        if not isinstance(to, str) or to not in ALIGNMENTS:
            raise EventError("不明な整列です")
        self._arrange(2, lambda units: aligned(self.doc, units, to, self.grid))

    def _on_distribute(self, event) -> None:
        """選んだ図形を、横か縦に等間隔に並べる。"""
        axis = event.get("axis")
        if axis not in ("x", "y"):
            raise EventError("不明な並べ方です")
        self._arrange(3, lambda units: distributed(self.doc, units, "xy".index(axis), self.grid))

    def _arrange(self, least: int, arrange: Callable[[list[Unit]], Document]) -> None:
        if not self._selected_shapes():
            return
        units = movable(self.doc, self.selection)
        if len(units) < least:
            self.message = f"並べる図形を{least}つ以上選んでください（配線と寸法は、付いて動きます）"
            return
        doc = arrange(units)
        if doc.shapes != self.doc.shapes:
            self.commit(doc)

    def _on_copy(self, event) -> None:
        if self._selected_shapes():
            self._clipboard, self._pastes = copied(self.doc, self.selection), 0
            self.handed = self._clipboard

    def _on_cut(self, event) -> None:
        self._on_copy(event)
        if self.selection:
            self._pastes = -1  # 切り取った位置に貼り付ける
            self.commit(self.doc.remove(self._clipboard.ids))

    def _on_paste(self, event) -> None:
        self.tool.cancel()
        if not self._clipboard.shapes:
            self.message = "先に、図形をコピーしてください (Ctrl+C)"
            return
        self._pastes += 1
        self._paste(self._clipboard, self._pastes)

    def _on_duplicate(self, event) -> None:
        if self._selected_shapes():
            self._paste(copied(self.doc, self.selection), 1)

    def _paste(self, source: Document, count: int) -> None:
        """countに応じて右下にずらして加え、選んだ状態にする。"""
        # 用紙の上で5mm以上になる、グリッド間隔の倍数だけずらす
        shift = math.ceil(5 * self.doc.sheet.unit / self.grid_size - 1e-9) * self.grid_size
        old = self.doc
        self.commit(pasted(old, source, round(shift * count, 9)))
        self.tool = SelectTool(self)
        self.selection = self.doc.ids - old.ids
        self.first_pick = None

    # --- グループ ---

    def _on_group(self, event) -> None:
        """選んだ図形を、まとめて選べて一緒に動く1つのグループにする。"""
        if not self._selected_shapes():
            return
        ids = self.selection | self.doc.texts_in(self.selection)
        if len(ids) < 2:
            self.message = "グループにする図形を2つ以上選んでください"
        elif len(self.doc.families(ids)) == 1:
            self.message = "すでに1つのグループです"
        else:
            self.commit(self.doc.grouped(ids))
            self.selection = self.doc.family(min(ids))
            self.message = f"{len(self.selection)}個の図形をグループにしました"

    def _on_ungroup(self, event) -> None:
        """選んだグループを解除する。入れ子のグループは、中のグループを残す。"""
        if not self._selected_shapes():
            return
        groups = [family for family in self.doc.families(self.selection) if len(family) > 1]
        if groups:
            self.commit(self.doc.ungrouped(self.selection))
            self.selection = self.selection.union(*groups)
            self.message = f"{len(groups)}個のグループを解除しました"
        else:
            self.message = "選んだ図形は、グループになっていません"

    # --- 文字 ---

    def _on_double(self, event) -> None:
        """ダブルクリックした図形に文字を書く。すでにある文字は直す。"""
        ev = self._pointer(event)
        if not isinstance(self.tool, SelectTool):
            return
        self.tool.cancel()
        hit = self.pick(ev, inside=True)
        shape = self.doc.get(hit) if hit else self._around(ev.point)
        if isinstance(shape, TextShape) or shape and shape.is_outline:
            self.tool = TextTool(self)
            self.selection = frozenset()
            self.tool.write_in(shape, ev.point)

    def _around(self, p: Point) -> Shape | None:
        """pを囲む、最も小さい閉じた図形。"""

        def size(s: Shape) -> float:
            x0, y0, x1, y1 = s.bbox
            return (x1 - x0) * (y1 - y0)

        found = [s for s in self.doc.outlines if near_box(s.bbox, p, 0) and contains(s.faces, p)]
        return min(found, key=size, default=None)

    def _on_text(self, event) -> None:
        """画面の入力欄に書かれた文字を受け取る。"""
        content = event.get("content")
        if not isinstance(content, str):
            raise EventError("文字を入力してください")
        if isinstance(self.tool, TextTool):
            self.tool.submit(content)

    # --- 選んだ図形 ---

    @property
    def base(self) -> int | None:
        """差の元になる図形。最初にクリックしたもの、囲んで選んだ場合は最も奥のもの。"""
        ids = [s.id for s in self.doc.outlines if s.id in self.selection]
        return self.first_pick if self.first_pick in ids else next(iter(ids), None)

    def _selected_shapes(self) -> list[Shape]:
        self.tool.cancel()
        if not self.selection:
            self.message = "先に図形を選んでください"
        return [s for s in self.doc.shapes if s.id in self.selection]

    def _selected_figures(self) -> list[Shape]:
        """選んだ図形から、寸法や文字などの注記を除いたもの。"""
        shapes = [s for s in self._selected_shapes() if not s.is_note]
        if self.selection and not shapes:
            self.message = "寸法・中心線・文字には使えません。図形を選んでください"
        return shapes

    def _selected_outlines(self) -> list[Shape]:
        """選んだ図形から、線や面として加工できるものだけを取り出したもの。"""
        figures = self._selected_figures()
        shapes = [s for s in figures if s.is_outline]
        if figures and not shapes:
            self.message = "記号には使えません。「分解」で線にすると、加工できます"
        return shapes

    def _replace_selected(self, changes: dict[int, list[Shape]]) -> None:
        old = self.doc
        self.commit(old.substitute(changes))
        self.selection |= self.doc.ids - old.ids

    def _on_select_all(self, event) -> None:
        self.tool.cancel()
        self.tool = SelectTool(self)
        self.selection = self.doc.ids
        self.first_pick = None

    # --- 用紙と入力欄 ---

    def _on_sheet(self, event) -> None:
        """用紙・尺度・表題欄を変える。大きさが変わるときは、図形が中央に来るように置き直す。"""
        names = [f.name for f in fields(Sheet) if f.name not in ("x", "y")]
        changes = {name: event[name] for name in names if name in event}
        self.tool.cancel()
        try:
            sheet = replace(self.doc.sheet, **changes)
        except ValueError as e:
            raise EventError(str(e)) from None
        resized = any(name in changes for name in ("size", "landscape", "scale"))
        if resized or event.get("center"):
            sheet = sheet.around(self.doc.with_sheet(sheet).content)
        if sheet != self.doc.sheet:
            self.commit(self.doc.with_sheet(sheet))
        content = self.doc.content
        if (resized or event.get("center")) and content and sheet.bounds and not sheet.holds(content):
            smaller = SCALES[SCALES.index(sheet.scale) + 1 :]
            fit = next((s for s in smaller if replace(sheet, scale=s).holds(content)), None)
            advice = f"。尺度を{fit}にすると収まります" if fit else ""
            self.message = f"図形が図枠からはみ出しています{advice}"

    def _on_field(self, event) -> None:
        """入力欄の値を変える。空欄にしたときはvalueがNoneになる。"""
        shown, index = self.tool.fields(), event.get("index")
        if isinstance(index, bool) or not isinstance(index, int) or not 0 <= index < len(shown):
            raise EventError("入力欄の番号が正しくありません")
        value = event.get("value")
        if isinstance(shown[index].value, str):
            if not isinstance(value, str):
                raise EventError("文字を入力してください")
        elif value is not None:
            value = _number(event, "value")
        self.tool.set_field(index, value)

    def _on_confirm(self, event) -> None:
        self.tool.confirm()

    def _on_new(self, event) -> None:
        self.reset(Document())

    def _on_saved(self, event) -> None:
        self._saved = self._exported

    def _on_settings(self, event) -> None:
        if "gridSize" in event:
            size = _number(event, "gridSize")
            if not 0.01 <= size <= 1000:
                raise EventError("グリッド間隔は0.01～1000 mmで指定してください")
            self.grid_size = size
        if "joinGap" in event:
            gap = _number(event, "joinGap")
            if not 0 <= gap <= 100:
                raise EventError("結合のすき間は0～100 mmで指定してください")
            self.join_gap = gap
        if "gridSnap" in event:
            self.grid_snap = bool(event["gridSnap"])
        if "objectSnap" in event:
            self.object_snap = bool(event["objectSnap"])

    # --- 画面へ送る状態 ---

    def state(self, known_rev: str | None = None) -> dict[str, Any]:
        """画面表示に必要な情報。図形の一覧は、画面側が古い版のときだけ含める。"""
        overlay = self.tool.overlay()
        snap, marquee, unit = overlay.snap, overlay.marquee, self.doc.sheet.unit
        selected = [self.doc.get(i) for i in self.selection]
        families = self.doc.families(self.selection)
        if len(selected) == 1:
            info = selected[0].describe()
        elif self.selection in families:
            info = f"グループ（{len(selected)}個）を選択"
        else:
            info = f"{len(selected)}個を選択" if selected else ""
        result: dict[str, Any] = {
            "rev": self.rev,
            "tool": self.tool.name,
            "item": getattr(self.tool, "key", None),
            **self._style_state(selected),
            "hint": self.tool.hint,
            "info": info,
            "message": self.message,
            "selection": sorted(self.selection),
            "base": self.base,
            "canTurn": isinstance(self.tool, SymbolTool) or any(s.turnable for s in selected),
            "editing": self.tool.editing if isinstance(self.tool, TextTool) else None,
            "hover": self.tool.hover,
            "hovers": sorted(self.tool.hovers),
            "canGroup": len(families) > 1,
            "canUngroup": any(len(family) > 1 for family in families),
            "overlay": {
                "preview": [_drawing(s, unit) for s in overlay.preview],
                "erase": [_drawing(s, unit) for s in overlay.erase],
                "dimmed": sorted(overlay.dimmed),
                "snap": [*snap.point, snap.kind] if snap else None,
                "marquee": [*marquee[0], *marquee[1]] if marquee else None,
                "grips": [[*p, kind] for p, kind in overlay.grips],
                "stems": [[*p, *q] for p, q in overlay.stems],
                "label": overlay.label,
                "dots": None if overlay.dots is None else _dots(overlay.dots, unit),
            },
            "gridSize": self.grid_size,
            "gridSnap": self.grid_snap,
            "objectSnap": self.object_snap,
            "joinGap": self.join_gap,
            "fields": [asdict(f) for f in self.tool.fields()],
            "fieldsLive": self.tool.live,
            "scales": SCALES,
            "canUndo": bool(self._undo) or bool(getattr(self.tool, "points", None)),
            "canRedo": bool(self._redo),
            "dirty": self.dirty,
        }
        if known_rev != self.rev:
            result["scene"] = {
                "shapes": [_drawing(s, unit) for s in self.doc.shapes],
                "dots": _dots(self.doc.junctions, unit),
                "bounds": self.doc.bounds,
                "sheet": _sheet_state(self.doc),
            }
        return result

    def _style_state(self, selected: Collection[Shape]) -> dict[str, Any]:
        """書式欄に表示する値と、変更できる項目。

        選んだ図形で値がそろっていない項目はNone、「なし」の色は"none"で表す。
        """
        painting = self.tool.item if isinstance(self.tool, PaintTool) else None
        if selected:
            styles = [s.style for s in selected]
            lines = [s.style for s in selected if not s.closed and s.is_outline]
            solids = [s.style for s in selected if s.closed]
            faces = solids + [s.style for s in selected if isinstance(s, TextShape)]
        else:
            styles = lines = faces = solids = [self.paint if painting else self.style]
        style = {}
        for f in fields(Style):
            sources = {"start": lines, "end": lines, "fill": faces, "hatch": solids}.get(f.name, styles)
            values = {getattr(s, f.name) or "none" for s in sources} or {"none"}
            style[f.name] = values.pop() if len(values) == 1 else None
        return {
            "style": style,
            "canStroke": not painting,
            "canArrow": bool(lines) and not painting,
            "canFill": bool(faces) and painting != "hatch",
            "canHatch": bool(solids) and painting != "fill",
        }


def _changed(shape: Shape, changes: dict[str, Any]) -> Style:
    """書式を変える。線も塗りもなくなって見えなくなる場合は、線を残す。"""
    style = replace(shape.style, **changes)
    if style.stroke is None and not (shape.closed and style.filled):
        style = replace(style, stroke=shape.style.stroke)
    return style


def _drawing(s: Shape, unit: float) -> dict[str, Any]:
    """画面側がそのまま描ける形に直す。unitは、用紙の1mmに当たる図面上の長さ。"""
    plain = s.is_outline and not s.closed  # 1本の開いた線
    return {"id": s.id, **_drawn(picture_of(s, unit), not plain)}


def _drawn(p: Picture, closed: bool = True) -> dict[str, Any]:
    """面の縁（loops）、開いた線（lines）、矢印（heads）、文字（texts）に分ける。

    closedでなければ、loopsは面の縁ではなく、1本の開いた線になる。
    """
    result: dict[str, Any] = {
        "closed": closed,
        "loops": [_primitives(c) for c in (p.loops if closed else p.lines)],
        "stroke": p.stroke,
        "width": p.width,
    }
    if closed and p.lines:
        result["lines"] = [_primitives(c) for c in p.lines]
    if p.heads:
        result["heads"] = [{"filled": h.filled, "loop": _primitives(h.outline)} for h in p.heads]
    if p.texts:
        result["texts"] = [asdict(t) | {"width": t.width} for t in p.texts]
    if p.fill:
        result["fill"] = p.fill
    if p.hatch:
        result["hatch"] = asdict(p.hatch) | {"angles": list(p.hatch.angles)}
    if p.dash:
        result["dash"] = list(p.dash)
    if p.frame:
        result["frame"] = _primitives(p.frame)
    return result


def _dots(junctions: Sequence[tuple[Point, str]], unit: float) -> list[list]:
    """配線が枝分かれする点の黒丸。[x, y, 半径, 色]。"""
    return [[*p, DOT * unit, color] for p, color in junctions]


def _sheet_state(doc: Document) -> dict[str, Any]:
    drawn = [_drawn(p) for p in sheet_pictures(doc)]
    return {**asdict(doc.sheet), "bounds": doc.sheet.bounds, "drawn": drawn}


def _primitives(chain: Chain) -> list[list]:
    """線分は["L", 始点, 終点]、円弧は["A", 中心, 半径, 始まりの角度, 中心角]。"""
    return [
        ["L", *c.p0, *c.p1]
        if isinstance(c, Line)
        else ["A", *c.center, c.radius, c.angle, c.sweep]
        for c in chain.curves
    ]


def _color(event: dict[str, Any], key: str) -> str | None:
    value = event[key]
    if not isinstance(value, str):
        raise EventError("色の指定が正しくありません")
    return None if value == "none" else value.lower()


def _number(event: dict[str, Any], key: str) -> float:
    value = event.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise EventError(f"{key}が数値ではありません")
    return float(value)


def _pointer(event: dict[str, Any]) -> Pointer:
    px = _number(event, "px")
    if px <= 0:
        raise EventError("pxは正の値にしてください")
    return Pointer(
        (_number(event, "x"), _number(event, "y")),
        px,
        bool(event.get("shift")),
        bool(event.get("ctrl")),
    )
