"""端点でつながった線の並び。

並びの上の位置は、始点から線に沿って測った長さ[mm]で表す。閉じた並びでは、
終点と始点は同じ位置になる。
"""

from __future__ import annotations

import math
from bisect import bisect_right
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from functools import cached_property

from .curves import Arc, Curve, Line, Point, dist
from .intersect import same_carrier

# これより短い切れ端は作らない [mm]
SLIVER = 1e-5


@dataclass(frozen=True)
class Chain:
    curves: tuple[Curve, ...]
    closed: bool = False

    @cached_property
    def offsets(self) -> tuple[float, ...]:
        """各線の始点の位置。最後に全長を加えてある。"""
        result = [0.0]
        for c in self.curves:
            result.append(result[-1] + c.length)
        return tuple(result)

    @property
    def length(self) -> float:
        return self.offsets[-1]

    @property
    def p0(self) -> Point:
        return self.curves[0].p0

    @property
    def p1(self) -> Point:
        return self.curves[-1].p1

    def position(self, index: int, p: Point) -> float:
        """index番目の線の上にある点pの位置。"""
        c = self.curves[index]
        return self.offsets[index] + c.nearest_param(p) * c.length

    def locate(self, p: Point) -> float:
        """pに最も近い点の位置。"""
        index = min(range(len(self.curves)), key=lambda i: self.curves[i].distance(p))
        return self.position(index, p)

    def index_at(self, s: float) -> int:
        """位置sを含む線の番号。"""
        return max(0, min(len(self.curves) - 1, bisect_right(self.offsets, s) - 1))

    def distinct(self, positions: Iterable[float]) -> list[float]:
        """位置を昇順に並べ、ほぼ同じものをまとめる。

        頂点のすぐ近くは頂点にそろえる。開いた並びの両端は含めない。
        """
        total = self.length
        result: list[float] = []
        for s in sorted(self._to_vertex(s) for s in positions):
            if self.closed:
                s = 0.0 if s >= total else s
            elif s <= 0 or s >= total:
                continue
            result.append(s)
        result.sort()
        return [s for i, s in enumerate(result) if i == 0 or s - result[i - 1] > SLIVER]

    def _to_vertex(self, s: float) -> float:
        i = bisect_right(self.offsets, s)
        for v in self.offsets[max(0, i - 1) : i + 1]:
            if abs(s - v) <= SLIVER:
                return v
        return s

    def sub(self, s0: float, s1: float) -> Chain:
        """s0からs1までの開いた並び。閉じた並びでは、s1が全長を超えると始点をまたぐ。"""
        parts: list[Curve] = []
        for lap in range(2 if self.closed else 1):
            for c, offset in zip(self.curves, self.offsets):
                length = c.length
                a = max(s0 - lap * self.length - offset, 0.0)
                b = min(s1 - lap * self.length - offset, length)
                if b - a > SLIVER / 2:
                    # 端数の誤差で、頂点のすぐ手前で切れるのを防ぐ
                    t0 = 0.0 if a <= SLIVER / 2 else a / length
                    t1 = 1.0 if length - b <= SLIVER / 2 else b / length
                    parts.append(c.sub(t0, t1))
        return Chain(tuple(parts)).simplified()

    def dashes(self, pattern: Sequence[float]) -> Iterator[Chain]:
        """破線の、描く部分。patternは、描く長さと空ける長さの繰り返し。"""
        turn, left = 0, pattern[0]
        parts: list[Curve] = []
        for c in self.curves:
            at, length = 0.0, c.length
            while at < length:
                end = at + left if at + left < length - SLIVER / 2 else length
                if turn % 2 == 0:
                    parts.append(c.sub(at / length, end / length))
                left -= end - at
                at = end
                if left <= SLIVER / 2:
                    if parts:
                        yield Chain(tuple(parts))
                        parts = []
                    turn = (turn + 1) % len(pattern)
                    left = pattern[turn]
        if parts:
            yield Chain(tuple(parts))

    def reversed(self) -> Chain:
        return Chain(tuple(c.reversed() for c in reversed(self.curves)), self.closed)

    @property
    def encloses(self) -> bool:
        """面を囲むか。2本の線分を往復するだけの線は、閉じていても囲まない。"""
        return self.closed and (len(self.curves) > 2 or any(isinstance(c, Arc) for c in self.curves))

    def simplified(self) -> Chain:
        """同じ直線・同じ円の上でまっすぐ続く線を1本にまとめる。"""
        result: list[Curve] = []
        for c in self.curves:
            merged = _merge(result[-1], c) if result else None
            if merged:
                result[-1] = merged
            else:
                result.append(c)
        while self.closed and len(result) > 1 and (merged := _merge(result[-1], result[0])):
            result = [merged, *result[1:-1]]
        return Chain(tuple(result), self.closed)


def follows(a: Curve, b: Curve) -> bool:
    """同じベジエ曲線を近似した線で、aの続きがbになっているか。"""
    if not (a.origin and b.origin):
        return False
    (base, a0, a1), (other, b0, b1) = a.origin, b.origin
    return abs(a1 - b0) <= SLIVER and (a0 < a1) == (b0 < b1) and base == other


def _merge(a: Curve, b: Curve) -> Curve | None:
    """aの終点からbへ同じ向きに続くとき、1本にした線を返す。"""
    if (a.origin or b.origin) and not follows(a, b):
        return None
    origin = a.origin and (a.origin[0], a.origin[1], b.origin[2])
    if not same_carrier(a, b) or dist(a.p1, b.p0) > SLIVER:
        return None
    (ax, ay), (bx, by) = a.direction(1), b.direction(0)
    if ax * bx + ay * by <= 0:
        return None
    if isinstance(a, Line):
        return Line(a.p0, b.p1, origin)
    sweep = a.sweep + b.sweep
    if abs(sweep) >= math.tau - SLIVER / a.radius:
        sweep = math.copysign(math.tau, sweep)
    return Arc(a.center, a.radius, a.angle, sweep, origin)
