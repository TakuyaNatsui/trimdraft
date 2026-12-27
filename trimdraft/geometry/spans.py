"""ベジエ曲線と、その一部。

交点や合成の計算には、曲線を近似した円弧の列を使う。円弧にはどのベジエ曲線のどの範囲かを
記録してあり、切ったりつないだりした後でも、点とハンドルで編集できる曲線に戻せる。
"""

from __future__ import annotations

import math
from bisect import bisect_right
from collections.abc import Sequence
from dataclasses import dataclass, replace
from functools import cached_property, lru_cache

from .chain import Chain, follows
from .curves import TOL, Arc, Curve, Line, Motion, Point, dist
from .smooth import bezier

SAMPLES = 64  # 長さから媒介変数を求めるときの分割数


@dataclass(frozen=True)
class Bezier:
    """3次ベジエ曲線。c0とc1は、始点と終点のハンドルの先。端と同じ点なら、ハンドルはない。"""

    p0: Point
    c0: Point
    c1: Point
    p1: Point

    @property
    def points(self) -> tuple[Point, Point, Point, Point]:
        return self.p0, self.c0, self.c1, self.p1

    @property
    def chain(self) -> Chain:
        """曲線を近似した円弧の列。"""
        return _flattened(self)

    def halves(self, t: float) -> tuple[Bezier, Bezier]:
        """tで切った2つの曲線。形は変わらない。"""

        def mix(p: Point, q: Point) -> Point:
            return p[0] + (q[0] - p[0]) * t, p[1] + (q[1] - p[1]) * t

        a, b, c = mix(self.p0, self.c0), mix(self.c0, self.c1), mix(self.c1, self.p1)
        d, e = mix(a, b), mix(b, c)
        middle = mix(d, e)
        return Bezier(self.p0, a, d, middle), Bezier(middle, e, c, self.p1)

    def point(self, t: float) -> Point:
        return self.halves(t)[0].p1

    def reversed(self) -> Bezier:
        return Bezier(self.p1, self.c1, self.c0, self.p0)

    def transformed(self, m: Motion) -> Bezier:
        return Bezier(*map(m, self.points))

    def handle(self, end: int) -> Point | None:
        """始点（0）または終点（1）のハンドルの先。"""
        node, control = (self.p1, self.c1) if end else (self.p0, self.c0)
        return control if dist(node, control) > TOL else None

    def with_handle(self, end: int, p: Point) -> Bezier:
        return replace(self, c1=p) if end else replace(self, c0=p)

    def with_ends(self, p0: Point, p1: Point) -> Bezier:
        """両端を動かした曲線。ハンドルは、端と一緒に動く。"""

        def follow(control: Point, old: Point, new: Point) -> Point:
            if dist(control, old) <= TOL:
                return new
            return control[0] + new[0] - old[0], control[1] + new[1] - old[1]

        return Bezier(p0, follow(self.c0, self.p0, p0), follow(self.c1, self.p1, p1), p1)

    def param(self, s: float) -> float:
        """近似した円弧の列の、位置sに当たる媒介変数。"""
        chain = self.chain
        if s <= 0 or s >= chain.length:
            return 0.0 if s <= 0 else 1.0
        i = chain.index_at(s)
        c = chain.curves[i]
        x, y = c.point((s - chain.offsets[i]) / c.length)
        lengths = _lengths(self)
        want = s / chain.length * lengths[-1]
        k = min(bisect_right(lengths, want), SAMPLES) - 1
        step = lengths[k + 1] - lengths[k]
        t = guess = (k + ((want - lengths[k]) / step if step else 0.0)) / SAMPLES
        for _ in range(4):  # 長さから求めた値の近くで、最も近い点を探す
            a, b = self.halves(t)
            px, py = a.p1
            vx, vy = 3 * (b.c0[0] - a.c1[0]), 3 * (b.c0[1] - a.c1[1])
            speed = vx * vx + vy * vy
            if speed <= TOL:
                break
            t += ((x - px) * vx + (y - py) * vy) / speed
            t = max(0.0, guess - 0.5 / SAMPLES, min(1.0, guess + 0.5 / SAMPLES, t))
        return t


@lru_cache(maxsize=4096)
def _flattened(b: Bezier) -> Chain:
    chain = Chain(tuple(bezier(*b.points))).simplified()
    spots = zip(chain.curves, chain.offsets, chain.offsets[1:])
    return Chain(tuple(replace(c, origin=(b, s, t)) for c, s, t in spots))


@lru_cache(maxsize=256)
def _lengths(b: Bezier) -> list[float]:
    """曲線の始点から、媒介変数を等間隔に分けた各点までの長さ。"""
    points = [b.point(i / SAMPLES) for i in range(SAMPLES + 1)]
    result = [0.0]
    for p, q in zip(points, points[1:]):
        result.append(result[-1] + dist(p, q))
    return result


