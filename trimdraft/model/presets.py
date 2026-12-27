"""幅と高さを決めるだけで描ける図形の定義。

形は、左下を原点とする幅w・高さhの枠の中に、線分と円弧で描く。黄色いつまみで変えられる
部分は調整値で表す。長さの調整値は、短い方の辺を1とする比で持つ。
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from functools import partial

from ..geometry import (
    TOL,
    Arc,
    Chain,
    Curve,
    Line,
    Motion,
    Point,
    bbox_of,
    bezier,
    dist,
    ellipse_arc,
    sine_wave,
)

QUARTER = math.pi / 2

Limit = float | Callable[[float, float], float]  # 幅と高さによって変わる限度は関数で表す


@dataclass(frozen=True)
class Value:
    """調整値の初期値と範囲。"""

    default: float
    high: Limit
    low: Limit = 0.0

    def clamp(self, v: float, w: float, h: float) -> float:
        low, high = (x(w, h) if callable(x) else x for x in (self.low, self.high))
        return max(low, min(high, v))


@dataclass(frozen=True)
class Handle:
    """調整値を変えるつまみ。

    placeは(w, h, *調整値)からつまみの位置を求める。位置が調整値に比例して直線上を動く場合は
    readが不要で、そうでなければ、点から調整値を求める関数を渡す。
    """

    values: tuple[int, ...]
    place: Callable[..., Point]
    read: Callable[..., float] | None = None


@dataclass(frozen=True)
class Preset:
    label: str
    build: Callable[..., Sequence[Chain]]  # 閉じた輪郭を先に、飾りの線を後に並べる
    values: tuple[Value, ...] = ()
    handles: tuple[Handle, ...] = field(default=())

    def clamp(self, values: Sequence[float], w: float, h: float) -> list[float]:
        return [spec.clamp(v, w, h) for spec, v in zip(self.values, values)]

    def drag(self, index: int, p: Point, w: float, h: float, values: Sequence[float]) -> list[float]:
        """index番目のつまみを点pへ動かしたときの調整値。"""
        handle = self.handles[index]
        new = self.clamp(values, w, h)
        for i in handle.values:
            if handle.read:
                new[i] = handle.read(p, w, h)
                continue
            ends = []
            for v in (0.0, 1.0):
                trial = list(new)
                trial[i] = v
                ends.append(handle.place(w, h, *trial))
            (ax, ay), (bx, by) = ends
            dx, dy = bx - ax, by - ay
            new[i] = ((p[0] - ax) * dx + (p[1] - ay) * dy) / (dx * dx + dy * dy)
        return self.clamp(new, w, h)


# --- 作図の補助 -------------------------------------------------------------


def _polygon(*points: Point) -> Chain:
    """頂点を結んだ輪郭。重なる頂点は1つにまとめる。"""
    kept = [p for i, p in enumerate(points) if dist(p, points[i - 1]) > TOL]
    return Chain(tuple(Line(p, kept[(i + 1) % len(kept)]) for i, p in enumerate(kept)), True)


def _polyline(*points: Point) -> Chain:
    return Chain(tuple(Line(p, q) for p, q in zip(points, points[1:]) if dist(p, q) > TOL))


def _outline(*parts: Curve | Sequence[Curve], closed: bool = True) -> Chain:
    """線や曲線を順につなぐ。すき間は線分で埋める。"""
    curves: list[Curve] = []
    for part in parts:
        for c in [part] if isinstance(part, (Line, Arc)) else part:
            if c.length <= TOL:
                continue
            if curves and dist(curves[-1].p1, c.p0) > TOL:
                curves.append(Line(curves[-1].p1, c.p0))
            curves.append(c)
    if closed and dist(curves[-1].p1, curves[0].p0) > TOL:
        curves.append(Line(curves[-1].p1, curves[0].p0))
    return Chain(tuple(curves), closed)


def _corner(x: float, y: float, r: float, quarter: int) -> list[Curve]:
    """中心(x, y)・半径rの4分の1の円弧。quarterは始まりの向き（0=右、1=上…）。"""
    return [Arc((x, y), r, quarter * QUARTER, QUARTER)] if r > TOL else []


def _width(ratio: float) -> Limit:
    """幅のratio倍を、短い方の辺に対する比に直した上限。"""
    return lambda w, h: ratio * w / min(w, h)


def _height(ratio: float) -> Limit:
    return lambda w, h: ratio * h / min(w, h)


def _scaled(*points: Point) -> Callable[..., list[Chain]]:
    """枠いっぱいに伸ばす、決まった形の多角形。座標の範囲は自由でよい。"""
    x0, y0, x1, y1 = bbox_of(points)
    unit = [((x - x0) / (x1 - x0), (y - y0) / (y1 - y0)) for x, y in points]
    return lambda w, h: [_polygon(*((x * w, y * h) for x, y in unit))]


def _polar(n: int, start: float = QUARTER) -> list[Point]:
    return [(math.cos(start + math.tau * i / n), math.sin(start + math.tau * i / n)) for i in range(n)]


def _ellipse(w: float, h: float, inset: float = 0.0) -> list[Curve]:
    return ellipse_arc((w / 2, h / 2), w / 2 - inset, h / 2 - inset, 0.0, math.tau)


# --- 四角形と基本図形 --------------------------------------------------------


def _rect(w, h):
    return [_polygon((0, 0), (w, 0), (w, h), (0, h))]


def _round_rect(w, h, a):
    r = a * min(w, h)
    return [
        _outline(
            Line((r, 0), (w - r, 0)), _corner(w - r, r, r, 3),
            Line((w, r), (w, h - r)), _corner(w - r, h - r, r, 0),
            Line((w - r, h), (r, h)), _corner(r, h - r, r, 1),
            Line((0, h - r), (0, r)), _corner(r, r, r, 2),
        )
    ]  # fmt: skip


def _triangle(w, h, a):
    return [_polygon((0, 0), (w, 0), (a * w, h))]


def _parallelogram(w, h, a):
    d = a * min(w, h)
    return [_polygon((0, 0), (w - d, 0), (w, h), (d, h))]


def _trapezoid(w, h, a):
    d = a * min(w, h)
    return [_polygon((0, 0), (w, 0), (w - d, h), (d, h))]


def _hexagon(w, h, a):
    d = a * min(w, h)
    return [_polygon((d, 0), (w - d, 0), (w, h / 2), (w - d, h), (d, h), (0, h / 2))]


def _octagon(w, h, a):
    d = a * min(w, h)
    return [
        _polygon((d, 0), (w - d, 0), (w, d), (w, h - d), (w - d, h), (d, h), (0, h - d), (0, d))
    ]


def _cross(w, h, a):
    d = a * min(w, h)
    x, y = w - d, h - d
    return [
        _polygon(
            (d, 0), (x, 0), (x, d), (w, d), (w, y), (x, y),
            (x, h), (d, h), (d, y), (0, y), (0, d), (d, d),
        )
    ]  # fmt: skip


def _l_shape(w, h, a, b):
    s = min(w, h)
    return [_polygon((0, 0), (w, 0), (w, a * s), (b * s, a * s), (b * s, h), (0, h))]


def _donut(w, h, a):
    return [
        Chain(tuple(_ellipse(w, h)), True),
        Chain(tuple(_ellipse(w, h, a * min(w, h))), True),
    ]


def _pie_handle(w, h, angle):
    """縁より少し内側に置き、大きさを変えるつまみと重ならないようにする。"""
    return w / 2 * (1 + 0.75 * math.cos(angle)), h / 2 * (1 + 0.75 * math.sin(angle))


def _angle_on_ellipse(p, w, h):
    return math.atan2((p[1] - h / 2) / h, (p[0] - w / 2) / w) % math.tau


def _pie(w, h, start, end):
    sweep = (end - start) % math.tau
    center = w / 2, h / 2
    if not 1e-3 < sweep < math.tau - 1e-3:
        return [Chain(tuple(_ellipse(w, h)), True)]
    arc = ellipse_arc(center, w / 2, h / 2, start, start + sweep)
    return [_outline(arc, Line(arc[-1].p1, center), Line(center, arc[0].p0))]


def _arch(w, h, a):
    t = a * min(w, h)
    center = w / 2, 0.0
    outer = ellipse_arc(center, w / 2, h, 0.0, math.pi)
    inner = ellipse_arc(center, w / 2 - t, h - t, math.pi, 0.0)
    return [_outline(outer, inner)]


def _cylinder(w, h, a):
    r = a * min(w, h)
    bottom = ellipse_arc((w / 2, r), w / 2, r, math.pi, math.tau)
    top = ellipse_arc((w / 2, h - r), w / 2, r, 0.0, math.pi)
    front = ellipse_arc((w / 2, h - r), w / 2, r, math.pi, math.tau)
    return [_outline(bottom, top), Chain(tuple(front))]


def _cube(w, h, a):
    d = a * min(w, h)
    x, y = w - d, h - d
    return [
        _polygon((0, 0), (x, 0), (w, d), (w, h), (d, h), (0, y)),
        _polyline((0, y), (x, y), (x, 0)),
        _polyline((x, y), (w, h)),
    ]


def _note(w, h, a):
    d = a * min(w, h)
    x = w - d
    return [
        _polygon((0, 0), (x, 0), (w, d), (w, h), (0, h)),
        _polyline((x, 0), (x, d), (w, d)),
    ]


def _heart(w, h):
    m = w / 2

    # 数値は、ふくらみがちょうど枠の上端と左右の端に届くように決めてある
    def side(s: float) -> list[Curve]:
        controls = (m + s * 1.009 * w, 0.78 * h), (m + s * 0.21441 * w, 1.34948 * h)
        return bezier((m, 0), *controls, (m, 0.75 * h))

    return [_outline(side(1), [c.reversed() for c in reversed(side(-1))])]


def _cloud_arcs() -> tuple[list[Arc], float, float]:
    """雲のふくらみと、それらがちょうど収まる幅と高さ。"""
    points = [
        (0.10, 0.28), (0.34, 0.12), (0.62, 0.10), (0.86, 0.26), (0.92, 0.56),
        (0.70, 0.84), (0.38, 0.88), (0.12, 0.62),
    ]  # fmt: skip
    arcs = []
    for i, p in enumerate(points):
        q = points[(i + 1) % len(points)]
        bulge = 0.4 * dist(p, q)
        x, y = (p[0] + q[0]) / 2, (p[1] + q[1]) / 2
        dx, dy = (q[0] - p[0]) / dist(p, q), (q[1] - p[1]) / dist(p, q)
        arcs.append(Arc.through(p, q, (x + dy * bulge, y - dx * bulge)))
    x0, y0, x1, y1 = bbox_of([v for a in arcs for v in (a.bbox[:2], a.bbox[2:])])
    return [a.moved(-x0, -y0) for a in arcs], x1 - x0, y1 - y0


_CLOUD = _cloud_arcs()


def _cloud(w, h):
    arcs, width, height = _CLOUD
    sx, sy = w / width, h / height
    parts = []
    for a in arcs:
        center = a.center[0] * sx, a.center[1] * sy
        parts.append(ellipse_arc(center, a.radius * sx, a.radius * sy, a.angle, a.angle + a.sweep))
    return [_outline(*parts)]


def _moon(w, h, a):
    outer = ellipse_arc((w, h / 2), w, h / 2, QUARTER, 3 * QUARTER)
    inner = Arc.through((w, 0), (w, h), (a * w, h / 2))
    return [_outline(outer, inner or Line((w, 0), (w, h)))]


def _moon_limit(w, h):
    """内側の円弧が半円より浅く、外側の弧と交わらない下限。"""
    return max(0.1, 1 - 0.45 * h / w)


def _brace(w, h, a, b):
    x, r = w / 2, a * min(w, h)
    y = max(2 * r, min(h - 2 * r, b * h))
    return [
        _outline(
            ellipse_arc((w, h - r), x, r, QUARTER, 2 * QUARTER),
            Line((x, h - r), (x, y + r)),
            ellipse_arc((0, y + r), x, r, 0, -QUARTER),
            ellipse_arc((0, y - r), x, r, QUARTER, 0),
            Line((x, y - r), (x, r)),
            ellipse_arc((w, r), x, r, 2 * QUARTER, 3 * QUARTER),
            closed=False,
        )
    ]


def _quarter_ellipse(w, h):
    """左下を中心とする楕円の、右上の4分の1。左上から右下へ向かう。"""
    return [Chain(tuple(ellipse_arc((0.0, 0.0), w, h, QUARTER, 0.0)))]


def _sine(w, h):
    """上がってから下がる、1周期の正弦曲線。"""
    return [Chain(tuple(sine_wave(w, h)))]


def _bracket(w, h, a):
    r = a * min(w, h)
    return [
        _outline(
            ellipse_arc((w, h - r), w, r, QUARTER, 2 * QUARTER),
            Line((0, h - r), (0, r)),
            ellipse_arc((w, r), w, r, 2 * QUARTER, 3 * QUARTER),
            closed=False,
        )
        if r > TOL
        else _polyline((w, h), (0, h), (0, 0), (w, 0))
    ]


# --- 矢印 ------------------------------------------------------------------


def _arrow(w, h, a, b):
    y, d, x = h / 2, a * h / 2, w - b * min(w, h)
    return [
        _polygon((0, y - d), (x, y - d), (x, 0), (w, y), (x, h), (x, y + d), (0, y + d))
    ]


def _double_arrow(w, h, a, b):
    y, d, x = h / 2, a * h / 2, b * min(w, h)
    return [
        _polygon(
            (0, y), (x, 0), (x, y - d), (w - x, y - d), (w - x, 0),
            (w, y), (w - x, h), (w - x, y + d), (x, y + d), (x, h),
        )
    ]  # fmt: skip


def _bent_arrow(w, h, a, b):
    s = min(w, h)
    d, head = a * s, b * s  # 軸の太さと、矢じりの長さ（幅の半分）
    y, x = h - head, w - head
    low, high = y - d / 2, y + d / 2
    r = max(0.0, min(0.75 * d, x - d, low))  # 曲がり角の内側の半径
    return [
        _outline(
            Line((0, 0), (d, 0)),
            Line((d, 0), (d, low - r)),
            [c.reversed() for c in _corner(d + r, low - r, r, 1)],
            Line((d + r, low), (x, low)),
            Line((x, low), (x, h - 2 * head)),
            Line((x, h - 2 * head), (w, y)),
            Line((w, y), (x, h)),
            Line((x, h), (x, high)),
            Line((x, high), (d + r, high)),
            _corner(d + r, high - d - r, d + r, 1),
            Line((0, high - d - r), (0, 0)),
        )
    ]


def _home_plate(w, h, a):
    x = w - a * min(w, h)
    return [_polygon((0, 0), (x, 0), (w, h / 2), (x, h), (0, h))]


def _chevron(w, h, a):
    d = a * min(w, h)
    return [_polygon((0, 0), (w - d, 0), (w, h / 2), (w - d, h), (0, h), (d, h / 2))]


# --- フローチャート -----------------------------------------------------------


def _document(w, h):
    y = 0.2 * h
    wave = bezier((0, 0.066 * h), (w / 2, -0.1416 * h), (w / 2, y), (w, y))
    return [_outline(wave, Line((w, y), (w, h)), Line((w, h), (0, h)))]


def _subroutine(w, h):
    return [*_rect(w, h), _polyline((w / 8, 0), (w / 8, h)), _polyline((w * 7 / 8, 0), (w * 7 / 8, h))]


# --- 星と波 -----------------------------------------------------------------


def _star(n: int, w: float, h: float, a: float) -> list[Chain]:
    outer, inner = _polar(n), _polar(n, QUARTER + math.pi / n)
    x0, y0, x1, y1 = bbox_of(outer)

    def place(p: Point, r: float) -> Point:
        return (p[0] * r - x0) / (x1 - x0) * w, (p[1] * r - y0) / (y1 - y0) * h

    return [_polygon(*(q for p, d in zip(outer, inner) for q in (place(p, 1), place(d, a))))]


def _star_handle(n: int, w: float, h: float, a: float) -> Point:
    """頂点の右隣にある、くぼみの位置。"""
    return _star(n, w, h, a)[0].curves[-1].p0


def _wave(w, h, a):
    d = a * h

    def edge(y: float) -> list[Curve]:
        k = 0.3642124232  # 1周期の正弦波を、半周期ずつの3次曲線で表すときの制御点の位置
        top, m = y + d * 4 / 3, w / 2
        first = bezier((0, y), (m * k, top), (m * (1 - k), top), (m, y))
        half_turn = Motion.about((m, y), math.pi)
        return [*first, *(c.transformed(half_turn).reversed() for c in reversed(first))]

    return [_outline(edge(d), [c.reversed() for c in reversed(edge(h - d))])]


# --- 吹き出し ----------------------------------------------------------------


def _callout(w: float, h: float, tx: float, ty: float, radius: float = 0.0) -> list[Chain]:
    """四角形の1辺から、先端(tx, ty)へしっぽが伸びる。先端は枠の大きさに対する比で表す。"""
    r = radius * min(w, h)
    tip = tx * w, ty * h
    dx, dy = tx - 0.5, ty - 0.5
    # しっぽの付け根は、先端に近い側へ寄せる
    near, far = (7 / 12, 10 / 12), (2 / 12, 5 / 12)
    along_x = near if dx > 0 else far
    along_y = near if dy > 0 else far
    tail: dict[str, list[Point]] = {}
    if abs(dx) > abs(dy):
        if dx > 0:
            tail["right"] = [(w, along_y[0] * h), tip, (w, along_y[1] * h)]
        else:
            tail["left"] = [(0, along_y[1] * h), tip, (0, along_y[0] * h)]
    elif dy > 0:
        tail["top"] = [(along_x[1] * w, h), tip, (along_x[0] * w, h)]
    else:
        tail["bottom"] = [(along_x[0] * w, 0), tip, (along_x[1] * w, 0)]

    def side(name: str, start: Point, end: Point) -> tuple[Curve, ...]:
        return _polyline(start, *tail.get(name, ()), end).curves

    return [
        _outline(
            side("bottom", (r, 0), (w - r, 0)), _corner(w - r, r, r, 3),
            side("right", (w, r), (w, h - r)), _corner(w - r, h - r, r, 0),
            side("top", (w - r, h), (r, h)), _corner(r, h - r, r, 1),
            side("left", (0, h - r), (0, r)), _corner(r, r, r, 2),
        )
    ]  # fmt: skip


def _ellipse_callout(w, h, tx, ty):
    x, y = 2 * tx - 1, 2 * ty - 1  # 中心を原点、楕円の縁を半径1とみなした先端の位置
    if math.hypot(x, y) <= 1.01:
        return [Chain(tuple(_ellipse(w, h)), True)]
    angle, spread = math.atan2(y, x), math.pi / 16
    body = ellipse_arc(
        (w / 2, h / 2), w / 2, h / 2, angle + spread, angle + math.tau - spread
    )
    tip = tx * w, ty * h
    return [_outline(body, Line(body[-1].p1, tip), Line(tip, body[0].p0))]


# --- 一覧 -------------------------------------------------------------------

_TAIL = Value(0.29, 50.0, -50.0), Value(-0.3, 50.0, -50.0)
_TAIL_HANDLE = (Handle((0, 1), lambda w, h, x, y: (x * w, y * h)),)


def _edge_handle(at: Callable[[float, float, float], Point], index: int = 0) -> Handle:
    """短い方の辺に対する比で持つ長さを、枠の辺に沿って動かすつまみ。"""

    def place(w, h, *values):
        return at(w, h, values[index] * min(w, h))

    return Handle((index,), place)


_FROM_LEFT_TOP = _edge_handle(lambda w, h, d: (d, h))
_FROM_RIGHT_TOP = _edge_handle(lambda w, h, d: (w - d, h))
_ARROW_HANDLES = (
    Handle((0,), lambda w, h, a, b: (0, h / 2 + a * h / 2)),
    _edge_handle(lambda w, h, d: (w - d, h), 1),
)


def _star_preset(n: int, inner: float) -> Preset:
    return Preset(
        f"星 {n}",
        partial(_star, n),
        (Value(inner, math.cos(math.pi / n), 0.05),),  # 上限では正n角形になる
        (Handle((0,), partial(_star_handle, n)),),
    )


PRESETS: dict[str, Preset] = {
    "rect": Preset("四角形", _rect),
    "round_rect": Preset("角丸四角形", _round_rect, (Value(1 / 6, 0.5),), (_FROM_LEFT_TOP,)),
    "ellipse": Preset("楕円", lambda w, h: [Chain(tuple(_ellipse(w, h)), True)]),
    "triangle": Preset(
        "三角形", _triangle, (Value(0.5, 1.0),), (Handle((0,), lambda w, h, a: (a * w, 0.8 * h)),)
    ),
    "right_triangle": Preset("直角三角形", _scaled((0, 0), (1, 0), (0, 1))),
    "diamond": Preset("ひし形", _scaled((1, 0), (2, 1), (1, 2), (0, 1))),
    "parallelogram": Preset(
        "平行四辺形", _parallelogram, (Value(0.25, _width(0.98)),), (_FROM_LEFT_TOP,)
    ),
    "trapezoid": Preset("台形", _trapezoid, (Value(0.25, _width(0.5)),), (_FROM_LEFT_TOP,)),
    "pentagon": Preset("五角形", _scaled(*_polar(5))),
    "hexagon": Preset("六角形", _hexagon, (Value(0.25, _width(0.5)),), (_FROM_LEFT_TOP,)),
    "octagon": Preset(
        "八角形", _octagon, (Value(1 - math.sqrt(0.5), 0.5),), (_FROM_LEFT_TOP,)
    ),
    "cross": Preset("十字形", _cross, (Value(0.25, 0.49),), (_FROM_LEFT_TOP,)),
    "l_shape": Preset(
        "L字形",
        _l_shape,
        (Value(0.4, _height(1), 0.01), Value(0.4, _width(1), 0.01)),
        (_edge_handle(lambda w, h, d: (w, d)), _edge_handle(lambda w, h, d: (d, h), 1)),
    ),
    "donut": Preset(
        "ドーナツ", _donut, (Value(0.25, 0.49, 0.01),), (_edge_handle(lambda w, h, d: (d, h / 2)),)
    ),
    "pie": Preset(
        "扇形",
        _pie,
        (Value(0.0, math.tau), Value(1.5 * math.pi, math.tau)),
        (
            Handle((0,), lambda w, h, a, b: _pie_handle(w, h, a), _angle_on_ellipse),
            Handle((1,), lambda w, h, a, b: _pie_handle(w, h, b), _angle_on_ellipse),
        ),
    ),
    "arch": Preset(
        "アーチ",
        _arch,
        (Value(0.25, lambda w, h: min(w / 2, h) / min(w, h) - 0.01, 0.01),),
        (_edge_handle(lambda w, h, d: (d, 0)),),
    ),
    "cylinder": Preset(
        "円柱",
        _cylinder,
        (Value(0.125, _height(0.25), 0.01),),
        (_edge_handle(lambda w, h, d: (w / 2, h - 2 * d)),),
    ),
    "cube": Preset(
        "直方体", _cube, (Value(0.25, 0.95, 0.01),), (_edge_handle(lambda w, h, d: (0, h - d)),)
    ),
    "note": Preset(
        "メモ", _note, (Value(0.2, 0.5, 0.01),), (_edge_handle(lambda w, h, d: (w - d, 0)),)
    ),
    "heart": Preset("ハート", _heart),
    "cloud": Preset("雲", _cloud),
    "moon": Preset(
        "月", _moon, (Value(0.5, 0.95, _moon_limit),), (Handle((0,), lambda w, h, a: (a * w, h / 2)),)
    ),
    "lightning": Preset(
        "稲妻",
        _scaled(
            (8.5, 21.6), (0, 17.7), (7.6, 13.2), (5, 11.9), (12.2, 7.6), (10, 6.7),
            (21.6, 0), (14.8, 8.7), (16.6, 9.6), (11, 14.8), (12.9, 15.5),
        ),
    ),
    "brace": Preset(
        "中かっこ",
        _brace,
        (Value(0.2, _height(0.25), 0.01), Value(0.5, 0.9, 0.1)),
        (
            _edge_handle(lambda w, h, d: (w / 2, h - d)),
            Handle((1,), lambda w, h, a, b: (w / 2, b * h)),
        ),
    ),
    "quarter_ellipse": Preset("1/4楕円", _quarter_ellipse),
    "sine": Preset("サインカーブ", _sine),
    "bracket": Preset(
        "大かっこ", _bracket, (Value(1 / 12, _height(0.5)),), (_edge_handle(lambda w, h, d: (0, h - d)),)
    ),
    "arrow": Preset("矢印", _arrow, (Value(0.5, 1.0, 0.01), Value(0.5, _width(1), 0.01)), _ARROW_HANDLES),
    "double_arrow": Preset(
        "両方向矢印",
        _double_arrow,
        (Value(0.5, 1.0, 0.01), Value(0.5, _width(0.48), 0.01)),
        (
            Handle((0,), lambda w, h, a, b: (w / 2, h / 2 + a * h / 2)),
            _edge_handle(lambda w, h, d: (w - d, h), 1),
        ),
    ),
    "bent_arrow": Preset(
        "曲がる矢印",
        _bent_arrow,
        (Value(0.25, 0.3, 0.02), Value(0.3, 0.45, 0.15)),
        (_edge_handle(lambda w, h, d: (d, 0)), _edge_handle(lambda w, h, d: (w - d, h), 1)),
    ),
    "home_plate": Preset("ホームベース", _home_plate, (Value(0.5, _width(1)),), (_FROM_RIGHT_TOP,)),
    "chevron": Preset(
        "山形", _chevron, (Value(0.5, _width(0.98)),), (_FROM_RIGHT_TOP,)
    ),
    "document": Preset("書類", _document),
    "subroutine": Preset("定義済み処理", _subroutine),
    "manual_input": Preset("手操作入力", _scaled((0, 0), (5, 0), (5, 5), (0, 4))),
    "star4": _star_preset(4, 0.35),
    "star5": _star_preset(5, 0.381966),
    "star6": _star_preset(6, 0.57735),
    "star8": _star_preset(8, 0.75),
    "star12": _star_preset(12, 0.75),
    "burst": Preset(
        "爆発",
        _scaled(
            (10.8, 15.8), (8.4, 19.3), (7.3, 15.3), (0.4, 19.3), (4.6, 14), (0, 13), (3.7, 9.8),
            (0.1, 7), (5.7, 7.7), (4.8, 4), (7.7, 6), (8.5, 0), (10.5, 6.7), (13.2, 1.9),
            (14, 7.1), (18.1, 3.5), (16.8, 8.7), (21.6, 8.3), (17.6, 11.1), (21.1, 13.5),
            (16.7, 14.3), (18.4, 17.1), (14.2, 16.3), (14.5, 21.6),
        ),
    ),
    "wave": Preset("波", _wave, (Value(0.125, 0.2),), (Handle((0,), lambda w, h, a: (0, h - a * h)),)),
    "callout": Preset("吹き出し", _callout, _TAIL, _TAIL_HANDLE),
    "round_callout": Preset("角丸吹き出し", partial(_callout, radius=1 / 6), _TAIL, _TAIL_HANDLE),
    "ellipse_callout": Preset("円形吹き出し", _ellipse_callout, _TAIL, _TAIL_HANDLE),
}
