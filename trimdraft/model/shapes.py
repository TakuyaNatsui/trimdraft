"""図形。すべて変更不可で、編集すると新しい図形を返す。"""

from __future__ import annotations

import cmath
import math
from collections.abc import Sequence
from dataclasses import dataclass, field, fields, replace
from functools import cached_property
from itertools import groupby
from typing import Any, ClassVar

from ..geometry import (
    TOL,
    Arc,
    BBox,
    Bezier,
    Chain,
    Curve,
    Line,
    Motion,
    Point,
    Region,
    Span,
    arc_beziers,
    bbox_of,
    beziers_through,
    contains,
    corners,
    dist,
    pieces,
    segments_of,
    signed_area,
    smooth_through,
    through_directions,
)
from .presets import PRESETS
from .style import Style

# 扱える座標・寸法の上限 [mm]
LIMIT = 1e7

# 向きの違いがこれ以下のつなぎ目は、曲線を編集するときに、なめらかなまま保つ [rad]
ALIGNED = 1e-3


class ShapeError(ValueError):
    """大きさが0、範囲外など、図形として成り立たない値。"""


@dataclass(frozen=True)
class Shape:
    kind: ClassVar[str]
    closed: ClassVar[bool] = False
    is_note: ClassVar[bool] = False  # 寸法や文字などの注記か（notes.py）
    is_outline: ClassVar[bool] = True  # トリムや合成などで、線や面として加工できるか
    turnable: ClassVar[bool] = True  # 回転・反転できるか

    id: int = field(default=0, kw_only=True)
    style: Style = field(default=Style(), kw_only=True)

    def __post_init__(self) -> None:
        for f in _geometry_fields(type(self)):
            value = getattr(self, f.name)
            for v in value if f.type == "Point" else (value,):
                if not -LIMIT <= v <= LIMIT:  # NaNもここで弾く
                    raise ShapeError("座標または寸法が扱える範囲を超えています")
        if not self._size() > TOL:
            raise ShapeError("図形の大きさが0です")

    # --- 図形ごとに定義するもの ---

    def _size(self) -> float:
        """0なら図形として成り立たない、代表的な大きさ。"""
        raise NotImplementedError

    @cached_property
    def curves(self) -> tuple[Curve, ...]:
        raise NotImplementedError

    @cached_property
    def snap_points(self) -> tuple[tuple[Point, str], ...]:
        """(点, 種類)。種類は end / mid / center / quad。"""
        raise NotImplementedError

    @property
    def grips(self) -> tuple[Point, ...]:
        """ドラッグで変形できる点。"""
        raise NotImplementedError

    def with_grip(self, index: int, p: Point) -> Shape:
        raise NotImplementedError

    def with_grip_shifted(self, index: int, p: Point) -> Shape:
        """Shiftを押しながらつまみを動かした図形。"""
        return self.with_grip(index, p)

    @property
    def stems(self) -> tuple[tuple[Point, Point], ...]:
        """曲線の点と、そのハンドルの先。"""
        return ()

    def moved(self, dx: float, dy: float) -> Shape:
        raise NotImplementedError

    def transformed(self, m: Motion) -> Shape:
        """回転・反転した図形。大きさを変えるMotionは渡さないこと。"""
        raise NotImplementedError

    def describe(self) -> str:
        raise NotImplementedError

    # --- 共通 ---

    def placed(self, m: Motion) -> Shape:
        """transformedと同じ。平行移動だけなら、端数が出ないように位置だけをずらす。"""
        if m.turn == 1 and not m.flip:
            return self.moved(m.shift.real, m.shift.imag)
        return self.transformed(m)

    @property
    def measures(self) -> tuple[tuple[str, str, float | str], ...]:
        """入力欄で直せる値。(名前, 単位, 値)。"""
        return ()

    def with_measure(self, index: int, value: float | str) -> Shape:
        """measuresの1つを変えた図形。"""
        raise NotImplementedError

    def with_style(self, style: Style) -> Shape:
        """書式を変えた図形。矢印や塗りは、使える図形にだけ残す。"""
        return replace(self, style=style.fit(self.closed))

    def kept(self, piece: Shape) -> Shape:
        """この図形を編集してできたpieceを、できれば元と同じ種類の図形に直したもの。"""
        return piece

    def grip_kind(self, index: int) -> str:
        """つまみの種類。size（変形）、adjust（形の調整）、handle（曲線の向きとふくらみ）。"""
        return "size"

    @property
    def pivot(self) -> Point:
        """回転・反転の中心。"""
        x0, y0, x1, y1 = self.bbox
        return (x0 + x1) / 2, (y0 + y1) / 2

    @cached_property
    def bbox(self) -> BBox:
        boxes = [c.bbox for c in self.curves]
        return bbox_of([b[:2] for b in boxes] + [b[2:] for b in boxes])

    @property
    def frame(self) -> BBox:
        """整列でそろえる範囲。"""
        return self.bbox

    @property
    def parts(self) -> tuple[Shape, ...]:
        """つながった線ごとに分けた図形。外周、穴、飾りの線の順で、1つだけなら自分自身。"""
        return (self,)

    @cached_property
    def chains(self) -> tuple[Chain, ...]:
        """partsと同じ順の、線の並び。"""
        return (Chain(self.curves, self.closed),)

    @property
    def faces(self) -> tuple[Chain, ...]:
        """面の縁になる、外周と穴。開いた線の図形では空になる。"""
        return tuple(c for c in self.chains if c.closed)

    def with_part(self, index: int, part: Shape) -> list[Shape]:
        """partsの1つを差し替えた図形。飾りの線は別の図形に分かれる。"""
        parts = list(self.parts)
        parts[index] = part
        return _assembled(parts)

    def without_part(self, index: int) -> list[Shape]:
        """partsの1つを除いた残りの図形。外周を除くと、穴も別々の図形になる。"""
        rest = [s for i, s in enumerate(self.parts) if i != index]
        return _assembled(rest) if index else rest

    @cached_property
    def snap_bbox(self) -> BBox:
        """円弧の中心のように、線から離れたスナップ点も含む範囲。"""
        return bbox_of([self.bbox[:2], self.bbox[2:], *(p for p, _ in self.snap_points)])

    @cached_property
    def spots(self) -> tuple[tuple[Point, str], ...]:
        """注記や配線を付けられる点。スナップ点のほかに、閉じた図形では真ん中も含む。"""
        return (*self.snap_points, (self.pivot, "center")) if self.closed else self.snap_points

    def spot_index(self, p: Point) -> int:
        """spotsのうち、pの位置にある点の番号。なければ-1。"""
        return next((k for k, (q, _) in enumerate(self.spots) if dist(p, q) <= TOL), -1)

    def distance(self, p: Point) -> float:
        return min(c.distance(p) for c in self.curves)

    def covers(self, p: Point) -> bool:
        """線から離れていても、クリックすれば選べる場所か。"""
        return self.style.filled and contains(self.faces, p)

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {"id": self.id, "type": self.kind}
        for f in _geometry_fields(type(self)):
            value = getattr(self, f.name)
            data[f.name] = list(value) if f.type == "Point" else value
        return data

    def saved(self) -> dict[str, Any]:
        """書式も含めた保存用のデータ。"""
        style = self.style.to_dict()
        return {**self.to_dict(), "style": style} if style else self.to_dict()

    @classmethod
    def from_dict(cls, data: dict[str, Any], id: int) -> Shape:
        values = {}
        for f in _geometry_fields(cls):
            read = _point if f.type == "Point" else _number
            values[f.name] = read(data.get(f.name), f"{cls.kind}の{f.name}")
        return cls(**values, id=id)


