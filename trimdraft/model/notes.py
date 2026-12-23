"""注記: 寸法と中心線。

文字・矢印・すき間の大きさは、用紙の上での長さで決める。尺度を変えても読めるように、
用紙の1mmが図面のどれだけに当たるか（unit）を、図形ごとに持つ。
トリムや合成などの対象にはならず、付けた図形の点（anchors）が動くと一緒に動く。
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from functools import cached_property
from typing import Any, ClassVar
from unicodedata import category, east_asian_width

from ..geometry import TOL, Arc, Chain, Curve, Line, Motion, Point, bbox_of, dist
from .shapes import LIMIT, SHAPE_TYPES, Shape, ShapeError, _geometry_fields, _number, _point, _shift
from .style import Arrowhead, Style

# 用紙の上での大きさ [mm]
THIN = 0.18  # 寸法線と中心線の太さ
TEXT = 3.5  # 数字の高さ
ARROW = 3.0  # 矢印の長さ
GAP = 1.0  # 図形と寸法補助線のすき間
OVER = 2.0  # 寸法補助線が、寸法線を越えて出る長さ
LIFT = 1.0  # 線と文字のすき間
CROSS = 3.0  # 中心線が、図形からはみ出す長さ


# --- 文字と、注記を表す線 -----------------------------------------------------


def is_plain(text: str) -> bool:
    """1行に書ける文字だけか。全角の空白も使える。"""
    return all(c.isprintable() or category(c) == "Zs" for c in text)


@dataclass(frozen=True)
class Text:
    content: str
    at: Point  # 文字の下端の、alignで示した位置
    height: float  # 数字の高さ
    angle: float = 0.0
    align: str = "center"  # left / center / right

    @cached_property
    def width(self) -> float:
        """おおよその幅。画面では、この幅に収まるように描く。"""
        return self.height * sum(1.45 if east_asian_width(c) in "WF" else 0.8 for c in self.content)

    def _local(self, p: Point) -> Point:
        c, s = math.cos(self.angle), math.sin(self.angle)
        dx, dy = p[0] - self.at[0], p[1] - self.at[1]
        return dx * c + dy * s - self._left, dy * c - dx * s

    @property
    def _left(self) -> float:
        """atから見た、左端の位置。"""
        return -self.width * {"left": 0.0, "center": 0.5, "right": 1.0}[self.align]

    def distance(self, p: Point) -> float:
        """文字を囲む四角までの距離。中なら0。"""
        x, y = self._local(p)
        return math.hypot(max(-x, 0, x - self.width), max(-y, 0, y - self.height))

    @property
    def corners(self) -> tuple[Point, ...]:
        c, s = math.cos(self.angle), math.sin(self.angle)
        x0 = self._left
        return tuple(
            (self.at[0] + x * c - y * s, self.at[1] + x * s + y * c)
            for x in (x0, x0 + self.width)
            for y in (0.0, self.height)
        )


@dataclass(frozen=True)
class Marks:
    lines: tuple[Chain, ...]
    heads: tuple[Arrowhead, ...] = ()
    texts: tuple[Text, ...] = ()


def _line(p: Point, q: Point) -> Chain:
    return Chain((Line(p, q),))


def _along(p: Point, u: Point, t: float) -> Point:
    return p[0] + u[0] * t, p[1] + u[1] * t


def _arrow(tip: Point, u: Point, size: float) -> Arrowhead:
    """uの向きを指す、塗った矢印。"""
    x, y = _along(tip, u, -size)
    side = 0.18 * size
    a, b = (x - u[1] * side, y + u[0] * side), (x + u[1] * side, y - u[0] * side)
    return Arrowhead(Chain((Line(a, tip), Line(tip, b), Line(b, a)), True), True)


def _readable(angle: float) -> float:
    """図面の下または右から読める、文字の向き。"""
    a = math.remainder(angle, math.pi)
    return a + math.pi if a <= -math.pi / 2 + 1e-6 else a


def _written(content: str, at: Point, height: float, angle: float, lift: float) -> Text:
    """線の上側に、liftだけ離して添える文字。"""
    a = _readable(angle)
    return Text(content, (at[0] - math.sin(a) * lift, at[1] + math.cos(a) * lift), height, a)


def _tidy(value: float) -> str:
    """小数2桁までの数値。末尾の0は付けない。"""
    return f"{value:.2f}".rstrip("0").rstrip(".")


# --- 注記の共通部分 ----------------------------------------------------------


@dataclass(frozen=True)
class Note(Shape):
    is_note = True
    is_outline = False
    turnable = False
    # 付ける相手の図形の点を表す項目
    ANCHORS: ClassVar[tuple[str, ...]]

    unit: float = field(default=1.0, kw_only=True)

    def __post_init__(self) -> None:
        values = [v for name in self._point_names() for v in getattr(self, name)]
        if not all(-LIMIT <= v <= LIMIT for v in values):
            raise ShapeError("座標または寸法が扱える範囲を超えています")
        self._check()

    def _check(self) -> None:
        """成り立たない値ならShapeError。"""
        raise NotImplementedError

    @cached_property
    def marks(self) -> Marks:
        raise NotImplementedError

    @classmethod
    def _point_names(cls) -> list[str]:
        return [f.name for f in _geometry_fields(cls) if f.type == "Point"]

    @property
    def anchors(self) -> tuple[Point, ...]:
        return tuple(getattr(self, name) for name in self.ANCHORS)

    def reanchored(self, points: Sequence[Point]) -> Note:
        """付けた点が動いた後の注記。"""
        return replace(self, **dict(zip(self.ANCHORS, points)))

    def with_style(self, style: Style) -> Note:
        return replace(self, style=replace(style.fit(False), start="none", end="none"))

    @cached_property
    def curves(self) -> tuple[Curve, ...]:
        return tuple(c for chain in self.marks.lines for c in chain.curves)

    @cached_property
    def bbox(self):
        boxes = [c.bbox for c in self.curves]
        texts = [p for t in self.marks.texts for p in t.corners]
        return bbox_of([b[:2] for b in boxes] + [b[2:] for b in boxes] + texts)

    def distance(self, p):
        return min(x.distance(p) for x in (*self.curves, *self.marks.texts))

    snap_points = ()
    grips = ()

    def _mapped(self, move: Callable[[Point], Point]) -> Note:
        return replace(self, **{name: move(getattr(self, name)) for name in self._point_names()})

    def moved(self, dx, dy):
        return self._mapped(lambda p: _shift(p, dx, dy))

    def transformed(self, m):
        return self._mapped(m)

    @classmethod
    def from_dict(cls, data, id):
        values: dict[str, Any] = {}
        for f in _geometry_fields(cls):
            value, name = data.get(f.name), f"{cls.kind}の{f.name}"
            if f.type == "Point":
                value = _point(value, name)
            elif f.type == "float" or f.type == "float | None" and value is not None:
                value = _number(value, name)
            elif f.type != "float | None" and type(value).__name__ != f.type:  # bool と str
                raise ShapeError(f"{name}が正しくありません")
            values[f.name] = value
        return cls(**values, id=id)


@dataclass(frozen=True)
class CenterMark(Note):
    """円の中心を示す十字の中心線。"""

    kind = "center_mark"
    ANCHORS = ("center", "edge")

    center: Point
    edge: Point  # 円周上の点

    def _check(self):
        if dist(self.center, self.edge) <= TOL:
            raise ShapeError("円の大きさが0です")

    @cached_property
    def marks(self):
        # 線どうしが、一点鎖線の空白ではなく線の部分で交わるように、中心から外へ描く
        reach = dist(self.center, self.edge) + CROSS * self.unit
        ends = (_along(self.center, u, reach) for u in ((1, 0), (0, 1), (-1, 0), (0, -1)))
        return Marks(tuple(_line(self.center, p) for p in ends))

    def describe(self):
        return "中心線"


@dataclass(frozen=True)
class CenterLine(Note):
    """向かい合う2本の線の、真ん中を通る中心線。"""

    kind = "center_line"
    ANCHORS = ("a0", "a1", "b0", "b1")

    a0: Point  # 1本目の線の両端
    a1: Point
    b0: Point  # 2本目の線の、a0とa1に向かい合う端
    b1: Point

    def _check(self):
        if dist(*self._middle) <= TOL:
            raise ShapeError("向かい合う線ではないため、中心線を引けません")

    @cached_property
    def _middle(self) -> tuple[Point, Point]:
        pairs = (self.a0, self.b0), (self.a1, self.b1)
        p, q = (((a[0] + b[0]) / 2, (a[1] + b[1]) / 2) for a, b in pairs)
        return p, q

    @cached_property
    def marks(self):
        p, q = self._middle
        length = dist(p, q)
        u = (q[0] - p[0]) / length, (q[1] - p[1]) / length
        spots = [(x - p[0]) * u[0] + (y - p[1]) * u[1] for x, y in self.anchors]
        over = CROSS * self.unit
        return Marks((_line(_along(p, u, min(spots) - over), _along(p, u, max(spots) + over)),))

    def describe(self):
        return "中心線"


# --- 寸法 ---------------------------------------------------------------


@dataclass(frozen=True)
class Dimension(Note):
    """寸法。値は、付けた点から測る。"""

    MAX_TEXT: ClassVar[int] = 100

    text: str = field(default="", kw_only=True)  # 表示する文字。<> は測った値に置き換わる

    def __post_init__(self) -> None:
        super().__post_init__()
        if len(self.text) > self.MAX_TEXT or not is_plain(self.text):
            raise ShapeError(f"寸法の文字は、改行のない{self.MAX_TEXT}字以内にしてください")

    @property
    def measured(self) -> str:
        """測った値。"""
        raise NotImplementedError

    @property
    def label(self) -> str:
        return (self.text or "<>").replace("<>", self.measured)

    @property
    def measures(self):
        return (("文字", "", self.text or "<>"),)

    def with_measure(self, index, value):
        text = str(value).strip()
        return replace(self, text="" if text == "<>" else text)

    def slid(self, dx: float, dy: float) -> Dimension:
        """付けた点はそのままで、寸法線だけを動かす。"""
        return replace(self, at=_shift(self.at, dx, dy))

    def describe(self):
        return f"寸法 {self.label}"

    def _text(self, at: Point, angle: float, lift: float = LIFT) -> Text:
        return _written(self.label, at, TEXT * self.unit, angle, lift * self.unit)

    @cached_property
    def _text_width(self) -> float:
        return Text(self.label, (0.0, 0.0), TEXT * self.unit).width


@dataclass(frozen=True)
class LinearDim(Dimension):
    """2点の間の長さ。"""

    kind = "dim_linear"
    ANCHORS = ("p0", "p1")

    p0: Point
    p1: Point
    at: Point  # 寸法線が通る点
    axis: float | None = None  # 測る向きの角度。Noneなら2点を結ぶ向き

    @cached_property
    def _axis(self) -> Point:
        angle = self.axis
        if angle is None:
            angle = math.atan2(self.p1[1] - self.p0[1], self.p1[0] - self.p0[0])
        return Motion.about((0.0, 0.0), angle)((1.0, 0.0))

    def _spots(self) -> list[float]:
        """寸法線の上での、2点の位置（atを0とする）。"""
        (ux, uy), (x, y) = self._axis, self.at
        return [(p[0] - x) * ux + (p[1] - y) * uy for p in (self.p0, self.p1)]

    @property
    def value(self) -> float:
        a, b = self._spots()
        return abs(b - a)

    def _check(self):
        if self.axis is not None and not math.isfinite(self.axis):
            raise ShapeError("寸法の向きが正しくありません")
        if not self.value > TOL:
            raise ShapeError("この向きでは、寸法が0になります")

    @property
    def measured(self):
        return _tidy(self.value)

    @cached_property
    def marks(self):
        k, u, spots = self.unit, self._axis, self._spots()
        size, pad, width = ARROW * k, LIFT * k, self._text_width
        lo, hi = sorted(spots)
        lines = []
        for p, t in zip((self.p0, self.p1), spots):
            foot = _along(self.at, u, t)
            away = dist(p, foot)
            if away > GAP * k:
                n = (foot[0] - p[0]) / away, (foot[1] - p[1]) / away
                lines.append(_line(_along(p, n, GAP * k), _along(foot, n, OVER * k)))
        start, end = lo, hi
        # 狭くて矢印が入らなければ、外側から向かい合わせに付ける
        outward = hi - lo >= 2.5 * size
        if not outward:
            start, end = lo - 2 * size, hi + 2 * size
        # 文字は中央に置く。寸法線を外へ引き出したときと、入らないときは外側に置く
        if lo <= 0 <= hi and hi - lo >= width + 2 * (size + pad):
            middle = (lo + hi) / 2
        elif lo > 0:
            middle = min(0.0, lo - size - pad - width / 2)
        else:
            middle = max(0.0, hi + size + pad + width / 2)
        start, end = min(start, middle - width / 2), max(end, middle + width / 2)
        lines.append(_line(_along(self.at, u, start), _along(self.at, u, end)))
        back = -u[0], -u[1]
        heads = (
            _arrow(_along(self.at, u, lo), back if outward else u, size),
            _arrow(_along(self.at, u, hi), u if outward else back, size),
        )
        text = self._text(_along(self.at, u, middle), math.atan2(u[1], u[0]))
        return Marks(tuple(lines), heads, (text,))

    @property
    def grips(self):
        return self.p0, self.p1

    def with_grip(self, index, p):
        return replace(self, **{self.ANCHORS[index]: p})

    def transformed(self, m):
        new = self._mapped(m)
        if self.axis is None:
            return new
        o, x = m((0.0, 0.0)), m(self._axis)
        return replace(new, axis=math.atan2(x[1] - o[1], x[0] - o[0]))

    def reanchored(self, points):
        # 寸法線を、2点の動きの平均だけ動かして、図形からの距離を保つ
        dx, dy = (
            sum(q[i] - p[i] for p, q in zip(self.anchors, points)) / 2 for i in (0, 1)
        )
        return replace(self, p0=points[0], p1=points[1], at=_shift(self.at, dx, dy))


@dataclass(frozen=True)
class RadialDim(Dimension):
    """円の直径、または円弧の半径。"""

    kind = "dim_radial"
    ANCHORS = ("center", "edge")

    center: Point
    edge: Point  # 円周上の点
    at: Point  # 文字のおおよその位置
    diameter: bool = True

    @property
    def radius(self) -> float:
        return dist(self.center, self.edge)

    def _check(self):
        if not self.radius > TOL:
            raise ShapeError("円の大きさが0です")

    @property
    def measured(self):
        return f"φ{_tidy(self.radius * 2)}" if self.diameter else f"R{_tidy(self.radius)}"

    @cached_property
    def marks(self):
        k, r, c = self.unit, self.radius, self.center
        size, pad, half = ARROW * k, LIFT * k, self._text_width / 2
        d = dist(c, self.at)
        u = ((self.at[0] - c[0]) / d, (self.at[1] - c[1]) / d) if d > TOL else (1.0, 0.0)
        back = -u[0], -u[1]
        room = r - size - pad - half  # 円の中で、文字の中央を置ける最も外の位置
        low = 0.0 if self.diameter else half + pad
        tip, far = _along(c, u, r), _along(c, u, -r)
        if d <= r and room >= low:
            middle = min(max(d, low), room)
            line = _line(far if self.diameter else c, tip)
            heads = [_arrow(tip, u, size)]
            if self.diameter:
                heads.append(_arrow(far, back, size))
        else:
            middle = max(d, r + size + pad + half)
            if self.diameter and 2 * r >= 2.5 * size:
                start, heads = far, [_arrow(tip, u, size), _arrow(far, back, size)]
            else:  # 円の外から指す
                start, heads = tip, [_arrow(tip, back, size)]
            line = _line(start, _along(c, u, middle + half))
        text = self._text(_along(c, u, middle), math.atan2(u[1], u[0]))
        return Marks((line,), tuple(heads), (text,))

    def reanchored(self, points):
        new = replace(self, center=points[0], edge=points[1])
        d, r = dist(self.center, self.at), self.radius
        # 文字が円の中なら中に、外なら円周からの距離を保つ
        k = new.radius / r if d <= r else (d + new.radius - r) / d
        dx, dy = self.at[0] - self.center[0], self.at[1] - self.center[1]
        return replace(new, at=(new.center[0] + dx * k, new.center[1] + dy * k))


@dataclass(frozen=True)
class AngularDim(Dimension):
    """2本の線がつくる角度。atのある側の角を測る。"""

    kind = "dim_angular"
    ANCHORS = ("a0", "a1", "b0", "b1")

    a0: Point  # 1本目の線の両端
    a1: Point
    b0: Point  # 2本目の線の両端
    b1: Point
    at: Point  # 寸法線の円弧が通る点

    def _directions(self) -> list[float]:
        pairs = (self.a0, self.a1), (self.b0, self.b1)
        return [math.atan2(q[1] - p[1], q[0] - p[0]) for p, q in pairs]

    @cached_property
    def center(self) -> Point:
        """2本の線を延ばして交わる点。"""
        a, b = self._directions()
        cross = math.sin(b - a)
        if min(dist(self.a0, self.a1), dist(self.b0, self.b1)) <= TOL or abs(cross) < 1e-6:
            raise ShapeError("平行な線の角度は測れません")
        dx, dy = self.b0[0] - self.a0[0], self.b0[1] - self.a0[1]
        t = (dx * math.sin(b) - dy * math.cos(b)) / cross
        return self.a0[0] + math.cos(a) * t, self.a0[1] + math.sin(a) * t

    def _check(self):
        if dist(self.center, self.at) <= TOL:
            raise ShapeError("角度を示す円弧の大きさが0です")

    @cached_property
    def _sector(self) -> tuple[float, float]:
        """atを含む角の、始まりの角度と中心角。"""
        a, b = self._directions()
        spot = math.atan2(self.at[1] - self.center[1], self.at[0] - self.center[0])
        rays = (a, b, a + math.pi, b + math.pi)
        start = max(rays, key=lambda r: -((spot - r) % math.tau))
        sweep = min((r - start) % math.tau for r in rays if (r - start) % math.tau > 1e-7)
        return start, sweep

    @property
    def measured(self):
        return f"{_tidy(math.degrees(self._sector[1]))}°"

    @cached_property
    def marks(self):
        k, c, r = self.unit, self.center, dist(self.center, self.at)
        size, pad, width = ARROW * k, LIFT * k, self._text_width
        start, sweep = self._sector
        lines = []
        for angle in (start, start + sweep):
            u = math.cos(angle), math.sin(angle)
            # この向きに線が届いているところから先に、寸法補助線を引く
            first = abs(math.sin(self._directions()[0] - angle)) < 1e-7
            ends = (self.a0, self.a1) if first else (self.b0, self.b1)
            reach = max((p[0] - c[0]) * u[0] + (p[1] - c[1]) * u[1] for p in ends)
            reach = max(reach, 0.0) + GAP * k
            if r > reach:
                lines.append(_line(_along(c, u, reach), _along(c, u, r + OVER * k)))
        turn = min(size / r, math.pi / 2)  # 矢印の長さに当たる角度
        outward = r * sweep >= 2.5 * size
        extra = 0.0 if outward else 2 * turn
        lines.append(Chain((Arc(c, r, start - extra, sweep + 2 * extra),)))
        heads = []
        for tip, side in ((start, 1), (start + sweep, -1)):
            root = tip + (side if outward else -side) * turn
            p, q = (
                (c[0] + r * math.cos(a), c[1] + r * math.sin(a)) for a in (root, tip)
            )
            n = dist(p, q)
            heads.append(_arrow(q, ((q[0] - p[0]) / n, (q[1] - p[1]) / n), size))
        middle = start + sweep / 2
        u = math.cos(middle), math.sin(middle)
        if r * sweep >= width + 2 * (size + pad) and r > width:
            along = _readable(middle - math.pi / 2)
            # 文字が円弧の内側に来るときは、円弧の両側がせり上がる分も離す
            inner = -math.sin(along) * u[0] + math.cos(along) * u[1] < 0
            rise = r - math.sqrt(r * r - width * width / 4) if inner else 0.0
            text = self._text(_along(c, u, r), along, LIFT + rise / k)
        else:  # 入らなければ、円弧の外側に横書きで置く
            height = TEXT * k
            away = r + pad + width / 2 * abs(u[0]) + height / 2
            x, y = _along(c, u, away)
            text = self._text((x, y - height / 2), 0.0, 0.0)
        return Marks(tuple(lines), tuple(heads), (text,))

    def reanchored(self, points):
        # 交点の動きに合わせて、円弧の大きさを保つ
        new = super().reanchored(points)
        dx, dy = new.center[0] - self.center[0], new.center[1] - self.center[1]
        return new.slid(dx, dy)


# 保存データから読み込めるように登録する
NOTES = (CenterMark, CenterLine, LinearDim, RadialDim, AngularDim)
SHAPE_TYPES.update({cls.kind: cls for cls in NOTES})