@dataclass(frozen=True)
class Span:
    """ベジエ曲線の、円弧の列の上での位置s0からs1までの部分。s0の方が大きければ逆向き。

    元の曲線のまま持つので、何度切っても、残った部分の円弧は変わらない。
    """

    bezier: Bezier
    s0: float
    s1: float

    @classmethod
    def whole(cls, b: Bezier) -> Span:
        return cls(b, 0.0, b.chain.length)

    @cached_property
    def curves(self) -> tuple[Curve, ...]:
        low, high = sorted((self.s0, self.s1))
        chain = self.bezier.chain
        if low > 0 or high < chain.length:
            chain = chain.sub(low, high)
        return (chain if self.s0 <= self.s1 else chain.reversed()).curves

    @cached_property
    def cubic(self) -> Bezier:
        """この部分だけを表すベジエ曲線。"""
        b, length = self.bezier, self.bezier.chain.length
        low, high = sorted((self.s0, self.s1))
        if high < length:
            b = b.halves(self.bezier.param(high))[0]
        if low > 0:
            t = self.bezier.param(low)
            top = self.bezier.param(high) if high < length else 1.0
            b = b.halves(t / top)[1]
        b = b if self.s0 <= self.s1 else b.reversed()
        return b.with_ends(self.p0, self.p1)

    @cached_property
    def p0(self) -> Point:
        return self._end(self.s0) or self.curves[0].p0

    @cached_property
    def p1(self) -> Point:
        return self._end(self.s1) or self.curves[-1].p1

    def _end(self, s: float) -> Point | None:
        """切っていない端では、計算の誤差が入らないように、元の曲線の端をそのまま使う。"""
        if s <= 0:
            return self.bezier.p0
        return self.bezier.p1 if s >= self.bezier.chain.length else None

    @property
    def length(self) -> float:
        return sum(c.length for c in self.curves)

    def moved(self, dx: float, dy: float) -> Span:
        return self.transformed(Motion(shift=complex(dx, dy)))

    def transformed(self, m: Motion) -> Span:
        if abs(abs(m.turn) - 1) > 1e-12:  # 大きさを変えると、円弧の分け方も変わる
            return Span.whole(self.cubic.transformed(m))
        new, old = self.bezier.transformed(m), self.bezier.chain.length
        length = new.chain.length
        return Span(new, *(length if s >= old else s for s in (self.s0, self.s1)))


def segments_of(chain: Chain) -> tuple[Curve | Span, ...]:
    """線の並びのうち、ベジエ曲線を近似した部分を、元の曲線に戻したもの。"""
    curves = list(chain.curves)
    starts = [i for i in range(1, len(curves)) if not follows(curves[i - 1], curves[i])]
    if chain.closed and starts and follows(curves[-1], curves[0]):
        # 曲線の途中から始まっている輪郭は、曲線の端から始まるようにする
        curves = curves[starts[0] :] + curves[: starts[0]]
        starts = [i for i in range(1, len(curves)) if not follows(curves[i - 1], curves[i])]
    result: list[Curve | Span] = []
    for a, b in zip([0, *starts], [*starts, len(curves)]):
        first, last = curves[a].origin, curves[b - 1].origin
        result.append(Span(first[0], first[1], last[2]) if first else curves[a])
    return tuple(result)


def arc_beziers(curves: Sequence[Curve]) -> list[Bezier]:
    """線分と円弧に、見分けられない程度まで合わせたベジエ曲線。"""
    result = []
    for c in curves:
        if isinstance(c, Line):
            result.append(Bezier(c.p0, c.point(1 / 3), c.point(2 / 3), c.p1))
            continue
        n = max(1, math.ceil(abs(c.sweep) / (math.pi / 4) - 1e-9))
        for i in range(n):
            part: Arc = c.sub(i / n, (i + 1) / n)
            reach = 4 / 3 * math.tan(abs(part.sweep) / 4) * part.radius
            (ax, ay), (bx, by) = part.direction(0), part.direction(1)
            (x0, y0), (x1, y1) = part.p0, part.p1
            a, b = (x0 + ax * reach, y0 + ay * reach), (x1 - bx * reach, y1 - by * reach)
            result.append(Bezier(part.p0, a, b, part.p1))
    return result


def beziers_through(points: Sequence[Point], directions: Sequence[Point], closed: bool) -> list[Bezier]:
    """各点をdirectionsの向きに通る曲線。円の上に並んだ点なら、ほぼ円弧になる。"""
    result = []
    n = len(points)
    for i in range(n if closed else n - 1):
        j = (i + 1) % n
        p, q, (ax, ay), (bx, by) = points[i], points[j], directions[i], directions[j]
        chord = dist(p, q)
        ux, uy = (q[0] - p[0]) / chord, (q[1] - p[1]) / chord
        # 円弧をベジエ曲線で表すときのハンドルの長さ。弦と逆を向くときは、直角のときの長さに抑える
        a, b = (2 / 3 * chord / (1 + max(0.0, x * ux + y * uy)) for x, y in ((ax, ay), (bx, by)))
        result.append(Bezier(p, (p[0] + ax * a, p[1] + ay * a), (q[0] - bx * b, q[1] - by * b), q))
    return result
