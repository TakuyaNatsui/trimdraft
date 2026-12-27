"""線分と円弧。座標はmm・y軸上向き、角度はラジアン・反時計回りが正。"""

from __future__ import annotations

import cmath
import math
from dataclasses import dataclass, field
from functools import cached_property
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .spans import Bezier

Point = tuple[float, float]
BBox = tuple[float, float, float, float]  # xmin, ymin, xmax, ymax

# 2点を同一とみなす距離 [mm]
TOL = 1e-6


# 線が近似しているベジエ曲線と、その円弧の列の上での始点と終点の位置
Origin = tuple["Bezier", float, float]


def _part(origin: Origin | None, t0: float, t1: float) -> Origin | None:
    """線のt0からt1までの部分の由来。線を延ばしたときは、もう元の曲線の一部ではない。"""
    if origin is None or min(t0, t1) < -1e-9 or max(t0, t1) > 1 + 1e-9:
        return None
    b, s0, s1 = origin
    a, c = (s0 if t <= 0 else s1 if t >= 1 else s0 + (s1 - s0) * t for t in (t0, t1))
    return b, a, c


def _back(origin: Origin | None) -> Origin | None:
    return origin and (origin[0], origin[2], origin[1])


def dist(a: Point, b: Point) -> float:
    return math.hypot(b[0] - a[0], b[1] - a[1])


def bbox_of(points) -> BBox:
    xs, ys = zip(*points)
    return min(xs), min(ys), max(xs), max(ys)


def overlaps(a: BBox, b: BBox, margin: float) -> bool:
    """2つの範囲が、marginまでのすき間を許して重なるか。"""
    return (
        a[0] <= b[2] + margin
        and b[0] <= a[2] + margin
        and a[1] <= b[3] + margin
        and b[1] <= a[3] + margin
    )


def unit(angle: float) -> complex:
    """角度の向きの単位ベクトル。90°刻みでは端数を出さない。"""
    quarters = angle / (math.pi / 2)
    if abs(quarters - round(quarters)) < 1e-12:
        return (1 + 0j, 1j, -1 + 0j, -1j)[round(quarters) % 4]
    return complex(math.cos(angle), math.sin(angle))


@dataclass(frozen=True)
class Motion:
    """回転・反転・拡大縮小・移動の組み合わせ。

    点を複素数とみなして z → turn·z + shift で写す。flipなら、先にzの上下を反転する。
    """

    turn: complex = 1 + 0j
    shift: complex = 0j
    flip: bool = False

    @classmethod
    def about(cls, center: Point, angle: float, mirror: bool = False) -> Motion:
        """centerのまわりの回転。mirrorなら、先に左右を反転する。"""
        turn = -unit(angle) if mirror else unit(angle)
        c = complex(*center)
        return cls(turn, c - turn * (c.conjugate() if mirror else c), mirror)

    def __call__(self, p: Point) -> Point:
        z = self.turn * complex(p[0], -p[1] if self.flip else p[1]) + self.shift
        return z.real, z.imag

    @property
    def inverse(self) -> Motion:
        turn, shift = 1 / self.turn, -self.shift / self.turn
        if self.flip:
            turn, shift = turn.conjugate(), shift.conjugate()
        return Motion(turn, shift, self.flip)


@dataclass(frozen=True)
class Line:
    p0: Point
    p1: Point
    origin: Origin | None = field(default=None, compare=False, repr=False)

    def point(self, t: float) -> Point:
        """t=0で始点、t=1で終点。"""
        return (
            self.p0[0] + (self.p1[0] - self.p0[0]) * t,
            self.p0[1] + (self.p1[1] - self.p0[1]) * t,
        )

    @cached_property
    def length(self) -> float:
        return dist(self.p0, self.p1)

    @cached_property
    def bbox(self) -> BBox:
        return bbox_of((self.p0, self.p1))

    def distance(self, p: Point) -> float:
        dx, dy = self.p1[0] - self.p0[0], self.p1[1] - self.p0[1]
        n = dx * dx + dy * dy
        if n == 0:
            return dist(p, self.p0)
        t = ((p[0] - self.p0[0]) * dx + (p[1] - self.p0[1]) * dy) / n
        return dist(p, self.point(max(0.0, min(1.0, t))))

    def carrier_param(self, p: Point) -> float:
        """pに最も近い、延長線上の媒介変数。線分の外では0未満か1超になる。"""
        dx, dy = self.p1[0] - self.p0[0], self.p1[1] - self.p0[1]
        return ((p[0] - self.p0[0]) * dx + (p[1] - self.p0[1]) * dy) / (dx * dx + dy * dy)

    def nearest_param(self, p: Point) -> float:
        return max(0.0, min(1.0, self.carrier_param(p)))

    def direction(self, t: float) -> Point:
        """進む向きの単位ベクトル。"""
        n = self.length
        return (self.p1[0] - self.p0[0]) / n, (self.p1[1] - self.p0[1]) / n

    def sub(self, t0: float, t1: float) -> Line:
        """t0からt1までの部分。範囲外を指定すると延長になる。"""
        return Line(
            self.p0 if t0 == 0 else self.point(t0),
            self.p1 if t1 == 1 else self.point(t1),
            _part(self.origin, t0, t1),
        )

    def reversed(self) -> Line:
        return Line(self.p1, self.p0, _back(self.origin))

    def moved(self, dx: float, dy: float) -> Line:
        return Line((self.p0[0] + dx, self.p0[1] + dy), (self.p1[0] + dx, self.p1[1] + dy))

    def transformed(self, m: Motion) -> Line:
        return Line(m(self.p0), m(self.p1))


