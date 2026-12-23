"""線分・円弧どうしの交点計算。

まず無限直線と全円の交点を求め、次に両方の線の上にある点だけを残す。
接点は1点として返す。同一直線上や同一円上で重なる線は、孤立した交点が
ないものとして空リストを返す。
"""

from __future__ import annotations

import math

from .curves import TOL, Arc, Curve, Line, Point, dist

# 接点の候補は相手の線からTOLまで離れうるため、線上にあるかの判定には余裕を持たせる
ON_CURVE = 2 * TOL


def intersections(a: Curve, b: Curve) -> list[Point]:
    return [
        p
        for p in carrier_intersections(a, b)
        if a.distance(p) <= ON_CURVE and b.distance(p) <= ON_CURVE
    ]


def carrier_intersections(a: Curve, b: Curve) -> list[Point]:
    """線分は無限直線、円弧は全円に延長したときの交点。"""
    if isinstance(a, Line) and isinstance(b, Line):
        return _line_line(a, b)
    if isinstance(a, Line):
        return _line_circle(a, b)
    if isinstance(b, Line):
        return _line_circle(b, a)
    return _circle_circle(a, b)


def same_carrier(a: Curve, b: Curve) -> bool:
    """同じ直線、または同じ円の上にあるか。"""
    if isinstance(a, Line) and isinstance(b, Line):
        long, short = (a, b) if a.length >= b.length else (b, a)
        ux, uy = long.direction(0)
        x, y = long.p0
        return all(abs((p[0] - x) * uy - (p[1] - y) * ux) <= TOL for p in (short.p0, short.p1))
    if isinstance(a, Arc) and isinstance(b, Arc):
        return dist(a.center, b.center) <= TOL and abs(a.radius - b.radius) <= TOL
    return False


def touch_points(a: Curve, b: Curve) -> list[Point]:
    """a上にあるbとの交点・接点と、重なっている区間の端。aをbで切る位置になる。"""
    points = intersections(a, b)
    if same_carrier(a, b) and not (isinstance(b, Arc) and b.full):
        points += [p for p in (b.p0, b.p1) if a.distance(p) <= ON_CURVE]
    return points


def _line_line(a: Line, b: Line) -> list[Point]:
    ax, ay = a.p1[0] - a.p0[0], a.p1[1] - a.p0[1]
    bx, by = b.p1[0] - b.p0[0], b.p1[1] - b.p0[1]
    cross = ax * by - ay * bx
    if abs(cross) <= 1e-12 * math.hypot(ax, ay) * math.hypot(bx, by):
        return []
    t = ((b.p0[0] - a.p0[0]) * by - (b.p0[1] - a.p0[1]) * bx) / cross
    return [a.point(t)]


def _line_circle(line: Line, arc: Arc) -> list[Point]:
    length = line.length
    if length == 0:
        return []
    ux, uy = (line.p1[0] - line.p0[0]) / length, (line.p1[1] - line.p0[1]) / length
    # 円の中心から直線に下ろした垂線の足
    s = (arc.center[0] - line.p0[0]) * ux + (arc.center[1] - line.p0[1]) * uy
    foot = (line.p0[0] + s * ux, line.p0[1] + s * uy)
    d = dist(foot, arc.center)
    if d > arc.radius + TOL:
        return []
    if d >= arc.radius - TOL:
        return [foot]
    h = math.sqrt(arc.radius**2 - d**2)
    return [(foot[0] - h * ux, foot[1] - h * uy), (foot[0] + h * ux, foot[1] + h * uy)]


def _circle_circle(a: Arc, b: Arc) -> list[Point]:
    d = dist(a.center, b.center)
    outer, inner = a.radius + b.radius, abs(a.radius - b.radius)
    if d <= TOL or d > outer + TOL or d < inner - TOL:
        return []
    ux, uy = (b.center[0] - a.center[0]) / d, (b.center[1] - a.center[1]) / d
    if d >= outer - TOL:  # 外接
        k, h = a.radius, 0.0
    elif d <= inner + TOL:  # 内接
        k, h = math.copysign(a.radius, a.radius - b.radius), 0.0
    else:
        k = (d * d + a.radius**2 - b.radius**2) / (2 * d)
        h = math.sqrt(max(0.0, a.radius**2 - k * k))
    foot = (a.center[0] + k * ux, a.center[1] + k * uy)
    if h == 0:
        return [foot]
    return [(foot[0] + h * uy, foot[1] - h * ux), (foot[0] - h * uy, foot[1] + h * ux)]