def _geometry_fields(cls: type[Shape]):
    return [f for f in fields(cls) if f.name not in ("id", "style", "unit")]


def _shift(p: Point, dx: float, dy: float) -> Point:
    return p[0] + dx, p[1] + dy


@dataclass(frozen=True)
class LineShape(Shape):
    kind = "line"

    p0: Point
    p1: Point

    def _size(self) -> float:
        return dist(self.p0, self.p1)

    @cached_property
    def curves(self) -> tuple[Curve, ...]:
        return (Line(self.p0, self.p1),)

    @cached_property
    def snap_points(self):
        return (self.p0, "end"), (self.p1, "end"), (self.curves[0].point(0.5), "mid")

    @property
    def grips(self):
        return self.p0, self.p1

    def with_grip(self, index, p):
        return replace(self, p0=p) if index == 0 else replace(self, p1=p)

    def moved(self, dx, dy):
        return replace(self, p0=_shift(self.p0, dx, dy), p1=_shift(self.p1, dx, dy))

    def transformed(self, m):
        return replace(self, p0=m(self.p0), p1=m(self.p1))

    @property
    def measures(self):
        angle = math.degrees(math.atan2(self.p1[1] - self.p0[1], self.p1[0] - self.p0[0]))
        return ("長さ", "mm", self._size()), ("角度", "°", angle)

    def with_measure(self, index, value):
        length, angle = _replaced(self.measures, index, value)
        return replace(self, p1=polar(self.p0, length, angle))

    def describe(self):
        (_, _, length), (_, _, angle) = self.measures
        return f"長さ {length:.2f}  角度 {angle:.2f}°"


@dataclass(frozen=True)
class RectShape(Shape):
    kind = "rect"
    closed = True

    corner: Point  # 左下
    width: float
    height: float

    @classmethod
    def from_corners(cls, a: Point, b: Point, id: int = 0) -> RectShape:
        x0, y0, x1, y1 = bbox_of((a, b))
        return cls((x0, y0), x1 - x0, y1 - y0, id=id)

    def _size(self) -> float:
        return min(self.width, self.height)

    @property
    def corners(self) -> tuple[Point, ...]:
        """左下から反時計回り。"""
        x, y = self.corner
        return (x, y), (x + self.width, y), (x + self.width, y + self.height), (x, y + self.height)

    @cached_property
    def curves(self) -> tuple[Curve, ...]:
        c = self.corners
        return tuple(Line(c[i], c[(i + 1) % 4]) for i in range(4))

    @cached_property
    def snap_points(self):
        x, y = self.corner
        return (
            *((p, "end") for p in self.corners),
            *((c.point(0.5), "mid") for c in self.curves),
            ((x + self.width / 2, y + self.height / 2), "center"),
        )

    @property
    def grips(self):
        return *self.corners, *(c.point(0.5) for c in self.curves)

    def with_grip(self, index, p):
        if index < 4:
            return self._spanning(p, self.corners[(index + 2) % 4])
        c = self.corners
        fixed, opposite = {
            4: (c[3], (c[1][0], p[1])),  # 下辺
            5: (c[0], (p[0], c[2][1])),  # 右辺
            6: (c[0], (c[1][0], p[1])),  # 上辺
            7: (c[1], (p[0], c[2][1])),  # 左辺
        }[index]
        return self._spanning(fixed, opposite)

    def _spanning(self, a: Point, b: Point) -> RectShape:
        return replace(RectShape.from_corners(a, b, self.id), style=self.style)

    def moved(self, dx, dy):
        return replace(self, corner=_shift(self.corner, dx, dy))

    def transformed(self, m):
        if not (m.turn.real and m.turn.imag):  # 90°刻みの回転なら、縦横の矩形のまま
            c = self.corners
            return self._spanning(m(c[0]), m(c[2]))
        x, y = self.corner
        center = x + self.width / 2, y + self.height / 2
        box = PresetShape("rect", center, self.width, self.height, id=self.id, style=self.style)
        return box.transformed(m)

    @property
    def measures(self):
        return ("幅", "mm", self.width), ("高さ", "mm", self.height)

    def with_measure(self, index, value):
        """左下の角は動かさない。"""
        width, height = _replaced(self.measures, index, value)
        return replace(self, width=width, height=height)

    def describe(self):
        return f"幅 {self.width:.2f}  高さ {self.height:.2f}"


