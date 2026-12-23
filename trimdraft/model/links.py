"""配線のつながり。

配線の端が、記号の端子や図形の線、ほかの配線の上にあれば、つながっているとみなす。
つながりは位置から求めるので、図面のデータには持たない。
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Callable, Collection, Iterable, Sequence
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from ..geometry import ANY, TOL, Line, Motion, Point, Port, dist, heading, route
from ..geometry.route import DOWN, LEFT, RIGHT, UP
from .shapes import Shape
from .style import BLACK
from .symbols import SymbolShape
from .wires import WireShape

if TYPE_CHECKING:
    from .document import Document

STUB = 5.0  # 遠回りをする配線を、部品から離す長さ。用紙の上のmm
DOT = 0.8  # 接続点の半径。用紙の上のmm
PASSES = 200  # 次々につながった配線をたどる回数の上限


class Cells:
    """範囲を升目に分けて、点の近くにある図形をすばやく探す。"""

    SIZE = 50.0
    WIDE = 64  # これより多くの升目にかかる図形は、升目に分けずに毎回調べる

    def __init__(self, shapes: Iterable[Shape]) -> None:
        self._cells: dict[tuple[int, int], list[Shape]] = defaultdict(list)
        self._wide: list[Shape] = []
        for s in shapes:
            x0, y0 = self._cell((s.snap_bbox[0] - TOL, s.snap_bbox[1] - TOL))
            x1, y1 = self._cell((s.snap_bbox[2] + TOL, s.snap_bbox[3] + TOL))
            if (x1 - x0 + 1) * (y1 - y0 + 1) > self.WIDE:
                self._wide.append(s)
                continue
            for x in range(x0, x1 + 1):
                for y in range(y0, y1 + 1):
                    self._cells[x, y].append(s)

    def _cell(self, p: Point) -> tuple[int, int]:
        return math.floor(p[0] / self.SIZE), math.floor(p[1] / self.SIZE)

    def near(self, p: Point) -> list[Shape]:
        found = [*self._cells.get(self._cell(p), ()), *self._wide]
        return [
            s
            for s in found
            if s.snap_bbox[0] - TOL <= p[0] <= s.snap_bbox[2] + TOL
            and s.snap_bbox[1] - TOL <= p[1] <= s.snap_bbox[3] + TOL
        ]


def touches(s: Shape, p: Point) -> bool:
    """点pに配線の端を置いたとき、sにつながるか。"""
    return s.spot_index(p) >= 0 or s.is_outline and s.distance(p) <= TOL


def wire_contacts(doc: Document) -> dict[int, tuple[list[int], list[int]]]:
    """配線ごとの、始点と終点がつながっている図形のid。"""
    result = {}
    for w in doc.wires:
        start, end = ([s.id for s in doc.cells.near(p) if s is not w and touches(s, p)] for p in w.ends)
        result[w.id] = start, end
    return result


def port_at(shapes: Iterable[Shape], p: Point) -> Port:
    """点pから配線を出す向き。shapesは、pにつながっている図形。"""
    side = Port(p)
    for s in shapes:
        if isinstance(s, SymbolShape):
            return next(port for port in s.ports if dist(port.point, p) <= TOL)
        if s.closed:  # 箱の辺からは、外へ垂直に出す
            x0, y0, x1, y1 = s.bbox
            distances = (x1 - p[0], RIGHT), (y1 - p[1], UP), (p[0] - x0, LEFT), (p[1] - y0, DOWN)
            sides = [u for d, u in distances if abs(d) <= TOL]
            if len(sides) == 1:
                return Port(p, frozenset(sides), sides[0])
        elif isinstance(s, WireShape):  # 配線の途中からは、重ならないように垂直に出す
            along = {
                u
                for c in s.curves
                if isinstance(c, Line) and c.distance(p) <= TOL
                for u in (_toward(p, c.p0), _toward(p, c.p1))
                if u
            }
            if along != ANY:
                side = Port(p, ANY - along)
    return side


def _toward(p: Point, q: Point) -> Point | None:
    return heading(p, q) if dist(p, q) > TOL else None


# --- 追従 -----------------------------------------------------------------


@dataclass(frozen=True)
class Change:
    """図形を動かしたり変形したりした結果。"""

    shapes: tuple[Shape, ...] = ()
    gone: frozenset[int] = frozenset()  # 長さが0になって消える配線

    @property
    def ids(self) -> frozenset[int]:
        return self.gone | {s.id for s in self.shapes}

    def apply(self, doc: Document) -> Document:
        return doc.update(self.shapes).remove(self.gone)


def moved(
    doc: Document, ids: Collection[int], motion: Motion, grid: float | None = None
) -> Change:
    """idsの図形を動かし、つながっている配線と、付いている注記を追従させる。

    gridは、配線を折り曲げる位置をそろえる間隔。
    """
    return _Follow(doc, doc.carried(ids, motion), motion, grid).change()


def reshaped(doc: Document, new: Shape, grid: float | None = None) -> Change:
    """1つの図形をnewに変え、つながっている配線と、付いている注記を追従させる。"""
    return _Follow(doc, [new, *doc.followers([new])], None, grid).change()


def reconnected(
    doc: Document, wire: WireShape, k: int, p: Point, grid: float | None = None
) -> WireShape:
    """配線の始点（k=0）か終点（k=1）をpに移したもの。つなぐ相手の中を通る形になるなら、引き直す。"""
    ends = [*wire.ends]
    ends[k] = p
    new = wire.with_ends(*ends, grid)
    ports = [port_at([s for s in doc.cells.near(q) if s.id != wire.id and touches(s, q)], q) for q in ends]
    if new is None or heading(*(new.points[:-3:-1] if k else new.points[:2])) not in ports[k].exits:
        path = route(*ports, STUB * doc.sheet.unit, grid)
        new = replace(wire, points=tuple(path))
    return new


class _Follow:
    """つながりをたどって、付いて動く配線を求める。"""

    def __init__(
        self, doc: Document, shapes: Sequence[Shape], motion: Motion | None, grid: float | None
    ) -> None:
        self.doc, self.motion, self.grid = doc, motion, grid
        self.notes = [s for s in shapes if s.is_note]
        self.chosen: dict[int, Shape] = {s.id: s for s in shapes if not s.is_note}
        self.new = dict(self.chosen)  # 変わった図形
        self.shrunk: dict[int, Point] = {}  # 長さが0になった配線と、縮んだ先の点
        # 配線だけを動かすときは、つながりを切って動かす。部品と一緒に動かすときは、選んで
        # いない部品とのつながりを保つ
        self.detached = not motion or all(isinstance(s, WireShape) for s in self.chosen.values())

    def change(self) -> Change:
        doc = self.doc
        for _ in range(min(len(doc.wires) + 1, PASSES) if doc.wires else 0):
            affected = {w for i in (*self.new, *self.shrunk) for w in doc.wires_on.get(i, ())}
            affected |= {i for i in self.chosen if i in doc.wire_contacts}
            if self.detached:
                affected -= self.chosen.keys()
            new, shrunk = dict(self.chosen), {}
            for i in sorted(affected):
                wire = doc.get(i)
                ends = self._end(wire, 0), self._end(wire, 1)
                result = self._rerouted(wire, *ends)
                if result is None:
                    shrunk[i] = ends[0]
                if result is None or result == wire:
                    new.pop(i, None)
                else:
                    new[i] = result
            if (new, shrunk) == (self.new, self.shrunk):
                break
            self.new, self.shrunk = new, shrunk
        return Change((*self.new.values(), *self._notes()), frozenset(self.shrunk))

    def _notes(self) -> Iterable[Shape]:
        """付いて動く注記。配線に添えた文字は、引き直した後の配線に付け直す。"""
        doc = self.doc
        rerouted = [s for i, s in self.new.items() if s is not self.chosen.get(i)]
        if not rerouted:
            return self.notes
        texts = {i: w for w in rerouted for i in doc.texts_in({w.id})}
        notes = {n.id: n for n in doc.followers(rerouted)}
        notes |= {n.id: n for n in self.notes}
        for i, wire in texts.items():
            text = doc.get(i)
            notes[i] = replace(text, at=_same_spot(doc.get(wire.id), wire, text.at))
        return notes.values()

    def _end(self, wire: WireShape, k: int) -> Point:
        """配線の端の移り先。1つの点に集まる配線には、同じ答えになるように決める。"""
        doc, p = self.doc, wire.ends[k]
        contacts = doc.wire_contacts[wire.id][k]
        parts = [i for i in contacts if i not in doc.wire_contacts]
        if parts:
            if wire.id in self.chosen and any(i in self.chosen for i in parts):
                return self.motion(p)
            if any(i not in self.chosen for i in parts):
                return p  # 動かない部品につながっている
            return self._mapped(parts[0], p)
        wires = [i for i in contacts if all(dist(q, p) > TOL for q in doc.get(i).ends)]
        if wires:  # ほかの配線の途中につながっている
            return next((self._mapped(i, p) for i in wires if i in self.new or i in self.shrunk), p)
        # 配線の端だけが集まっている。選んでいない配線があれば、その端は動かさない
        members = [i in self.chosen for i in (wire.id, *contacts)]
        follows = any(members) if self.detached else all(members)
        return self.motion(p) if self.motion and follows else p

    def _mapped(self, id: int, p: Point) -> Point:
        """変わる前の図形の上の点pの、変わった後の図形の上での位置。"""
        if id in self.shrunk:
            return self.shrunk[id]
        old, new = self.doc.get(id), self.new[id]
        if self.motion and new is self.chosen.get(id):
            return self.motion(p)
        if len(old.curves) != len(new.curves):
            curve = min(new.curves, key=lambda c: c.distance(p))
            return curve.point(curve.nearest_param(p))
        k = old.spot_index(p)
        # 枝分かれした点が配線の真ん中にあるのは、たまたまなので、できるだけ動かさない
        by_chance = isinstance(old, WireShape) and k >= 0 and old.spots[k][1] == "mid"
        if k >= 0 and not by_chance and len(old.spots) == len(new.spots):
            return new.spots[k][0]
        k = min(range(len(old.curves)), key=lambda i: old.curves[i].distance(p))
        return new.curves[k].point(new.curves[k].nearest_param(p))

    def _rerouted(self, wire: WireShape, p0: Point, p1: Point) -> Shape | None:
        """両端をp0とp1に移した配線。長さが0になるならNone。"""
        base: Shape = wire
        if wire.id in self.chosen and (self.motion.turn != 1 or self.motion.flip):
            base = wire.placed(self.motion)
            if not isinstance(base, WireShape):  # 斜めに回した
                return base
        new = base.with_ends(p0, p1, self.grid)
        if new is None or new == wire:
            return new
        # 部品の中へ向かって伸びるようになったら、経路を決め直す
        before, after = self._exits(wire, self.doc.get), self._exits(new, self._current)
        if any(was and not now for was, now in zip(before, after)):
            ports = (self._port(wire.id, k, p, self._current) for k, p in enumerate((p0, p1)))
            path = route(*ports, STUB * self.doc.sheet.unit, self.grid)
            new = replace(wire, points=tuple(path)) if len(path) > 1 else None
        return new

    def _current(self, id: int) -> Shape:
        return self.new.get(id) or self.doc.get(id)

    def _port(self, wire_id: int, k: int, p: Point, get: Callable[[int], Shape]) -> Port:
        contacts = self.doc.wire_contacts[wire_id][k]
        shapes = [get(i) for i in contacts if i not in self.shrunk]
        return port_at([s for s in shapes if touches(s, p)], p)

    def _exits(self, wire: WireShape, get: Callable[[int], Shape]) -> list[bool]:
        """配線の両端が、つながっている部品から出てよい向きに出ているか。"""
        result = []
        for k, (p, q) in enumerate((wire.points[:2], wire.points[:-3:-1])):
            port = self._port(wire.id, k, p, get)
            result.append(heading(p, q) in port.exits)
        return result


def _same_spot(old: Shape, new: Shape, p: Point) -> Point:
    """線の端や中点にある点pに当たる、引き直した線の上の点。"""
    k = old.spot_index(p)
    if len(old.spots) == len(new.spots):
        return new.spots[k][0]
    # 線の数が変わったら、端からの割合が最も近い点にする
    (a,), (b,) = old.chains, new.chains
    t = a.locate(p) / a.length
    points = [q for q, kind in new.spots if kind == old.spots[k][1]]
    return min(points, key=lambda q: abs(b.locate(q) / b.length - t))


# --- 接続点 ----------------------------------------------------------------


def junctions(doc: Document) -> list[tuple[Point, str]]:
    """配線が枝分かれする点と、その色。

    配線の端と記号の端子が3本以上集まるか、ほかの配線の途中につながっている点を選ぶ。矢印の
    付いた端は、流れの合流とみなして数えない。交わっているだけの点は含まない。
    """
    spots: dict[tuple[float, float], Point] = {}
    for s in doc.figures:
        if isinstance(s, WireShape):
            points = s.ends
        elif isinstance(s, SymbolShape):
            points = [port.point for port in s.ports]
        else:
            continue
        for p in points:
            spots.setdefault((round(p[0], 4), round(p[1], 4)), p)
    result = []
    for p in spots.values():
        found = [(s, n) for s in doc.cells.near(p) if (n := _branches(s, p))]
        if sum(n for _, n in found) >= 3:
            result.append((p, found[0][0].style.stroke or BLACK))
    return result


def _branches(s: Shape, p: Point) -> int:
    """点pから、その図形の線が何方向に出ているか。"""
    if isinstance(s, SymbolShape):
        return sum(dist(port.point, p) <= TOL for port in s.ports)
    if not isinstance(s, WireShape):
        return 0
    ends = [arrow for q, arrow in zip(s.ends, (s.style.start, s.style.end)) if dist(p, q) <= TOL]
    if ends:
        return ends.count("none")
    return 2 if s.distance(p) <= TOL else 0
