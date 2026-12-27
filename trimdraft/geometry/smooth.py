"""なめらかな曲線を、接線でつながる円弧の列で表す。

図面の線は線分と円弧だけなので、楕円や自由曲線もここで円弧に直しておけば、
トリムや合成などの操作をそのまま使える。
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence

from .curves import TOL, Arc, Curve, Line, Point, dist

# 弓形の高さがこれ以下の円弧は、線分にする [mm]
FLAT = 1e-7

# 半径がこれを超える円弧も、図面で扱える範囲を超えないように、線分にする [mm]
MAX_RADIUS = 5e6


def tolerance(size: float) -> float:
    """大きさsizeの曲線を円弧で表すときに許す、元の曲線からのずれ [mm]。"""
    return min(max(2e-3, size * 2e-5), size * 1e-3)


def tangent_arc(p0: Point, direction: Point, p1: Point) -> Curve:
    """p0からdirection（単位ベクトル）の向きに出て、p1に至る円弧。まっすぐなら線分。"""
    ux, uy = direction
    dx, dy = p1[0] - p0[0], p1[1] - p0[1]
    chord = math.hypot(dx, dy)
    half = math.atan2(ux * dy - uy * dx, ux * dx + uy * dy)  # 中心角の半分
    if chord * abs(half) <= 2 * FLAT or math.pi - abs(half) < 1e-6:
        return Line(p0, p1)
    r = chord / (2 * math.sin(half))  # 左に曲がるとき正
    if abs(r) > MAX_RADIUS:
        return Line(p0, p1)
    cx, cy = p0[0] - uy * r, p0[1] + ux * r
    return Arc((cx, cy), abs(r), math.atan2(p0[1] - cy, p0[0] - cx), 2 * half)


def biarc(p0: Point, d0: Point, p1: Point, d1: Point) -> list[Curve]:
    """p0をd0の向きに出てp1にd1の向きで着く、接線でつながる2本の円弧。"""
    if dist(p0, p1) <= TOL:
        return []
    vx, vy = p1[0] - p0[0], p1[1] - p0[1]
    vt = vx * (d0[0] + d1[0]) + vy * (d0[1] + d1[1])
    vv = vx * vx + vy * vy
    bend = (d0[0] - d1[0]) ** 2 + (d0[1] - d1[1]) ** 2
    root = math.sqrt(vt * vt + bend * vv)
    middle = (p0[0] + p1[0]) / 2, (p0[1] + p1[1]) / 2
    # 両端から接線に沿って同じ長さaだけ進んだ点の中点を、つなぎ目にする
    if vt > 0 and vt + root > 1e-9 * math.sqrt(vv):
        a = vv / (vt + root)
    elif bend > 1e-9:
        a = (root - vt) / bend
    else:  # 向きが同じで、真横または後ろにある点へ向かう
        a = 0.0
    joint = middle[0] + a * (d0[0] - d1[0]) / 2, middle[1] + a * (d0[1] - d1[1]) / 2
    if dist(p0, joint) <= TOL or dist(p1, joint) <= TOL:
        return [tangent_arc(p0, d0, p1)]
    return [
        tangent_arc(p0, d0, joint),
        tangent_arc(p1, (-d1[0], -d1[1]), joint).reversed(),
    ]


def follow(
    point: Callable[[float], Point],
    velocity: Callable[[float], Point],
    t0: float,
    t1: float,
    limit: float,
    depth: int = 12,
) -> list[Curve]:
    """媒介変数の曲線point(t)を、ずれがlimit以内の円弧の列で表す。velocityは進む向き。"""
    curves = biarc(point(t0), _unit(velocity(t0)), point(t1), _unit(velocity(t1)))
    if not curves:
        return []
    checks = (point(t0 + (t1 - t0) * k) for k in (0.15, 0.3, 0.5, 0.7, 0.85))
    if depth and any(min(c.distance(q) for c in curves) > limit for q in checks):
        middle = (t0 + t1) / 2
        return [
            *follow(point, velocity, t0, middle, limit, depth - 1),
            *follow(point, velocity, middle, t1, limit, depth - 1),
        ]
    return curves


def _unit(v: Point) -> Point:
    n = math.hypot(*v)
    return v[0] / n, v[1] / n


def ellipse_arc(center: Point, rx: float, ry: float, a0: float, a1: float) -> list[Curve]:
    """軸が水平・垂直な楕円の一部。角度は、円を縦横に引き伸ばす前の角度で表す。"""
    if abs(rx - ry) <= TOL:
        return [Arc(center, rx, a0, a1 - a0)]
    s = math.copysign(1.0, a1 - a0)
    quarter = math.pi / 2

    def point(a: float) -> Point:
        return center[0] + rx * math.cos(a), center[1] + ry * math.sin(a)

    def velocity(a: float) -> Point:
        return -s * rx * math.sin(a), s * ry * math.cos(a)

    # 上下左右の端がずれないように、必ずそこで区切る
    low, high = sorted((a0, a1))
    stops = [k * quarter for k in range(math.ceil(low / quarter), math.floor(high / quarter) + 1)]
    stops = [a for a in stops if low + 1e-9 < a < high - 1e-9]
    stops = [low, *stops, high]
    if s < 0:
        stops.reverse()
    limit = tolerance(max(rx, ry))
    return [c for a, b in zip(stops, stops[1:]) for c in follow(point, velocity, a, b, limit)]


def sine_wave(width: float, height: float) -> list[Curve]:
    """左端の中央から上がり始める、1周期の正弦曲線。左下が原点の、幅widthと高さheightの枠に収まる。"""
    k, r = math.tau / width, height / 2

    def point(x: float) -> Point:
        return x, r + r * math.sin(k * x)

    def velocity(x: float) -> Point:
        return 1.0, r * k * math.cos(k * x)

    # 山と谷の頂点と、傾きが最も急な中央がずれないように、必ずそこで区切る
    stops = [width * i / 4 for i in range(5)]
    limit = tolerance(max(width, height))
    return [c for a, b in zip(stops, stops[1:]) for c in follow(point, velocity, a, b, limit)]


def bezier(p0: Point, p1: Point, p2: Point, p3: Point) -> list[Curve]:
    """3次ベジエ曲線。"""
    points = p0, p1, p2, p3
    steps = [(b[0] - a[0], b[1] - a[1]) for a, b in zip(points, points[1:])]

    def mix(weights: Sequence[float], values: Sequence[Point]) -> Point:
        return (
            sum(w * v[0] for w, v in zip(weights, values)),
            sum(w * v[1] for w, v in zip(weights, values)),
        )

    size = max(dist(p0, p) for p in points)
    if size <= TOL:
        return []

    def point(t: float) -> Point:
        s = 1 - t
        return mix((s * s * s, 3 * s * s * t, 3 * s * t * t, t * t * t), points)

    def velocity(t: float) -> Point:
        s = 1 - t
        v = mix((s * s, 2 * s * t, t * t), steps)
        if math.hypot(*v) > 1e-9 * size:
            return v
        # 端にハンドルがないときなどは速さが0になるので、そこからの進み方で向きを決める
        a, b = (t, t + 1e-6) if t < 0.5 else (t - 1e-6, t)
        p, q = point(a), point(b)
        return (q[0] - p[0], q[1] - p[1]) if p != q else (1.0, 0.0)

    stops = (0.0, 0.5, 1.0) if dist(p0, p3) <= TOL else (0.0, 1.0)  # 両端が同じ点なら、輪になっている
    limit = tolerance(size)
    return [c for a, b in zip(stops, stops[1:]) for c in follow(point, velocity, a, b, limit)]


def nurbs(
    degree: int, knots: Sequence[float], controls: Sequence[Point], weights: Sequence[float] = ()
) -> list[Curve]:
    """制御点と節点で表したスプライン曲線。weightsを省略すると、すべて同じ重みになる。"""
    n = len(controls)
    weights = weights or [1.0] * n
    if not (1 <= degree < n and len(knots) == n + degree + 1 and len(weights) == n):
        raise ValueError("スプラインの点の数が正しくありません")
    if any(b < a for a, b in zip(knots, knots[1:])) or min(weights) <= 0:
        raise ValueError("スプラインの節点または重みが正しくありません")
    # 重みを掛けた3次元の点にすると、重みのない曲線と同じように計算できる
    raised = [(x * w, y * w, w) for (x, y), w in zip(controls, weights)]
    short = 1e-12 * (knots[-1] - knots[0])
    curves: list[Curve] = []
    for k in range(degree, n):
        a, b = knots[k], knots[k + 1]
        if b - a > short:
            # 節点で区切った1区間を、ベジエ曲線の制御点に直す
            stops = [[a] * (degree - i) + [b] * i for i in range(degree + 1)]
            curves += _rational([_blossom(degree, knots, raised, k, s) for s in stops])
    return curves


_Raised = tuple[float, float, float]


def _mixed(p: _Raised, q: _Raised, t: float) -> _Raised:
    return tuple(a + (b - a) * t for a, b in zip(p, q))


def _blossom(
    degree: int, knots: Sequence[float], points: Sequence[_Raised], k: int, stops: Sequence[float]
) -> _Raised:
    """k番目の区間の多項式の極形式。stopsがすべてtなら、曲線の上のtでの点になる。"""
    d = list(points[k - degree : k + 1])
    for r, t in enumerate(stops, 1):
        for j in range(degree, r - 1, -1):
            low, high = knots[k - degree + j], knots[k + 1 + j - r]
            d[j] = _mixed(d[j - 1], d[j], (t - low) / (high - low))
    return d[degree]


def _rational(controls: Sequence[_Raised]) -> list[Curve]:
    """重みを掛けた制御点で表した、1つのベジエ曲線。"""
    flat = [(x / w, y / w) for x, y, w in controls]
    size = max(dist(flat[0], p) for p in flat)
    if size <= TOL:
        return []

    def last_two(t: float) -> Sequence[_Raised]:
        points = controls
        while len(points) > 2:
            points = [_mixed(p, q, t) for p, q in zip(points, points[1:])]
        return points

    def point(t: float) -> Point:
        x, y, w = _mixed(*last_two(t), t)
        return x / w, y / w

    def velocity(t: float) -> Point:
        a, b = last_two(t)
        x, y, w = _mixed(a, b, t)
        v = (b[0] - a[0]) * w - x * (b[2] - a[2]), (b[1] - a[1]) * w - y * (b[2] - a[2])
        if math.hypot(*v) <= 1e-9 * size * w * w:  # 制御点が重なっていて、速さが0になる
            p, q = (point(t), point(t + 1e-4)) if t < 0.5 else (point(t - 1e-4), point(t))
            v = q[0] - p[0], q[1] - p[1]
        return v if any(v) else (1.0, 0.0)

    return follow(point, velocity, 0.0, 1.0, tolerance(size))


def smooth_through(points: Sequence[Point], closed: bool = False) -> list[Curve]:
    """すべての点を順に、through_directionsの向きに通る、円弧の列。"""
    n = len(points)
    if n == 2:
        return [Line(*points)]
    directions = through_directions(points, closed)
    curves: list[Curve] = []
    for i in range(n if closed else n - 1):
        j = (i + 1) % n
        curves += biarc(points[i], directions[i], points[j], directions[j])
    return curves


def through_directions(points: Sequence[Point], closed: bool = False) -> list[Point]:
    """すべての点を順になめらかに通るときの、各点での向き。

    前後の点とあわせた3点を通る円の接線をもとに決める。
    """
    n = len(points)
    directions: list[Point] = []
    for i in range(n):
        if closed or 0 < i < n - 1:
            directions.append(_through_direction(points[i - 1], points[i], points[(i + 1) % n]))
        else:
            directions.append((0.0, 0.0))
    if not closed:  # 端では、隣の点での向きから円弧1本でつながる向きにする
        directions[0] = _mirrored(directions[1], points[0], points[1])
        directions[-1] = _mirrored(directions[-2], points[-1], points[-2])
    return directions


def _through_direction(a: Point, p: Point, b: Point) -> Point:
    """aからpを通ってbへ向かうときの、pでの向き。"""
    ax, ay = p[0] - a[0], p[1] - a[1]
    bx, by = b[0] - p[0], b[1] - p[1]
    na, nb = math.hypot(ax, ay), math.hypot(bx, by)
    if na <= TOL or nb <= TOL:
        raise ValueError("同じ点が続いています")
    # 円の接線は、両側の弦の単位ベクトルを、相手側の弦の長さで重みづけした和になる
    wa, wb = nb, na
    back = -(ax * bx + ay * by) / (na * nb)
    if back > 0:
        # 鋭く折り返す点では、弦に逆らう向きになると曲線が大きくふくらむため、直角までに抑える
        wa, wb = min(wa, wb / back), min(wb, wa / back)
    x, y = ax / na * wa + bx / nb * wb, ay / na * wa + by / nb * wb
    if math.hypot(x, y) <= 1e-9 * (na + nb):  # 来た方向へまっすぐ戻る
        x, y = -ay, ax
    return _unit((x, y))


def _mirrored(d: Point, end: Point, neighbor: Point) -> Point:
    """端から隣の点へ、向きdに続く円弧で向かうときの、端での向き。"""
    ux, uy = _unit((neighbor[0] - end[0], neighbor[1] - end[1]))
    k = 2 * (d[0] * ux + d[1] * uy)
    return k * ux - d[0], k * uy - d[1]