@dataclass(frozen=True)
class CircleShape(Shape):
    kind = "circle"
    closed = True

    center: Point
    radius: float

    def _size(self) -> float:
        return self.radius

    @cached_property
    def curves(self) -> tuple[Curve, ...]:
        return (Arc(self.center, self.radius, 0.0, math.tau),)

    @cached_property
    def snap_points(self):
        return (self.center, "center"), *((p, "quad") for p in self.grips)

    @property
    def grips(self):
        (x, y), r = self.center, self.radius
        return (x + r, y), (x, y + r), (x - r, y), (x, y - r)

    def with_grip(self, index, p):
        return replace(self, radius=dist(self.center, p))

    def moved(self, dx, dy):
        return replace(self, center=_shift(self.center, dx, dy))

    def transformed(self, m):
        return replace(self, center=m(self.center))

    @property
    def measures(self):
        return (("直径", "mm", self.radius * 2),)

    def with_measure(self, index, value):
        (diameter,) = _replaced(self.measures, index, value)
        return replace(self, radius=diameter / 2)

    def describe(self):
        return f"半径 {self.radius:.2f}  直径 {self.radius * 2:.2f}"


@dataclass(frozen=True)
class ArcShape(Shape):
    kind = "arc"

    center: Point
    radius: float
    angle: float
    sweep: float

    def __post_init__(self) -> None:
        super().__post_init__()
        if self.radius <= 0 or abs(self.sweep) > math.tau:
            raise ShapeError("円弧の半径または中心角が正しくありません")

    @classmethod
    def through(cls, p0: Point, p1: Point, via: Point, id: int = 0) -> ArcShape:
        arc = _bend(p0, p1, via)
        return cls(arc.center, arc.radius, arc.angle, arc.sweep, id=id)

    def _size(self) -> float:
        return self.radius * abs(self.sweep)

    @cached_property
    def curves(self) -> tuple[Curve, ...]:
        return (Arc(self.center, self.radius, self.angle, self.sweep),)

    @cached_property
    def snap_points(self):
        p0, p1, mid = self.grips
        return (p0, "end"), (p1, "end"), (mid, "mid"), (self.center, "center")

    @property
    def grips(self):
        arc = self.curves[0]
        return arc.p0, arc.p1, arc.point(0.5)

    def with_grip(self, index, p):
        points = list(self.grips)
        points[index] = p
        return replace(ArcShape.through(*points, id=self.id), style=self.style)

    def moved(self, dx, dy):
        return replace(self, center=_shift(self.center, dx, dy))

    def transformed(self, m):
        arc = self.curves[0].transformed(m)
        return replace(self, center=arc.center, angle=arc.angle, sweep=arc.sweep)

    @property
    def measures(self):
        ends = (math.degrees(math.remainder(a, math.tau)) for a in (self.angle, self.angle + self.sweep))
        return (
            ("半径", "mm", self.radius),
            ("中心角", "°", math.degrees(abs(self.sweep))),
            *((name, "°", v) for name, v in zip(("始点の角度", "終点の角度"), ends)),
        )

    def with_measure(self, index, value):
        """中心は動かさない。角度は、直した端だけを同じ円の上で動かす。"""
        radius, turn, first, last = _replaced(self.measures, index, value)
        if index > 1:
            side = math.copysign(1.0, self.sweep)
            turn = side * (last - first) % 360
            if min(turn, 360 - turn) < 1e-9:
                raise ShapeError("始点と終点の角度は、違う値にしてください")
            angle = math.radians(first) if index == 2 else self.angle
            return replace(self, angle=angle, sweep=side * math.radians(turn))
        return replace(self, radius=radius, sweep=math.copysign(math.radians(turn), self.sweep))

    def describe(self):
        return f"半径 {self.radius:.2f}  中心角 {math.degrees(abs(self.sweep)):.2f}°"


