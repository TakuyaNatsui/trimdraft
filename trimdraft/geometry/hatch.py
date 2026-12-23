"""ハッチングの平行線。"""

from __future__ import annotations

import math
from bisect import bisect_left
from collections.abc import Sequence

from .chain import Chain
from .curves import Curve, Line, Motion

CLEAR = 1e-7  # 平行線を、輪郭の角や円弧に接する位置から離す距離 [mm]
MAX_LINES = 2000  # 1つの面に引く線の数の上限。超える場合は間引く


def hatch_lines(loops: Sequence[Chain], angle: float, pitch: float) -> list[Line]:
    """面の内側に引く、向きがangleの平行線。

    隣り合う図形でもそろうように、原点を通る線を基準にする。穴や自己交差の扱いは、
    containsと同じ（囲む回数が奇数なら内側）。
    """
    # 平行線が水平になる向きに回して考える
    level = Motion.about((0.0, 0.0), -angle)
    curves = [c.transformed(level) for loop in loops for c in loop.curves]
    stops = sorted(y for c in curves for y in _stops(c))
    if not stops:
        return []
    while (stops[-1] - stops[0]) / pitch > MAX_LINES:
        pitch *= 2
    result = []
    back = level.inverse
    for i in range(math.ceil(stops[0] / pitch), math.floor(stops[-1] / pitch) + 1):
        y = i * pitch
        # 角や接点を通ると、出入りを数え間違える。見分けられないほどわずかにずらして避ける
        while (k := bisect_left(stops, y - CLEAR)) < len(stops) and stops[k] <= y + CLEAR:
            y = stops[k] + 2 * CLEAR
        cuts = sorted(x for c in curves for x in _crossings(c, y))
        result += (Line(back((a, y)), back((b, y))) for a, b in zip(cuts[::2], cuts[1::2]))
    return result


def _stops(c: Curve) -> list[float]:
    """平行線を通さない高さ。線の両端と、円弧の上下の端。"""
    ends = [c.p0[1], c.p1[1]]
    if isinstance(c, Line):
        return ends
    return ends + [c.center[1] + s * c.radius for s in (-1, 1) if c.param(s * math.pi / 2) <= 1]


def _crossings(c: Curve, y: float) -> list[float]:
    """高さyの水平線が横切る位置。"""
    if isinstance(c, Line):
        a, b = c.p0[1] - y, c.p1[1] - y
        return [c.point(a / (a - b))[0]] if (a > 0) != (b > 0) else []
    h = y - c.center[1]
    if abs(h) >= c.radius:
        return []
    half = math.sqrt(c.radius**2 - h * h)
    return [c.center[0] + x for x in (-half, half) if c.param(math.atan2(h, x)) <= 1]
