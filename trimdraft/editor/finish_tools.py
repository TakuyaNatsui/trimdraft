"""寸法を指定して輪郭を加工するツール: フィレット、面取り、オフセット。"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
from itertools import combinations
from typing import ClassVar

from ..geometry import (
    SLIVER,
    Chain,
    EditError,
    Point,
    chamfer,
    contains,
    corners,
    dist,
    fillet,
    offset_face,
    offset_line,
    side_of,
)
from ..model import Shape, ShapeError, shape_from_chain, shapes_from_regions
from .inputs import Field
from .snap import near_box
from .tools import Overlay, Pointer, Tool

CORNER_PX = 14.0  # 角を選べる画面上の距離 [px]


class SizeTool(Tool):
    """加工の寸法を入力欄で決めるツール。"""

    size_label: ClassVar[str]
    SIZE_RANGE: ClassVar[tuple[float, float]] = (0.001, 100000)

    @property
    def size(self) -> float:
        return self.editor.sizes[self.name]

    def fields(self):
        return (Field(self.size_label, "mm", self.size, True),)

    def set_field(self, index, value):
        low, high = self.SIZE_RANGE
        if value is not None and low <= value <= high:
            self.editor.sizes[self.name] = value
        else:
            self.editor.message = f"寸法は{low:g}～{high:g} mmで指定してください"


# --- フィレットと面取り -----------------------------------------------------


@dataclass(frozen=True)
class _Corner:
    chain: Chain
    vertex: int
    shape: Shape
    part: int = 0
    partner: Shape | None = None  # つながっていない2本の線の角なら、もう1本の図形


class CornerCutTool(SizeTool):
    """カーソルに近い角を加工する。Shiftを押すと、その輪郭の角すべてを加工する。"""

    def __init__(self, editor) -> None:
        super().__init__(editor)
        self.result: tuple[_Corner, list[Shape]] | None = None
        self.problem = ""

    def cut(self, chain: Chain, vertices: Sequence[int]) -> Chain:
        raise NotImplementedError

    def _aim(self, ev: Pointer) -> _Corner | None:
        """カーソルに最も近い角。同じ距離なら手前の図形を選ぶ。"""
        reach = CORNER_PX * ev.px
        found: list[tuple[float, int, _Corner]] = []
        ends: list[tuple[float, Shape, Chain, Point]] = []  # 線の端。並びは端から始まる向き
        for z, s in enumerate(self.editor.doc.outlines):
            if not near_box(s.bbox, ev.point, reach):
                continue
            for k, chain in enumerate(s.chains):
                for i in corners(chain):
                    d = dist(chain.curves[i].p0, ev.point)
                    if d <= reach:
                        found.append((d, -z, _Corner(chain, i, s, k)))
                if not s.closed:
                    for c in (chain, chain.reversed()):
                        if dist(c.p0, ev.point) <= reach:
                            ends.append((c.curves[0].distance(ev.point), s, c, c.p0))
        # 3本以上が集まる点では、カーソルに近い2本の線の角とみなす
        ends.sort(key=lambda e: e[0])
        for (_, s, a, p), (_, t, b, q) in combinations(ends, 2):
            if dist(p, q) <= 2 * SLIVER and (corner := _loose_corner(s, a, t, b)):
                found.append((dist(p, ev.point), 0, corner))
                break
        return min(found, key=lambda f: f[:2])[2] if found else None

    def _apply(self, target: _Corner, every: bool) -> list[Shape]:
        vertices = corners(target.chain) if every else [target.vertex]
        part = shape_from_chain(self.cut(target.chain, vertices))
        return target.shape.with_part(target.part, part)

    def move(self, ev: Pointer) -> None:
        self.cancel()
        target = self._aim(ev)
        if target is None:
            return
        try:
            self.result = target, self._apply(target, ev.shift)
        except (EditError, ShapeError) as e:
            self.problem = str(e)
            self.hover = target.shape.id

    def down(self, ev: Pointer) -> None:
        self.move(ev)
        ed = self.editor
        if self.result is None:
            ed.message = self.problem or "角の近くをクリックしてください"
            return
        target, new = self.result
        changes: dict[int, list[Shape]] = {target.shape.id: new}
        if target.partner:
            changes[target.partner.id] = []
        self.cancel()
        ed.commit(ed.doc.substitute(changes))

    def cancel(self) -> bool:
        self.result = self.hover = None
        self.problem = ""
        return False

    def overlay(self) -> Overlay:
        if self.result is None:
            return Overlay(label=self.problem)
        target, new = self.result
        ids = {target.shape.id} | ({target.partner.id} if target.partner else set())
        return Overlay(preview=new, dimmed=frozenset(ids), label=f"{self.size_label} {self.size:g}")


def _loose_corner(s: Shape, a: Chain, t: Shape, b: Chain) -> _Corner | None:
    """端点が重なっている2本の線がつくる角。aとbは、その端点から始まる向き。"""
    if s is t:  # 1本の連続線の両端が重なっている
        chain, vertex, partner = Chain(b.curves, True), 0, None
    else:
        closed = dist(a.p1, b.p1) <= 2 * SLIVER
        chain, vertex, partner = (
            Chain((*a.reversed().curves, *b.curves), closed),
            len(a.curves),
            t,
        )
    return _Corner(chain, vertex, s, 0, partner) if vertex in corners(chain) else None


class FilletTool(CornerCutTool):
    name = "fillet"
    size_label = "半径"
    hint = "丸める角の近くをクリック（Shiftで輪郭の角すべて。数字キーで半径を入力）"

    def cut(self, chain, vertices):
        return fillet(chain, vertices, self.size)


class ChamferTool(CornerCutTool):
    name = "chamfer"
    size_label = "面取り"
    hint = "落とす角の近くをクリック（Shiftで輪郭の角すべて。数字キーで寸法を入力）"

    def cut(self, chain, vertices):
        return chamfer(chain, vertices, self.size)


# --- オフセット ------------------------------------------------------------


class OffsetTool(SizeTool):
    """図形を選び、カーソルのある側へ平行にずらした図形を加える。"""

    name = "offset"
    size_label = "距離"

    def __init__(self, editor) -> None:
        super().__init__(editor)
        self.source: int | None = None
        self.result: list[Shape] = []
        self._cache: tuple | None = None  # 計算済みの (条件, 結果)

    @property
    def hint(self) -> str:
        if self.source is None:
            return "元の図形をクリック（数字キーで距離を入力）"
        return "ずらす側をクリック（Escで取り消し）"

    def _offset(self, ev: Pointer) -> list[Shape]:
        shape = self.editor.doc.get(self.source)
        if shape.closed:
            outside = not contains(shape.faces, ev.point)
            distance = self.size if outside else -self.size
        else:
            distance = self.size * side_of(shape.chains[0], ev.point)
        key = shape, distance
        if self._cache is None or self._cache[0] != key:
            self._cache = key, _offset_shape(shape, distance)
        return self._cache[1]

    def move(self, ev: Pointer) -> None:
        self.result = []
        if self.source is None:
            self.hover = self.editor.pick(ev, inside=True, notes=False)
            return
        self.hover = None
        try:
            self.result = self._offset(ev)
        except (EditError, ShapeError):
            return

    def down(self, ev: Pointer) -> None:
        ed = self.editor
        if self.source is None:
            self.source = ed.pick(ev, inside=True, notes=False)
            self.move(ev)
            return
        try:
            result = self._offset(ev)
        except (EditError, ShapeError) as e:
            ed.message = str(e)
            return
        if not result:
            ed.message = "この距離では図形が残りません"
            return
        self.cancel()
        doc = ed.doc
        for s in result:
            doc = doc.add(s)
        ed.commit(doc)

    def cancel(self) -> bool:
        active = self.source is not None
        self.source = self.hover = None
        self.result = []
        return active

    def overlay(self) -> Overlay:
        if self.source is None:
            return Overlay()
        label = f"{self.size_label} {self.size:g}" if self.result else "図形が残りません"
        return Overlay(preview=self.result, label=label)


def _offset_shape(shape: Shape, distance: float) -> list[Shape]:
    if shape.closed:
        new = shapes_from_regions(offset_face(shape.faces, distance), ())
    else:
        new = [shape_from_chain(c) for c in offset_line(shape.chains[0], distance)]
    # 塗りを引き継ぐと、外へずらしたときに元の図形を隠してしまう
    return [s.with_style(replace(shape.style, fill=None, hatch="none")) for s in new]