@dataclass(frozen=True)
class PathShape(Shape):
    """線分、円弧、ベジエ曲線を端点でつないだ図形。トリムや結合の結果を表す。"""

    kind = "path"

    segments: tuple[Curve | Span, ...]
    is_closed: bool = False

    # 隣り合う線の端が、これ以上離れていたら壊れたデータとみなす [mm]
    MAX_GAP: ClassVar[float] = 1e-3

    def __post_init__(self) -> None:
        if not self.segments:
            raise ShapeError("線がありません")
        for c in self.segments:
            if isinstance(c, Span):
                values = (*(v for p in c.bezier.points for v in p), c.s0, c.s1)
            else:
                values = (*c.p0, *c.p1) if isinstance(c, Line) else (*c.center, c.radius, c.angle)
            if not all(-LIMIT <= v <= LIMIT for v in values):
                raise ShapeError("座標または寸法が扱える範囲を超えています")
            if isinstance(c, Arc) and not (c.radius > 0 and abs(c.sweep) <= math.tau):
                raise ShapeError("円弧の半径または中心角が正しくありません")
            if not c.length > TOL:
                raise ShapeError("長さが0の線があります")
        joints = list(zip(self.segments, self.segments[1:]))
        if self.is_closed:
            joints.append((self.segments[-1], self.segments[0]))
        if any(dist(a.p1, b.p0) > self.MAX_GAP for a, b in joints):
            raise ShapeError("線がつながっていません")

    @property
    def closed(self) -> bool:
        return self.is_closed

    @cached_property
    def curves(self) -> tuple[Curve, ...]:
        return tuple(x for c in self.segments for x in (c.curves if isinstance(c, Span) else (c,)))

    @cached_property
    def _has_spans(self) -> bool:
        return any(isinstance(c, Span) for c in self.segments)

    @cached_property
    def _pieces(self) -> list[tuple[int, ...]]:
        """線の番号。多数の円弧で表した曲線は、1本の線としてまとめて扱う。"""
        if not self._has_spans:
            return pieces(self.chains[0])
        result: list[tuple[int, ...]] = []
        for is_span, run in groupby(enumerate(self.segments), lambda item: isinstance(item[1], Span)):
            indexes, curves = zip(*run)
            groups = [(k,) for k in range(len(curves))] if is_span else pieces(Chain(curves))
            result += [tuple(indexes[k] for k in group) for group in groups]
        return result

    @cached_property
    def _vertices(self) -> tuple[Point, ...]:
        if not self._has_spans:
            return _vertices(self.chains[0], self._pieces)
        starts = tuple(self.segments[piece[0]].p0 for piece in self._pieces)
        return starts if self.is_closed else (*starts, self.segments[-1].p1)

    @cached_property
    def _handles(self) -> list[tuple[int, int, Point]]:
        """曲線のハンドル。線の番号、始点側（0）か終点側（1）か、ハンドルの先。"""
        spans = [(i, c.cubic) for i, c in enumerate(self.segments) if isinstance(c, Span)]
        return [(i, end, p) for i, b in spans for end in (0, 1) if (p := b.handle(end))]

    @cached_property
    def _arcs(self) -> list[int]:
        """単独の円弧の番号。"""
        return [p[0] for p in self._pieces if len(p) == 1 and isinstance(self.segments[p[0]], Arc)]

    @cached_property
    def snap_points(self):
        return _snap_points(self.chains[0])

    @property
    def grips(self):
        """頂点に続けて、円弧のふくらみを変える中央の点と、曲線のハンドル。"""
        middles = (self.segments[i].point(0.5) for i in self._arcs)
        return *self._vertices, *middles, *(p for _, _, p in self._handles)

    def grip_kind(self, index):
        return "handle" if index >= len(self._vertices) + len(self._arcs) else "size"

    @cached_property
    def stems(self):
        return tuple((self.segments[i].p1 if end else self.segments[i].p0, p) for i, end, p in self._handles)

    def with_grip(self, index, p):
        curves = list(self.segments)
        n = len(self._vertices)
        if self.grip_kind(index) == "handle":
            return self._with_handle(index - n - len(self._arcs), p, False)
        if index >= n:
            k = self._arcs[index - n]
            curves[k] = _bend(curves[k].p0, curves[k].p1, p)
            return self._aligned(curves)
        if self.is_closed and len(self._pieces) == 1 and not self._has_spans:  # 角が1つだけの曲線
            (x, y) = self._vertices[0]
            return self.moved(p[0] - x, p[1] - y)

        def reshape(piece: tuple[int, ...], start: Point | None, end: Point | None) -> None:
            part = [curves[i] for i in piece]
            ends = start or part[0].p0, end or part[-1].p1
            for i, c in zip(piece, _stretched(part, *ends)):
                curves[i] = c

        if index < len(self._pieces):
            reshape(self._pieces[index], p, None)
        if index > 0 or self.is_closed:
            reshape(self._pieces[index - 1], None, p)
        return self._aligned(curves)

    def with_grip_shifted(self, index, p):
        """ハンドルは、なめらかなつなぎ目なら角に、角ならなめらかにする。点からは、ハンドルを引き出す。"""
        n = len(self._vertices)
        if self.grip_kind(index) == "handle":
            return self._with_handle(index - n - len(self._arcs), p, True)
        if index >= n or not self._has_spans:
            return self.with_grip(index, p)
        x, y = self._vertices[index]
        curves = list(self.segments)
        after = self._pieces[index][0] if index < len(self._pieces) else None
        before = self._pieces[index - 1][-1] if index > 0 or self.is_closed else None
        for k, end in ((after, 0), (before, 1)):
            if k is None or isinstance(curves[k], Arc):
                continue
            tip = p if end == 0 or after is None else (2 * x - p[0], 2 * y - p[1])
            c = curves[k]
            b = c.cubic if isinstance(c, Span) else Bezier(c.p0, c.p0, c.p1, c.p1)
            curves[k] = Span.whole(b.with_handle(end, tip))
        return replace(self, segments=tuple(curves))

    def _next_to(self, i: int, end: int) -> int | None:
        """i番目の線の始点側（0）または終点側（1）につながる線の番号。"""
        j, n = i + (1 if end else -1), len(self.segments)
        return j % n if self.is_closed or 0 <= j < n else None

    def _with_handle(self, k: int, p: Point, toggle: bool) -> PathShape:
        """ハンドルを動かした図形。なめらかなつなぎ目は、反対側も合わせて、なめらかなまま保つ。

        toggleなら、なめらかなつなぎ目は角にし、角はなめらかにする。
        """
        i, end, _ = self._handles[k]
        curves = list(self.segments)
        (x, y), j = curves[i].cubic.points[3 * end], self._next_to(i, end)
        reach = dist((x, y), p)
        if j is not None and reach > TOL:
            before, after = (curves[i], curves[j]) if end else (curves[j], curves[i])
            if _smooth(before, after) != toggle:
                other = curves[j]
                if not isinstance(other, Span):  # 線分や円弧の向きは変えず、ハンドルをそれに合わせる
                    ux, uy = _heading(other, 1 - end)
                    along = (p[0] - x) * ux + (p[1] - y) * uy
                    if along * (-1 if end else 1) <= TOL:
                        raise ShapeError("ハンドルを、つながる線の側へは向けられません")
                    p = x + ux * along, y + uy * along
                elif tip := other.cubic.handle(1 - end):
                    k2 = dist((x, y), tip) / reach
                    tip = x - (p[0] - x) * k2, y - (p[1] - y) * k2
                    curves[j] = Span.whole(other.cubic.with_handle(1 - end, tip))
        curves[i] = Span.whole(curves[i].cubic.with_handle(end, p))
        return replace(self, segments=tuple(curves))

    def _aligned(self, curves: list[Curve | Span]) -> PathShape:
        """頂点を動かした後も、曲線と線分や円弧とのなめらかなつなぎ目を、なめらかなまま保つ。"""
        for i in range(len(curves)):
            j = self._next_to(i, 1)
            if j is None or isinstance(curves[i], Span) == isinstance(curves[j], Span):
                continue
            if _smooth(self.segments[i], self.segments[j]):
                k, end, other = (i, 1, curves[j]) if isinstance(curves[i], Span) else (j, 0, curves[i])
                ux, uy = _heading(other, 1 - end)
                b = curves[k].cubic
                (x, y), tip = b.points[3 * end], b.handle(end)
                reach = dist((x, y), tip) * (-1 if end else 1)
                curves[k] = Span.whole(b.with_handle(end, (x + ux * reach, y + uy * reach)))
        return replace(self, segments=tuple(curves))

    def moved(self, dx, dy):
        return replace(self, segments=tuple(c.moved(dx, dy) for c in self.segments))

    def transformed(self, m):
        return replace(self, segments=tuple(c.transformed(m) for c in self.segments))

    def describe(self):
        if all(isinstance(c, Span) for c in self.segments):
            name = "閉じた曲線" if self.is_closed else "曲線"
            return f"{name} {len(self._vertices)}点  長さ {self.chains[0].length:.2f}"
        name = "閉じた輪郭" if self.is_closed else "連続線"
        return f"{name} {len(self._pieces)}本  長さ {self.chains[0].length:.2f}"

    def to_dict(self):
        segments = [_segment_to_list(c) for c in self.segments]
        return {"id": self.id, "type": self.kind, "closed": self.is_closed, "segments": segments}

    @classmethod
    def from_dict(cls, data, id):
        raw, closed = data.get("segments"), data.get("closed")
        if not isinstance(raw, list) or not isinstance(closed, bool):
            raise ShapeError("pathのsegmentsまたはclosedが正しくありません")
        return cls(tuple(_segment_from_list(item) for item in raw), closed, id=id)


