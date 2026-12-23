"""配線: 水平と垂直の線だけでできた、開いた線。

端が部品の端子などに付いていれば、部品を動かしたときに付いて動く（links.py）。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
from functools import cached_property

from ..geometry import TOL, Chain, Curve, Line, Point, dist, tidy, with_end, with_start
from .shapes import (
    LIMIT,
    SHAPE_TYPES,
    Shape,
    ShapeError,
    _point,
    _shift,
    _snap_points,
    shape_from_chain,
)


@dataclass(frozen=True)
class WireShape(Shape):
    kind = "wire"

    points: tuple[Point, ...]

    def __post_init__(self) -> None:
        if len(self.points) < 2:
            raise ShapeError("配線の長さが0です")
        if not all(-LIMIT <= v <= LIMIT for p in self.points for v in p):
            raise ShapeError("座標または寸法が扱える範囲を超えています")
        for (x0, y0), (x1, y1) in zip(self.points, self.points[1:]):
            if (abs(x1 - x0) > TOL) == (abs(y1 - y0) > TOL):
                raise ShapeError("配線の線は、水平か垂直にしてください")

    @classmethod
    def through(cls, points: Sequence[Point]) -> WireShape:
        """重なる点や、まっすぐ続く途中の点を除いて作る。"""
        return cls(tuple(tidy(points)))

    @cached_property
    def curves(self) -> tuple[Curve, ...]:
        return tuple(Line(p, q) for p, q in zip(self.points, self.points[1:]))

    @cached_property
    def snap_points(self):
        return _snap_points(self.chains[0])

    @property
    def ends(self) -> tuple[Point, Point]:
        return self.points[0], self.points[-1]

    @property
    def grips(self):
        """両端と、両端のどちらにもつながらない線の中央。"""
        return *self.ends, *(c.point(0.5) for c in self.curves[1:-1])

    def with_grip(self, index, p):
        if index < 2:
            p0, p1 = self.ends
            return self._through(with_end(self.points, p) if index else with_start(self.points, p))
        return self.slid(index - 1, p)

    def slid(self, k: int, p: Point) -> WireShape:
        """k番目の線を、pを通る位置まで平行にずらす。両端の位置は変えない。"""
        a, b = self.points[k : k + 2]
        if abs(a[1] - b[1]) <= TOL:
            a, b = (a[0], p[1]), (b[0], p[1])
        else:
            a, b = (p[0], a[1]), (p[0], b[1])
        before, after = self.points[: max(k, 1)], self.points[min(k + 2, len(self.points) - 1) :]
        return self._through((*before, a, b, *after))

    def _through(self, points: Sequence[Point]) -> WireShape:
        return replace(self, points=tuple(tidy(points)))

    def with_ends(self, p0: Point, p1: Point, grid: float | None = None) -> WireShape | None:
        """両端を動かした配線。両端が重なって、線がなくなる場合はNone。"""
        a, b = self.ends
        shift = p0[0] - a[0], p0[1] - a[1]
        if dist(_shift(b, *shift), p1) <= TOL:
            return self.moved(*shift) if any(shift) else self
        points: Sequence[Point] = self.points
        if p0 != a:
            points = with_start(points, p0, grid)
        if p1 != b:
            (x, y) = points[0]
            points = with_end(points, p1, grid) if len(points) > 1 else [(x, y), (p1[0], y), p1]
        points = tidy(points)
        return replace(self, points=tuple(points)) if len(points) > 1 else None

    def moved(self, dx, dy):
        return replace(self, points=tuple(_shift(p, dx, dy) for p in self.points))

    def transformed(self, m):
        points = tuple(m(p) for p in self.points)
        if not (m.turn.real and m.turn.imag):  # 90°刻みの回転なら、縦横の配線のまま
            return replace(self, points=points)
        lines = tuple(Line(p, q) for p, q in zip(points, points[1:]))
        return replace(shape_from_chain(Chain(lines)), id=self.id, style=self.style)

    def kept(self, piece):
        if piece.closed or not all(isinstance(c, Line) for c in piece.curves):
            return piece
        try:
            return WireShape((piece.curves[0].p0, *(c.p1 for c in piece.curves)))
        except ShapeError:  # 斜めの線ができた
            return piece

    def describe(self):
        return f"配線 長さ {self.chains[0].length:.2f}"

    def to_dict(self):
        return {"id": self.id, "type": self.kind, "points": [list(p) for p in self.points]}

    @classmethod
    def from_dict(cls, data, id):
        raw = data.get("points")
        if not isinstance(raw, list):
            raise ShapeError("wireのpointsが正しくありません")
        return cls(tuple(_point(p, "wireの点") for p in raw), id=id)


SHAPE_TYPES[WireShape.kind] = WireShape
