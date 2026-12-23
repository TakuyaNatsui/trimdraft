"""縦横の倍率が違う拡大縮小も含む、図形の写し方。"""

from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass

from ..geometry import Curve, Line, Motion, Point, follow, tolerance


@dataclass(frozen=True)
class Affine:
    """x軸の単位ベクトルをuに、y軸の単位ベクトルをvに写し、さらにshiftだけ動かす。"""

    u: Point = (1.0, 0.0)
    v: Point = (0.0, 1.0)
    shift: Point = (0.0, 0.0)

    @classmethod
    def placing(cls, at: Point, degrees: float, sx: float, sy: float) -> Affine:
        """縦横に引き伸ばしてから回し、原点をatに置く。"""
        turn = Motion.about((0.0, 0.0), math.radians(degrees))
        return cls(turn((sx, 0.0)), turn((0.0, sy)), at)

    def __call__(self, p: Point) -> Point:
        x, y = self.turned(p)
        return x + self.shift[0], y + self.shift[1]

    def turned(self, d: Point) -> Point:
        """位置に関係のない、向きと長さだけを写したもの。"""
        return self.u[0] * d[0] + self.v[0] * d[1], self.u[1] * d[0] + self.v[1] * d[1]

    def after(self, first: Affine) -> Affine:
        """firstで写してから、さらにこれで写す。"""
        return Affine(self.turned(first.u), self.turned(first.v), self(first.shift))

    @property
    def motion(self) -> Motion | None:
        """円が円に写るなら、それと同じMotion。"""
        flips = self.u[0] * self.v[1] - self.u[1] * self.v[0] < 0
        turn = complex(*self.u)
        side = turn * (-1j if flips else 1j)
        if abs(side - complex(*self.v)) > 1e-9 * abs(turn):
            return None
        return Motion(turn, complex(*self.shift), flips)

    def curves(self, curves: Iterable[Curve]) -> list[Curve]:
        """写した線。円弧が楕円の一部になるときは、円弧の列で表す。"""
        motion = self.motion
        if motion:
            return [c.transformed(motion) for c in curves]
        result: list[Curve] = []
        for c in curves:
            if isinstance(c, Line):
                result.append(c.transformed(self))
                continue
            size = c.radius * max(math.hypot(*self.u), math.hypot(*self.v))
            parts = math.ceil(abs(c.sweep) / (math.pi / 2) - 1e-9)
            for i in range(parts):
                result += follow(
                    lambda t: self(c.point(t)),
                    lambda t: self.turned(c.direction(t)),
                    i / parts,
                    (i + 1) / parts,
                    tolerance(size),
                )
        return result