@dataclass(frozen=True)
class RegionShape(Shape):
    """穴のあいた図形。外周と穴を、それぞれ閉じた図形のまま持つ。"""

    kind = "region"
    closed = True

    loops: tuple[Shape, ...]  # 最初が外周、残りが穴

    def __post_init__(self) -> None:
        if len(self.loops) < 2:
            raise ShapeError("穴あき図形には、外周と1つ以上の穴が必要です")
        if any(isinstance(s, RegionShape) or not s.closed or len(s.parts) > 1 for s in self.loops):
            raise ShapeError("穴あき図形の外周と穴は、閉じた図形にしてください")

    @property
    def parts(self):
        return self.loops

    @cached_property
    def chains(self):
        return tuple(s.chains[0] for s in self.loops)

    @cached_property
    def curves(self) -> tuple[Curve, ...]:
        return tuple(c for s in self.loops for c in s.curves)

    @cached_property
    def snap_points(self):
        return tuple(p for s in self.loops for p in s.snap_points)

    @property
    def grips(self):
        return tuple(p for s in self.loops for p in s.grips)

    def _locate_grip(self, index: int) -> tuple[int, int]:
        """つまみが属する輪郭の番号と、その中での番号。"""
        for k, s in enumerate(self.loops):
            count = len(s.grips)
            if index < count:
                return k, index
            index -= count
        raise IndexError(index)

    def grip_kind(self, index):
        k, i = self._locate_grip(index)
        return self.loops[k].grip_kind(i)

    def with_grip(self, index, p):
        k, i = self._locate_grip(index)
        return self._with_loop(k, self.loops[k].with_grip(i, p))

    def with_grip_shifted(self, index, p):
        k, i = self._locate_grip(index)
        return self._with_loop(k, self.loops[k].with_grip_shifted(i, p))

    def _with_loop(self, k: int, new: Shape) -> RegionShape:
        return replace(self, loops=(*self.loops[:k], new, *self.loops[k + 1 :]))

    @property
    def stems(self):
        return tuple(stem for s in self.loops for stem in s.stems)

    def moved(self, dx, dy):
        return replace(self, loops=tuple(s.moved(dx, dy) for s in self.loops))

    def transformed(self, m):
        return replace(self, loops=tuple(s.transformed(m) for s in self.loops))

    def describe(self):
        outer, *holes = (abs(signed_area(c)) for c in self.chains)
        return f"穴あき図形 穴 {len(holes)}個  面積 {outer - sum(holes):.2f} mm²"

    def to_dict(self):
        loops = [s.to_dict() for s in self.loops]
        for item in loops:
            del item["id"]
        return {"id": self.id, "type": self.kind, "loops": loops}

    @classmethod
    def from_dict(cls, data, id):
        raw = data.get("loops")
        if not isinstance(raw, list):
            raise ShapeError("regionのloopsが正しくありません")
        # 穴あき図形の入れ子は、読み込む前に弾く
        if any(isinstance(item, dict) and item.get("type") == cls.kind for item in raw):
            raise ShapeError("穴あき図形の中に、穴あき図形は入れられません")
        return cls(tuple(_read_shape(item, 0) for item in raw), id=id)


