"""寸法と中心線を付けるツール。"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace
from itertools import product

from ..geometry import TOL, Arc, Chain, Curve, Line, Point, dist
from ..model import (
    THIN,
    AngularDim,
    CenterLine,
    CenterMark,
    CurveShape,
    Dimension,
    LinearDim,
    Note,
    PresetShape,
    RadialDim,
    Shape,
    ShapeError,
    Style,
    shape_from_chain,
)
from .snap import Snap, find_snap
from .tools import SNAP_PX, Overlay, Pointer, Tool

PARALLEL = 1e-6  # 2本の線を平行とみなす、向きの差 [rad]


@dataclass(frozen=True)
class _Pick:
    """寸法を付ける相手。1本の線か、1つの点。"""

    curve: Curve | None = None
    point: Point | None = None

    @property
    def mark(self) -> list[Shape]:
        """選んでいることを示す図形。"""
        if self.curve is None:
            return []
        full = isinstance(self.curve, Arc) and self.curve.full
        return [shape_from_chain(Chain((self.curve,), full))]

    @property
    def spot(self) -> Point | None:
        """距離を測るときの点。円では中心。直線ならNone。"""
        return self.curve.center if isinstance(self.curve, Arc) else self.point


class NoteTool(Tool):
    """選んだ線や点に、注記を付けるツール。"""

    def __init__(self, editor) -> None:
        super().__init__(editor)
        self.picks: list[_Pick] = []
        self.under: _Pick | None = None  # カーソルの下にある、選べる線や点
        self.note: Note | None = None  # クリックすると付く注記
        self.target: Snap | None = None
        self.problem = ""

    @property
    def unit(self) -> float:
        return self.editor.doc.sheet.unit

    def _curve(self, ev: Pointer) -> Curve | None:
        """カーソルの下の直線か円弧。曲線を近似している円弧は含めない。"""
        shape_id = self.editor.pick(ev, notes=False)
        if shape_id is None:
            return None
        shape = self.editor.doc.get(shape_id)
        chain = min(shape.chains, key=lambda c: min(e.distance(ev.point) for e in c.curves))
        i = min(range(len(chain.curves)), key=lambda i: chain.curves[i].distance(ev.point))
        return None if _is_freeform(shape, chain, i) else chain.curves[i]

    def _attach(self, note: Note) -> None:
        ed = self.editor
        dash = "solid" if isinstance(note, Dimension) else "chain"
        note = note.with_style(Style(stroke=ed.style.stroke, width=THIN, dash=dash))
        if any(replace(s, id=0, style=note.style) == note for s in ed.doc.shapes):
            ed.message = "同じものが、すでに付いています"
        else:
            ed.commit(ed.doc.add(note))
        self.cancel()

    def cancel(self) -> bool:
        active = bool(self.picks)
        self.picks = []
        self.under = self.note = self.target = None
        self.problem = ""
        return active

    def overlay(self) -> Overlay:
        marks = [s for pick in (*self.picks, self.under) if pick for s in pick.mark]
        note = [self.note] if self.note else []
        return Overlay(preview=marks + note, snap=self.target, label=self.problem)


def _is_freeform(shape: Shape, chain: Chain, index: int) -> bool:
    """楕円や曲線の一部か。半径や中心に意味がないので、寸法の対象にしない。"""
    curve, n = chain.curves[index], len(chain.curves)
    if isinstance(curve, Line):
        return False
    if isinstance(shape, CurveShape):
        return True
    if not isinstance(shape, PresetShape):
        return False
    # 近似した円弧は、半径の違う円弧となめらかにつながっている
    for j, at, other in ((index - 1, 0, 1), (index + 1, 1, 0)):
        if chain.closed or 0 <= j < n:
            near = chain.curves[j % n]
            (ax, ay), (bx, by) = curve.direction(at), near.direction(other)
            if isinstance(near, Arc) and near != curve and ax * bx + ay * by > 1 - 1e-6:
                return True
    return False


def _angle(line: Line) -> float:
    return math.atan2(line.p1[1] - line.p0[1], line.p1[0] - line.p0[0])


# --- 寸法 ---------------------------------------------------------------


class DimensionTool(NoteTool):
    """線か点を選び、寸法を置く位置をクリックする。選んだものに応じて寸法の種類が決まる。"""

    name = "dimension"

    @property
    def hint(self) -> str:
        if not self.picks:
            return "寸法を付ける線や円、または1つ目の点をクリック（Shiftで中点なども選べます）"
        if len(self.picks) == 1 and self.picks[0].point:
            return "2つ目の点か線をクリック（Escで取り消し）"
        if len(self.picks) == 1:
            return "寸法を置く位置をクリック。別の線や点を選ぶと、間の距離か角度になります"
        return "寸法を置く位置をクリック（Shiftで2点に平行、Escで取り消し）"

    def _find(self, ev: Pointer) -> _Pick | None:
        """カーソルの下の点か線。線の端に近ければ、点を選ぶ。"""
        snap = find_snap(self.editor.doc.outlines, ev.point, SNAP_PX * ev.px, None)
        if snap.kind in ("end", "int", "center") or (ev.shift and snap.kind):
            first = self.picks[0].curve if self.picks else None
            if first and min(dist(snap.point, p) for p in (first.p0, first.p1)) <= TOL:
                return None  # 選んだ線自身の端は、相手にならない
            self.target = snap
            return _Pick(point=snap.point)
        curve = self._curve(ev)
        return _Pick(curve=curve) if curve else None

    def _aim(self, ev: Pointer) -> None:
        self.under = self.note = self.target = None
        self.problem = ""
        if len(self.picks) < 2:
            self.under = self._find(ev)
        at = self._spot(ev)
        if self.under:
            try:
                self.note = self._build([*self.picks, self.under], at, ev.shift)
                return
            except ShapeError as e:  # 組み合わせても寸法にならない相手は、選べない
                self.under = self.target = None
                self.problem = str(e)
        try:
            self.note = self._build(self.picks, at, ev.shift)
        except ShapeError as e:
            self.problem = str(e)
        if self.note:
            self.problem = ""

    def _spot(self, ev: Pointer) -> Point:
        """寸法を置く位置。グリッドにそろえる。"""
        ed = self.editor
        return find_snap((), ev.point, 0, ed.grid_size if ed.grid_snap else None).point

    def _build(self, picks: list[_Pick], at: Point, aligned: bool) -> Note | None:
        unit = self.unit
        if not picks:
            return None
        if len(picks) == 1:
            curve = picks[0].curve
            if curve is None:
                return None
            if isinstance(curve, Arc):  # 半円より大きい円弧は、直径で表す
                diameter = abs(curve.sweep) > math.pi + 1e-6
                return RadialDim(curve.center, curve.p0, at, diameter, unit=unit)
            return _between(curve.p0, curve.p1, at, aligned, unit)
        a, b = picks
        if a.spot and b.spot:
            return _between(a.spot, b.spot, at, aligned, unit)
        if a.spot or b.spot:
            line, spot = (b.curve, a.spot) if a.spot else (a.curve, b.spot)
            end = min((line.p0, line.p1), key=lambda p: dist(p, spot))
            return LinearDim(spot, end, at, _normal(line), unit=unit)
        c, d = a.curve, b.curve
        if abs(math.sin(_angle(d) - _angle(c))) > PARALLEL:
            return AngularDim(c.p0, c.p1, d.p0, d.p1, at, unit=unit)
        p, q = min(product((c.p0, c.p1), (d.p0, d.p1)), key=lambda pair: dist(*pair))
        return LinearDim(p, q, at, _normal(c), unit=unit)

    def move(self, ev: Pointer) -> None:
        self._aim(ev)

    def down(self, ev: Pointer) -> None:
        self._aim(ev)
        if self.under:
            self.picks.append(self.under)
            self._aim(ev)
        elif self.note:
            self._attach(self.note)
        else:
            self.editor.message = self.problem or (
                "" if self.picks else "寸法を付ける線や点をクリックしてください"
            )


def _normal(line: Line) -> float:
    """線に垂直な向き。"""
    return math.remainder(_angle(line) + math.pi / 2, math.pi)


def _between(p: Point, q: Point, at: Point, aligned: bool, unit: float) -> LinearDim:
    """2点の間の寸法。上下に置けば水平、左右に置けば垂直、それ以外では2点に平行に測る。"""
    axis = None
    (x0, x1), (y0, y1) = sorted((p[0], q[0])), sorted((p[1], q[1]))
    if not aligned and x1 - x0 > TOL and y1 - y0 > TOL:
        beside_x, beside_y = x0 <= at[0] <= x1, y0 <= at[1] <= y1
        if beside_x != beside_y:
            axis = 0.0 if beside_x else math.pi / 2
    return LinearDim(p, q, at, axis, unit=unit)


# --- 中心線 --------------------------------------------------------------


class CenterTool(NoteTool):
    """円なら十字の中心線、向かい合う2本の直線なら真ん中の中心線を付ける。"""

    name = "center"

    @property
    def hint(self) -> str:
        if self.picks:
            return "向かい合う線をクリック（Escで取り消し）"
        return "円か円弧をクリック、または向かい合う2本の線を順にクリック"

    def _aim(self, ev: Pointer) -> None:
        self.under = self.note = None
        self.problem = ""
        curve = self._curve(ev)
        if curve is None:
            return
        try:
            if isinstance(curve, Arc):
                if not self.picks:
                    self.note = CenterMark(curve.center, curve.p0, unit=self.unit)
            elif not self.picks:
                self.under = _Pick(curve)
            elif curve != self.picks[0].curve:
                self.note = self._line(self.picks[0].curve, curve)
                self.under = _Pick(curve)
        except ShapeError as e:
            self.problem = str(e)

    def _line(self, a: Line, b: Line) -> CenterLine:
        turn = math.cos(_angle(b) - _angle(a))
        apart = max(dist(p, a.point(a.carrier_param(p))) for p in (b.p0, b.p1))
        if abs(turn) < 0.5 or apart <= TOL:
            raise ShapeError("向かい合う線をクリックしてください")
        ends = (b.p0, b.p1) if turn > 0 else (b.p1, b.p0)
        return CenterLine(a.p0, a.p1, *ends, unit=self.unit)

    def move(self, ev: Pointer) -> None:
        self._aim(ev)

    def down(self, ev: Pointer) -> None:
        self._aim(ev)
        if self.note:
            self._attach(self.note)
        elif self.under:
            self.picks.append(self.under)
            self._aim(ev)
        else:
            self.editor.message = self.problem or "円か直線をクリックしてください"