@dataclass(frozen=True)
class Arc:
    """円弧。sweepは符号付きの中心角で、±2πなら全円。"""

    center: Point
    radius: float
    angle: float  # 始点の角度
    sweep: float
    origin: Origin | None = field(default=None, compare=False, repr=False)

    def point(self, t: float) -> Point:
        a = self.angle + self.sweep * t
        return (
            self.center[0] + self.radius * math.cos(a),
            self.center[1] + self.radius * math.sin(a),
        )

    @cached_property
    def p0(self) -> Point:
        return self.point(0.0)

    @cached_property
    def p1(self) -> Point:
        return self.point(1.0)

    @cached_property
    def length(self) -> float:
        return self.radius * abs(self.sweep)

    @property
    def full(self) -> bool:
        return abs(self.sweep) >= math.tau - 1e-12

    def param(self, angle: float) -> float:
        """角度に対応する媒介変数t。円弧の範囲外では1より大きくなる。"""
        rel = angle - self.angle if self.sweep > 0 else self.angle - angle
        return (rel % math.tau) / abs(self.sweep)

    @cached_property
    def bbox(self) -> BBox:
        points = [self.p0, self.p1]
        cx, cy = self.center
        r = self.radius
        for k, q in enumerate(((cx + r, cy), (cx, cy + r), (cx - r, cy), (cx, cy - r))):
            if self.param(k * math.pi / 2) <= 1:
                points.append(q)
        return bbox_of(points)

    def distance(self, p: Point) -> float:
        angle = math.atan2(p[1] - self.center[1], p[0] - self.center[0])
        if self.param(angle) <= 1:
            return abs(dist(p, self.center) - self.radius)
        return min(dist(p, self.p0), dist(p, self.p1))

    def carrier_param(self, p: Point) -> float:
        """pの方向にある、円周上の媒介変数。円弧の範囲外では1より大きくなる。"""
        return self.param(math.atan2(p[1] - self.center[1], p[0] - self.center[0]))

    def nearest_param(self, p: Point) -> float:
        t = self.carrier_param(p)
        if t <= 1:
            return t
        return 0.0 if dist(p, self.p0) <= dist(p, self.p1) else 1.0

    def direction(self, t: float) -> Point:
        a = self.angle + self.sweep * t
        s = math.copysign(1.0, self.sweep)
        return -math.sin(a) * s, math.cos(a) * s

    def sub(self, t0: float, t1: float) -> Arc:
        angle, sweep = self.angle + self.sweep * t0, self.sweep * (t1 - t0)
        return Arc(self.center, self.radius, angle, sweep, _part(self.origin, t0, t1))

    def reversed(self) -> Arc:
        return Arc(self.center, self.radius, self.angle + self.sweep, -self.sweep, _back(self.origin))

    def moved(self, dx: float, dy: float) -> Arc:
        return Arc((self.center[0] + dx, self.center[1] + dy), self.radius, self.angle, self.sweep)

    def transformed(self, m: Motion) -> Arc:
        s = -1 if m.flip else 1
        angle = math.remainder(s * self.angle + cmath.phase(m.turn), math.tau)
        return Arc(m(self.center), self.radius * abs(m.turn), angle, s * self.sweep)

    @classmethod
    def through(cls, p0: Point, p1: Point, via: Point) -> Arc | None:
        """p0からviaを通ってp1に至る円弧。3点がほぼ一直線ならNone。"""
        ax, ay = p1[0] - p0[0], p1[1] - p0[1]
        bx, by = via[0] - p0[0], via[1] - p0[1]
        cross = ax * by - ay * bx
        chord = math.hypot(ax, ay)
        if chord <= TOL or abs(cross) / chord <= TOL:
            return None
        a2, b2 = ax * ax + ay * ay, bx * bx + by * by
        ux = (by * a2 - ay * b2) / (2 * cross)
        uy = (ax * b2 - bx * a2) / (2 * cross)
        start = math.atan2(-uy, -ux)
        end = math.atan2(ay - uy, ax - ux)
        # viaが弦p0→p1の左側にあれば時計回りになる
        sweep = -((start - end) % math.tau) if cross > 0 else (end - start) % math.tau
        return cls((p0[0] + ux, p0[1] + uy), math.hypot(ux, uy), start, sweep)


Curve = Line | Arc