@dataclass(frozen=True)
class CurveShape(Shape):
    """指定した点を順に通る、なめらかな曲線。"""

    kind = "curve"

    points: tuple[Point, ...]
    is_closed: bool = False
    # 点の間を1本ずつのベジエ曲線で結ぶか。Falseは以前の図面の曲線で、2本ずつの円弧で結ぶ
    cubic: bool = True

    def __post_init__(self) -> None:
        if len(self.points) < 3:
            raise ShapeError("曲線には3つ以上の点が必要です")
        if not all(-LIMIT <= v <= LIMIT for p in self.points for v in p):
            raise ShapeError("座標または寸法が扱える範囲を超えています")
        around = [*self.points, self.points[0]] if self.is_closed else self.points
        if any(dist(p, q) <= 1e-3 for p, q in zip(around, around[1:])):
            raise ShapeError("曲線の隣り合う点が近すぎます")

    @property
    def closed(self) -> bool:
        return self.is_closed

    @cached_property
    def curves(self) -> tuple[Curve, ...]:
        if self.cubic:
            directions = through_directions(self.points, self.is_closed)
            beziers = beziers_through(self.points, directions, self.is_closed)
        else:
            beziers = arc_beziers(smooth_through(self.points, self.is_closed))
        return tuple(c for b in beziers for c in b.chain.curves)

    @cached_property
    def snap_points(self):
        return tuple((p, "end") for p in self.points)

    @property
    def grips(self):
        return self.points

    def with_grip(self, index, p):
        return replace(self, points=(*self.points[:index], p, *self.points[index + 1 :]))

    def moved(self, dx, dy):
        return replace(self, points=tuple(_shift(p, dx, dy) for p in self.points))

    def transformed(self, m):
        return replace(self, points=tuple(m(p) for p in self.points))

    def describe(self):
        name = "閉じた曲線" if self.is_closed else "曲線"
        return f"{name} {len(self.points)}点  長さ {self.chains[0].length:.2f}"

    def to_dict(self):
        points = [list(p) for p in self.points]
        result = {"id": self.id, "type": self.kind, "closed": self.is_closed, "points": points}
        return result | {"cubic": True} if self.cubic else result

    @classmethod
    def from_dict(cls, data, id):
        raw, closed, cubic = data.get("points"), data.get("closed"), data.get("cubic", False)
        if not isinstance(raw, list) or not isinstance(closed, bool) or not isinstance(cubic, bool):
            raise ShapeError("curveのpoints、closed、cubicのどれかが正しくありません")
        return cls(tuple(_point(p, "curveの点") for p in raw), closed, cubic, id=id)


@dataclass(frozen=True)
class PresetShape(Shape):
    """枠の大きさと調整値で形が決まる図形。傾けても、幅と高さで変形できる。"""

    kind = "preset"

    name: str
    center: Point
    width: float
    height: float
    angle: float = 0.0
    flip: bool = False  # 傾ける前に左右を反転しているか
    adjust: tuple[float, ...] | None = None  # Noneなら初期値

    MIN_SIZE: ClassVar[float] = 0.01

    def __post_init__(self) -> None:
        if self.name not in PRESETS:
            raise ShapeError(f"未対応の図形です: {self.name!r}")
        values = self._preset.values
        if self.adjust is None:
            object.__setattr__(self, "adjust", tuple(v.default for v in values))
        if len(self.adjust) != len(values):
            raise ShapeError("図形の調整値の数が正しくありません")
        numbers = *self.center, self.width, self.height, self.angle, *self.adjust
        if not all(-LIMIT <= v <= LIMIT for v in numbers):
            raise ShapeError("座標または寸法が扱える範囲を超えています")
        if not min(self.width, self.height) >= self.MIN_SIZE:
            raise ShapeError("図形が小さすぎます")

    @property
    def pivot(self):
        return self.center

    @property
    def _preset(self):
        return PRESETS[self.name]

    @cached_property
    def _values(self) -> list[float]:
        return self._preset.clamp(self.adjust, self.width, self.height)

    @cached_property
    def _placing(self) -> Motion:
        """左下を原点とする枠の中の座標を、図面の座標に写す。"""
        spin = Motion.about((0.0, 0.0), self.angle, self.flip)
        x, y = spin((self.width / 2, self.height / 2))
        return replace(spin, shift=complex(self.center[0] - x, self.center[1] - y))

    @cached_property
    def chains(self):
        outline = self._preset.build(self.width, self.height, *self._values)
        m = self._placing
        return tuple(Chain(tuple(c.transformed(m) for c in o.curves), o.closed) for o in outline)

    @cached_property
    def curves(self) -> tuple[Curve, ...]:
        return tuple(c for chain in self.chains for c in chain.curves)

    @property
    def closed(self) -> bool:
        return self.chains[0].closed

    @cached_property
    def parts(self):
        if len(self.chains) == 1:
            return (self,)
        return tuple(shape_from_chain(c) for c in self.chains)

    @cached_property
    def _frame(self) -> tuple[Point, ...]:
        """枠の4つの角（左下から反時計回り）と、4辺の中点（下・右・上・左）。"""
        w, h = self.width, self.height
        points = (
            (0, 0), (w, 0), (w, h), (0, h),
            (w / 2, 0), (w, h / 2), (w / 2, h), (0, h / 2),
        )  # fmt: skip
        return tuple(self._placing(p) for p in points)

    @cached_property
    def snap_points(self):
        found = [item for chain in self.chains for item in _snap_points(chain)]
        ends = [p for p, _ in found]
        touching = (
            p
            for p in self._frame[4:]
            if self.distance(p) <= 2e-6 and all(dist(p, q) > 1e-3 for q in ends)
        )
        return *found, (self.center, "center"), *((p, "quad") for p in touching)

    @property
    def grips(self):
        size = self.width, self.height
        handles = (h.place(*size, *self._values) for h in self._preset.handles)
        return *self._frame, *(self._placing(p) for p in handles)

    def grip_kind(self, index):
        return "size" if index < 8 else "adjust"

    def with_grip(self, index, p):
        w, h = self.width, self.height
        x, y = self._placing.inverse(p)
        if index >= 8:
            values = self._preset.drag(index - 8, (x, y), w, h, self._values)
            return replace(self, adjust=tuple(values))
        x0, y0, x1, y1 = 0.0, 0.0, w, h
        if index in (0, 3, 7):
            x0 = x
        elif index in (1, 2, 5):
            x1 = x
        if index in (0, 1, 4):
            y0 = y
        elif index in (2, 3, 6):
            y1 = y
        # 反対側を越えて動かしたら、裏返す。上下の反転は、左右の反転と180°の回転に等しい
        over_x, over_y = x1 < x0, y1 < y0
        return replace(
            self,
            center=self._placing(((x0 + x1) / 2, (y0 + y1) / 2)),
            width=abs(x1 - x0),
            height=abs(y1 - y0),
            angle=_wrap(self.angle + math.pi) if over_y else self.angle,
            flip=self.flip ^ over_x ^ over_y,
        )

    def moved(self, dx, dy):
        return replace(self, center=_shift(self.center, dx, dy))

    def transformed(self, m):
        angle, flip = _spun(self.angle, self.flip, m)
        return replace(self, center=m(self.center), angle=angle, flip=flip).simplest()

    def simplest(self) -> Shape:
        """縦横にそろった四角形なら、矩形に直す。"""
        turn = self._placing.turn
        if self.name != "rect" or (turn.real and turn.imag):
            return self
        rect = RectShape.from_corners(self._frame[0], self._frame[2], self.id)
        return replace(rect, style=self.style)

    @property
    def measures(self):
        return (
            ("幅", "mm", self.width),
            ("高さ", "mm", self.height),
            ("角度", "°", math.degrees(self.angle)),
        )

    def with_measure(self, index, value):
        """幅と高さでは左下の角、角度では中心を動かさない。"""
        width, height, turn = _replaced(self.measures, index, value)
        if index == 2:
            return replace(self, angle=_wrap(math.radians(turn))).simplest()
        new = replace(self, width=width, height=height)
        (x0, y0), (x1, y1) = self._frame[0], new._frame[0]
        return new.moved(x0 - x1, y0 - y1)

    def describe(self):
        text = f"{self._preset.label}  幅 {self.width:.2f}  高さ {self.height:.2f}"
        degrees = math.degrees(self.angle)
        return f"{text}  角度 {degrees:.2f}°" if abs(degrees) > 0.005 else text

    def to_dict(self):
        return {
            "id": self.id, "type": self.kind, "name": self.name, "center": list(self.center),
            "width": self.width, "height": self.height, "angle": self.angle, "flip": self.flip,
            "adjust": list(self.adjust),
        }  # fmt: skip

    @classmethod
    def from_dict(cls, data, id):
        name, flip, adjust = (data.get(key) for key in ("name", "flip", "adjust"))
        if not isinstance(name, str) or not isinstance(flip, bool) or not isinstance(adjust, list):
            raise ShapeError("presetのname、flip、adjustのいずれかが正しくありません")
        width, height, angle = (
            _number(data.get(key), f"presetの{key}") for key in ("width", "height", "angle")
        )
        return cls(
            name, _point(data.get("center"), "presetのcenter"), width, height, angle, flip,
            tuple(_number(v, "presetのadjust") for v in adjust), id=id,
        )  # fmt: skip


