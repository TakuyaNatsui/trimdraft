"""すでにある線を編集するツール: トリム、延長、角での結合。"""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import replace

from ..geometry import (
    SLIVER,
    Chain,
    EditError,
    Line,
    Point,
    corner,
    dist,
    extend,
    intersections,
    trim,
)
from ..model import Document, Shape, ShapeError, shape_from_chain
from .tools import DRAG_PX, Overlay, Pointer, Tool


class ChainTool(Tool):
    """カーソルの下の線を対象にするツールの共通部分。"""

    def _pick(self, ev: Pointer) -> tuple[Shape, int, float] | None:
        """選んだ図形、その何番目の線の並びか、その上での位置。"""
        shape_id = self.editor.pick(ev, notes=False)
        if shape_id is None:
            return None
        shape = self.editor.doc.get(shape_id)
        k = min(range(len(shape.parts)), key=lambda k: shape.parts[k].distance(ev.point))
        chain = shape.chains[k]
        # 端の少し外側をクリックしても、線の途中を選んだものとして扱う
        margin = 2 * SLIVER
        return shape, k, min(max(chain.locate(ev.point), margin), chain.length - margin)


class TrimTool(ChainTool):
    """クリックした部分、またはドラッグで横切った部分を、最寄りの交点まで消す。"""

    name = "trim"
    hint = "消す部分をクリック、またはドラッグで横切る（Shiftで角まで）"

    def __init__(self, editor) -> None:
        super().__init__(editor)
        self.removed: Chain | None = None  # クリックすると消える部分
        self._last: Point | None = None  # ボタンを押している間の、直前の位置
        self._dragging = False
        self._before: Document | None = None

    def _aim(self, ev: Pointer) -> tuple[int, Chain, list[Shape]] | None:
        hit = self._pick(ev)
        return self._trim(*hit, ev.shift) if hit else None

    def _trim(self, shape: Shape, k: int, at: float, corners: bool):
        others = self.editor.boundaries({shape.id}, shape.bbox)
        others += [c for i, c in enumerate(shape.chains) if i != k]
        result = trim(shape.chains[k], at, others, corners)
        if result is None:
            return None
        rest = [shape_from_chain(c) for c in result.rest]
        return shape.id, result.removed, shape.without_part(k) + rest

    def _apply(self, shape_id: int, rest: Collection[Shape]) -> list[int]:
        """図形を残った部分に置き換え、そのidを返す。1回のドラッグは1つの履歴にまとめる。"""
        ed = self.editor
        old = ed.doc
        new = old.substitute({shape_id: rest})
        if old is self._before:
            ed.commit(new)
        else:
            ed.amend(new)
        return [i for i in (shape_id, *sorted(new.ids - old.ids)) if i in new.ids]

    def down(self, ev: Pointer) -> None:
        self._before = self.editor.doc
        self._last = ev.point
        self._dragging = False
        self.removed = None
        target = self._aim(ev)
        if target:
            shape_id, _, rest = target
            self._apply(shape_id, rest)

    def move(self, ev: Pointer) -> None:
        if self._last is None:
            target = self._aim(ev)
            self.removed = target[1] if target else None
        elif self._dragging or dist(self._last, ev.point) > DRAG_PX * ev.px:
            self._dragging = True
            self._cut_along(Line(self._last, ev.point), ev.shift)
            self._last = ev.point

    def up(self, ev: Pointer) -> None:
        if self._last is not None:
            self.move(ev)
            self._last = None
        self.move(ev)  # 続けて消せるように、次に消える部分を示す

    def _cut_along(self, path: Line, corners: bool) -> None:
        """カーソルが横切った線を、横切った順にトリムする。"""
        ed = self.editor
        hits = sorted(
            (dist(path.p0, p), s.id, p)
            for s in ed.outlines_near(path.bbox)
            for c in s.curves
            for p in intersections(path, c)
        )
        remains: dict[int, list[int]] = {}  # 元の図形 → トリムして残った図形
        for _, shape_id, p in hits:
            ids = remains.setdefault(shape_id, [shape_id])
            for piece_id in ids:
                piece = ed.doc.get(piece_id)
                if piece.distance(p) <= SLIVER:
                    k = min(range(len(piece.parts)), key=lambda k: piece.parts[k].distance(p))
                    target = self._trim(piece, k, piece.chains[k].locate(p), corners)
                    if target:
                        ids.remove(piece_id)
                        ids += self._apply(piece_id, target[2])
                    break

    def cancel(self) -> bool:
        active = self._last is not None
        if active and self.editor.doc is not self._before:
            self.editor.rollback()
        self._last = None
        self.removed = None
        return active

    def overlay(self) -> Overlay:
        return Overlay(erase=[shape_from_chain(self.removed)] if self.removed else ())


