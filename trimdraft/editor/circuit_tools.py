"""回路図などのためのツール: 配線と、部品の記号。"""

from __future__ import annotations

import re
from dataclasses import replace

from ..geometry import (
    ANY,
    SLIVER,
    TOL,
    Motion,
    Point,
    Port,
    dist,
    heading,
    opposite,
    route,
    tidy,
)
from ..model import (
    STUB,
    SYMBOLS,
    Document,
    Shape,
    SymbolShape,
    WireShape,
    port_at,
    shape_from_chain,
    touches,
)
from .inputs import Field
from .snap import Snap, find_snap
from .tools import DRAG_PX, Overlay, Pointer, Tool


class WireTool(Tool):
    """水平と垂直の線で、端子や図形の辺をつなぐ。折れ方は自動で決める。"""

    name = "wire"

    def __init__(self, editor) -> None:
        super().__init__(editor)
        self.points: list[Point] = []  # 決まった部分の頂点
        self.target: Snap | None = None
        self.path: list[Point] = []  # カーソルまでの予告
        self._steps: list[list[Point]] = []  # クリックするごとの、それまでの頂点
        self._pressed: Point | None = None

    @property
    def hint(self) -> str:
        if not self.points:
            return "配線を始める端子や辺をクリック、または相手までドラッグ"
        return "相手の端子や配線をクリック（途中のクリックで折れる。Shiftで折れ方を変更、Enterで終了）"

    def _touching(self, p: Point) -> list[Shape]:
        return [s for s in self.editor.doc.cells.near(p) if touches(s, p)]

    def _aim(self, ev: Pointer) -> Point:
        ed = self.editor
        self.target = ed.joint(ev.point, ev.px) or find_snap((), ev.point, 0, ed.grid)
        p = self.target.point
        self.path = []
        if self.points and dist(p, self.points[-1]) > TOL:
            if len(self.points) > 1:
                u = heading(*self.points[-2:])
                start = Port(self.points[-1], ANY - {opposite(u)}, u)
            else:
                start = port_at(self._touching(self.points[0]), self.points[0])
            end = port_at(self._touching(p), p)
            path = route(start, end, STUB * ed.doc.sheet.unit, ed.grid, ev.shift)
            self.path = tidy([*self.points, *path])
        return p

    def down(self, ev: Pointer) -> None:
        p = self._aim(ev)
        if not self.points:
            self.points = [p]
            self._pressed = ev.point
        elif not self.path:  # 同じ位置の2度押し（ダブルクリック）
            self._complete()
        else:
            self._steps.append(self.points)
            self.points = self.path
            if self._touching(p):
                self._complete()

    def move(self, ev: Pointer) -> None:
        self._aim(ev)

    def up(self, ev: Pointer) -> None:
        pressed, self._pressed = self._pressed, None
        if pressed and dist(pressed, ev.point) > DRAG_PX * ev.px:
            self._aim(ev)
            self.points = self.path or self.points
            self._complete()

    def _complete(self) -> None:
        ed, points = self.editor, self.points
        self.points, self.path, self._steps = [], [], []
        if len(points) > 1:
            ed.commit(ed.doc.add(WireShape(tuple(points)).with_style(ed.style)))

    def finish(self) -> None:
        self._complete()

    def cancel(self) -> bool:
        """決めた分は残して終える。"""
        active = bool(self.points)
        self._complete()
        self._pressed = None
        return active

    def undo(self) -> bool:
        if not self.points:
            return False
        self.points = self._steps.pop() if self._steps else []
        self.path = []
        return True

    def overlay(self) -> Overlay:
        points = self.path or self.points
        if len(points) < 2:
            return Overlay(snap=self.target)
        wire = WireShape(tuple(points)).with_style(self.editor.style)
        return Overlay(preview=[wire], snap=self.target)


class SymbolTool(Tool):
    """選んだ記号を、クリックするたびに1つ置く。"""

    name = "symbol"
    hint = "置く位置をクリック（Yで90°回転。配線の途中に置くと、間に挟まる。Escで終了）"

    def __init__(self, editor, key: str) -> None:
        super().__init__(editor)
        self.key = key
        doc = editor.doc
        label = numbered(doc, SYMBOLS[key].prefix)
        self.shape = SymbolShape(key, (0.0, 0.0), scale=doc.sheet.unit, label=label)
        self.target: Snap | None = None
        self._last: Pointer | None = None

    def turn(self, angle: float, mirror: bool) -> None:
        self.shape = self.shape.transformed(Motion.about(self.shape.center, angle, mirror))
        if self._last:
            self.move(self._last)

    def fields(self):
        return [Field(*measure) for measure in self.shape.measures[:2]]

    def set_field(self, index, value):
        self.shape = self.shape.with_measure(index, value)

    def move(self, ev: Pointer) -> None:
        ed, self._last = self.editor, ev
        shape = replace(self.shape, center=ev.point)
        joints = [
            (dist(port.point, snap.point), port.point, snap)
            for port in shape.ports
            if (snap := ed.joint(port.point, ev.px))
        ]
        if joints:  # 端子を、相手の端子や配線に合わせる
            _, p, self.target = min(joints, key=lambda item: item[0])
            (x, y), (cx, cy) = self.target.point, ev.point
            # 端子の位置から逆算すると端数が出るので、丸めておく
            shape = replace(shape, center=(round(cx + x - p[0], 9), round(cy + y - p[1], 9)))
        else:
            self.target = None
            shape = replace(shape, center=find_snap((), ev.point, 0, ed.grid).point)
        self.shape = shape

    def down(self, ev: Pointer) -> None:
        self.move(ev)
        ed = self.editor
        shape = self.shape.with_style(ed.style)
        ed.commit(opened(ed.doc, shape).add(shape))
        self.shape = replace(self.shape, label=following(ed.doc, self.shape.label))

    def overlay(self) -> Overlay:
        if not self._last:
            return Overlay()
        return Overlay(preview=[self.shape.with_style(self.editor.style)], snap=self.target)


def opened(doc: Document, symbol: SymbolShape) -> Document:
    """記号の2つの端子が同じ配線の直線部分に載るとき、その間の配線を取り除く。"""
    changes: dict[int, list[Shape]] = {}
    for wire in doc.wires:
        chain = wire.chains[0]
        on = [port.point for port in symbol.ports if wire.distance(port.point) <= TOL]
        spots = sorted((chain.locate(p), p) for p in on)
        for (s, p), (t, q) in zip(spots, spots[1:]):
            if t - s > SLIVER and abs(t - s - dist(p, q)) <= SLIVER:
                ends = (0.0, s), (t, chain.length)
                changes[wire.id] = [shape_from_chain(chain.sub(a, b)) for a, b in ends if b - a > SLIVER]
                break
    return doc.substitute(changes) if changes else doc


# --- 名前の番号 -------------------------------------------------------------


def numbered(doc: Document, prefix: str) -> str:
    """まだ使っていない番号を付けた名前。R1、R2まであればR3。"""
    if not prefix:
        return ""
    used = [_split(s.label) for s in doc.shapes if isinstance(s, SymbolShape)]
    return f"{prefix}{max((n for head, n in used if head == prefix and n is not None), default=0) + 1}"


def following(doc: Document, label: str) -> str:
    """labelの次に使う名前。番号のない名前は、そのまま使う。"""
    head, number = _split(label)
    return label if number is None else numbered(doc, head)


def _split(label: str) -> tuple[str, int | None]:
    m = re.fullmatch(r"(.*?[^0-9])([0-9]{1,9})", label)
    return (m[1], int(m[2])) if m else (label, None)