def polar(origin: Point, length: float, degrees: float) -> Point:
    """originから、指定した向きと長さだけ離れた点。"""
    x, y = Motion.about((0.0, 0.0), math.radians(degrees))((length, 0.0))
    return origin[0] + x, origin[1] + y


def _replaced(measures: Sequence[tuple[str, str, float]], index: int, value: float) -> list[float]:
    name = measures[index][0]
    if not name.endswith("角度") and not value > 0:
        raise ShapeError(f"{name}は0より大きい値にしてください")
    return [value if i == index else old for i, (_, _, old) in enumerate(measures)]


def _spun(angle: float, flip: bool, m: Motion) -> tuple[float, bool]:
    """左右を反転してからangleだけ回した向きを、さらにmで動かした向き。"""
    turn = Motion.about((0.0, 0.0), angle, flip).turn
    turn = m.turn * (turn.conjugate() if m.flip else turn)
    flip ^= m.flip
    return _wrap(cmath.phase(-turn if flip else turn)), flip


def _wrap(angle: float) -> float:
    """-πより大きくπ以下にそろえた角度。"""
    angle = math.remainder(angle, math.tau)
    return math.pi if angle <= -math.pi else angle + 0.0


def _assembled(parts: Sequence[Shape]) -> list[Shape]:
    """外周・穴・線の順に並んだ図形を、穴あき図形と、残りの線にまとめる。"""
    faces = [replace(s, id=0, style=Style()) for s in parts if s.closed]
    lines = [s for s in parts if not s.closed]
    return [RegionShape(tuple(faces)), *lines] if len(faces) > 1 else [*faces, *lines]


def _vertices(chain: Chain, parts: Sequence[tuple[int, ...]]) -> tuple[Point, ...]:
    """partsにまとめた線の境目の点。"""
    starts = tuple(chain.curves[piece[0]].p0 for piece in parts)
    if not chain.closed:
        return *starts, chain.p1
    if len(parts) == 1 and not chain.curves[0].origin and not corners(chain):  # 楕円のように角のない曲線
        return ()
    return starts


def _snap_points(chain: Chain) -> tuple[tuple[Point, str], ...]:
    parts = pieces(chain)
    singles = [c for piece in parts if len(piece) == 1 and not (c := chain.curves[piece[0]]).origin]
    return (
        *((p, "end") for p in _vertices(chain, parts)),
        *((c.point(0.5), "mid") for c in singles),
        *((c.center, "center") for c in singles if isinstance(c, Arc)),
    )


def _stretched(curves: Sequence[Curve], p0: Point, p1: Point) -> list[Curve]:
    """両端が指定した点になるように、つながった線を変形する。"""
    if len(curves) == 1:
        return [_with_ends(curves[0], p0, p1)]
    a, b = complex(*curves[0].p0), complex(*curves[-1].p1)
    c, d = complex(*p0), complex(*p1)
    if abs(b - a) <= TOL or abs(d - c) <= TOL:
        raise ShapeError("曲線の両端を重ねることはできません")
    turn = (d - c) / (b - a)
    m = Motion(turn, c - turn * a)
    return [x.transformed(m) for x in curves]


def _bend(p0: Point, p1: Point, via: Point) -> Arc:
    arc = Arc.through(p0, p1, via)
    if arc is None:
        raise ShapeError("3点が一直線上にあるため円弧になりません")
    return arc