class ExtendTool(ChainTool):
    """クリックした側の端を、最初に当たる線まで延ばす。"""

    name = "extend"
    hint = "延ばす端の近くをクリック（最初に当たる線まで延びます）"

    def __init__(self, editor) -> None:
        super().__init__(editor)
        self.added: Chain | None = None

    def _aim(self, ev: Pointer):
        """(図形, 延長結果)。延ばせない場合はEditError。"""
        hit = self._pick(ev)
        if hit is None:
            return None
        shape, _, at = hit
        self.hover = shape.id
        if shape.closed:
            raise EditError("閉じた図形は延長できません")
        others = self.editor.boundaries({shape.id})
        (chain,) = shape.chains
        result = extend(chain, at < chain.length / 2, others)
        if result is None:
            raise EditError("延ばした先に、当たる線がありません")
        return shape, result

    def move(self, ev: Pointer) -> None:
        self.cancel()
        try:
            target = self._aim(ev)
        except EditError:
            return
        if target:
            self.added = target[1].added

    def down(self, ev: Pointer) -> None:
        self.cancel()
        try:
            target = self._aim(ev)
        except EditError as e:
            self.editor.message = str(e)
            return
        if target:
            shape, result = target
            # 線の向きは変わらないので、延ばした端の矢印も含めて書式をそのまま引き継ぐ
            new = replace(shape.kept(shape_from_chain(result.result)), id=shape.id)
            self.editor.commit(self.editor.doc.update([new.with_style(shape.style)]))

    def cancel(self) -> bool:
        self.added = self.hover = None
        return False

    def overlay(self) -> Overlay:
        if self.added is None:
            return Overlay()
        return Overlay(
            preview=[shape_from_chain(self.added)], label=f"延長 {self.added.length:.2f}"
        )


class CornerTool(ChainTool):
    """2本の線を、延長または切り詰めて角でつなぐ。"""

    name = "corner"

    def __init__(self, editor) -> None:
        super().__init__(editor)
        self.first: tuple[int, float] | None = None
        self.second: int | None = None
        self.result: Shape | None = None
        self.problem = ""

    @property
    def hint(self) -> str:
        if self.first is None:
            return "1本目の線の、残したい側をクリック"
        return "2本目の線の、残したい側をクリック（Escで取り消し）"

    def _corner(self, shape: Shape, at: float) -> Shape:
        first_id, first_at = self.first
        (a,) = self.editor.doc.get(first_id).chains
        return shape_from_chain(corner(a, first_at, shape.chains[0], at))

    def move(self, ev: Pointer) -> None:
        self.hover = self.second = self.result = None
        self.problem = ""
        hit = self._pick(ev)
        if hit is None:
            return
        shape, _, at = hit
        self.hover = shape.id
        if self.first is None:
            return
        try:
            self.result = self._corner(shape, at)
            self.second = shape.id
        except (EditError, ShapeError) as e:
            # 1本目を選んだ位置のすぐ近くにいる間は、まだ2本目を選んでいない
            self.problem = "" if shape.id == self.first[0] else str(e)

    def down(self, ev: Pointer) -> None:
        hit = self._pick(ev)
        if hit is None:
            return
        shape, _, at = hit
        ed = self.editor
        if self.first is None:
            if shape.closed:
                ed.message = "閉じた図形は角で結合できません"
            else:
                self.first = (shape.id, at)
            return
        try:
            result = self._corner(shape, at)
        except (EditError, ShapeError) as e:
            ed.message = str(e)
            return
        # 両端をつないで閉じる場合は、2つのidが同じになる
        changes: dict[int, list[Shape]] = {shape.id: []}
        changes[self.first[0]] = [result]
        self.cancel()
        ed.commit(ed.doc.substitute(changes))

    def cancel(self) -> bool:
        active = self.first is not None
        self.first = self.second = self.result = self.hover = None
        self.problem = ""
        return active

    def overlay(self) -> Overlay:
        if self.first is None:
            return Overlay()
        first_id = self.first[0]
        if self.result is None:
            return Overlay(preview=[self.editor.doc.get(first_id)], label=self.problem)
        return Overlay(preview=[self.result], dimmed=frozenset({first_id, self.second}))