def _heading(c: Curve | Span, end: int) -> Point | None:
    """線の始点（0）または終点（1）での、進む向き。ハンドルのない曲線の端ではNone。"""
    if not isinstance(c, Span):
        return c.direction(end)
    b = c.cubic
    tip = b.handle(end)
    if tip is None:
        return None
    a, z = (tip, b.p1) if end else (b.p0, tip)
    reach = dist(a, z)
    return (z[0] - a[0]) / reach, (z[1] - a[1]) / reach


def _smooth(a: Curve | Span, b: Curve | Span) -> bool:
    """aからbへ、向きを変えずに続くか。"""
    u, v = _heading(a, 1), _heading(b, 0)
    if u is None or v is None:
        return False
    return u[0] * v[0] + u[1] * v[1] > 0 and abs(u[0] * v[1] - u[1] * v[0]) <= ALIGNED


def _segment_to_list(c: Curve | Span) -> list[Any]:
    if isinstance(c, Line):
        return ["L", *c.p0, *c.p1]
    if isinstance(c, Arc):
        return ["A", *c.center, c.radius, c.angle, c.sweep]
    points = [v for p in c.bezier.points for v in p]
    whole = c == Span.whole(c.bezier)
    return ["B", *points] if whole else ["B", *points, c.s0, c.s1]


def _segment_from_list(item: Any) -> Curve | Span:
    sizes = {"L": (5,), "A": (6,), "B": (9, 11)}
    kind = item[0] if isinstance(item, list) and item else None
    if not isinstance(kind, str) or len(item) not in sizes.get(kind, ()):
        raise ShapeError("pathの線の形式が正しくありません")
    v = [_number(x, "pathの線") for x in item[1:]]
    if kind == "L":
        return Line((v[0], v[1]), (v[2], v[3]))
    if kind == "A":
        return Arc((v[0], v[1]), v[2], v[3], v[4])
    if not all(-LIMIT <= x <= LIMIT for x in v):
        raise ShapeError("座標または寸法が扱える範囲を超えています")
    b = Bezier(*zip(v[:8:2], v[1:8:2]))
    length = b.chain.length
    span = Span(b, *v[8:]) if len(v) > 8 else Span(b, 0.0, length)
    if not (min(span.s0, span.s1) >= 0 and max(span.s0, span.s1) <= length + 1e-3 and span.curves):
        raise ShapeError("pathの曲線の範囲が正しくありません")
    return span


def _with_ends(c: Curve | Span, p0: Point, p1: Point) -> Curve | Span:
    """両端を動かした線。円弧は、元の中央の点を通るように作り直す。"""
    if isinstance(c, Span):
        return Span.whole(c.cubic.with_ends(p0, p1))
    return Line(p0, p1) if isinstance(c, Line) else _bend(p0, p1, c.point(0.5))


def shape_from_chain(chain: Chain) -> Shape:
    """線の並びを、表せる中で最も単純な図形にする。"""
    if any(c.origin for c in chain.curves):
        return PathShape(segments_of(chain), chain.closed)
    if len(chain.curves) == 1:
        c = chain.curves[0]
        if isinstance(c, Line):
            return LineShape(c.p0, c.p1)
        if c.full:
            return CircleShape(c.center, c.radius)
        return ArcShape(c.center, c.radius, c.angle, c.sweep)
    return PathShape(chain.curves, chain.closed)


def shapes_from_regions(regions: Sequence[Region], originals: Sequence[Shape]) -> list[Shape]:
    """合成した面を図形にする。変わらなかった輪郭には、元の図形をそのまま使う。"""
    result = []
    for region in regions:
        parts = []
        for loop in region:
            if loop.origin:
                k, n = loop.origin
                parts.append(replace(originals[k].parts[n], id=0, style=Style()))
            else:
                parts.append(as_rect(loop.chain) or shape_from_chain(loop.chain))
        result.append(RegionShape(tuple(parts)) if len(parts) > 1 else parts[0])
    return result


def as_rect(chain: Chain) -> RectShape | None:
    """縦横の辺だけでできた長方形なら、幅と高さで変形できる矩形にする。"""
    if len(chain.curves) != 4 or not all(isinstance(c, Line) for c in chain.curves):
        return None
    if any(min(abs(c.p1[0] - c.p0[0]), abs(c.p1[1] - c.p0[1])) > TOL for c in chain.curves):
        return None
    x0, y0, x1, y1 = (round(v, 9) for v in bbox_of([c.p0 for c in chain.curves]))
    return RectShape((x0, y0), round(x1 - x0, 9), round(y1 - y0, 9))


SHAPE_TYPES: dict[str, type[Shape]] = {
    cls.kind: cls
    for cls in (
        LineShape, RectShape, CircleShape, ArcShape, PathShape, RegionShape, CurveShape, PresetShape,
    )
}  # fmt: skip


def shape_from_dict(data: Any) -> Shape:
    """保存データから図形を作る。内容が正しくなければShapeError。"""
    shape_id = data.get("id") if isinstance(data, dict) else None
    if type(shape_id) is not int or shape_id < 1:
        raise ShapeError("図形のidが正しくありません")
    try:
        style = Style.from_dict(data.get("style", {}))
    except ValueError as e:
        raise ShapeError(str(e)) from None
    return _read_shape(data, shape_id).with_style(style)


def _read_shape(data: Any, shape_id: int) -> Shape:
    if not isinstance(data, dict):
        raise ShapeError("図形のデータ形式が正しくありません")
    kind = data.get("type")
    cls = SHAPE_TYPES.get(kind) if isinstance(kind, str) else None
    if cls is None:
        raise ShapeError(f"未対応の図形です: {kind!r}")
    return cls.from_dict(data, shape_id)


def _point(value: Any, name: str) -> Point:
    if not isinstance(value, list) or len(value) != 2:
        raise ShapeError(f"{name}が正しくありません")
    return _number(value[0], name), _number(value[1], name)


def _number(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ShapeError(f"{name}が数値ではありません")
    if not -LIMIT <= value <= LIMIT:
        raise ShapeError(f"{name}が扱える範囲を超えています")
    return float(value)
