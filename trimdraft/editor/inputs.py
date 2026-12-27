"""入力欄の数値で、作図中の点の位置を決める。"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

from ..geometry import TOL, Point, dist
from ..model import ArcShape, ShapeError, polar


@dataclass(frozen=True)
class Field:
    """画面の入力欄1つ分。"""

    label: str
    unit: str
    value: float | str | None
    locked: bool = False  # 入力した値に固定しているか


class Inputs:
    """次の点を決める、いくつかの数値。pointsは、すでに決まった点。"""

    names: tuple[tuple[str, str], ...]  # (名前, 単位)

    def read(self, points: Sequence[Point], p: Point) -> tuple[float | None, ...]:
        """次の点をpとしたときの値。"""
        raise NotImplementedError

    def place(self, points: Sequence[Point], p: Point, *values: float) -> Point:
        """値を満たす点。値だけでは決まらない向きなどは、pに合わせる。"""
        raise NotImplementedError


class PolarInputs(Inputs):
    names = ("長さ", "mm"), ("角度", "°")

    def read(self, points, p):
        (x, y) = points[-1]
        return dist((x, y), p), math.degrees(math.atan2(p[1] - y, p[0] - x))

    def place(self, points, p, length, angle):
        return polar(points[-1], length, angle)


class RadialInputs(PolarInputs):
    names = ("半径", "mm"), ("角度", "°")


def arc_turn(center: Point, start: Point, end: Point, side: float) -> float:
    """中心から見て、始点から終点まで回る角度 [°]。sideが負なら右回りで、それ以外は左回り。"""
    if dist(center, end) <= TOL:
        raise ShapeError("終点は、中心から離してください")
    a, b = (math.atan2(p[1] - center[1], p[0] - center[0]) for p in (start, end))
    turn = math.degrees(b - a) % 360
    if min(turn, 360 - turn) < 1e-9:
        return 0.0
    return turn - 360 if side < 0 else turn


class ArcEndInputs(Inputs):
    """中心と始点が決まった円弧の終点。2つの値は、どちらか片方だけを入力する。"""

    names = ("終点の角度", "°"), ("中心角", "°")

    def __init__(self, side: float) -> None:
        self.side = side

    def read(self, points, p):
        center, start = points
        try:
            turn = abs(arc_turn(center, start, p, self.side))
        except ShapeError:
            return None, None
        return math.degrees(math.atan2(p[1] - center[1], p[0] - center[0])), turn

    def placed(self, points: Sequence[Point], index: int, value: float) -> Point:
        """index番目の値を満たす終点。"""
        center, start = points
        if index == 1:
            if not 0 < value < 360:
                raise ShapeError("中心角は、0°より大きく360°より小さい値にしてください")
            first = math.degrees(math.atan2(start[1] - center[1], start[0] - center[0]))
            value = first + math.copysign(value, self.side)
        return polar(center, dist(center, start), value)


class BoxInputs(Inputs):
    names = ("幅", "mm"), ("高さ", "mm")

    def read(self, points, p):
        (x, y) = points[-1]
        return abs(p[0] - x), abs(p[1] - y)

    def place(self, points, p, width, height):
        (x, y) = points[-1]
        return x + math.copysign(width, p[0] - x), y + math.copysign(height, p[1] - y)


class DiameterInputs(Inputs):
    names = (("直径", "mm"),)

    def read(self, points, p):
        return (2 * dist(points[0], p),)

    def place(self, points, p, diameter):
        # 円の形は向きによらないので、半径に端数が出にくい真横の点にする
        (x, y) = points[0]
        return x + diameter / 2, y


class RadiusInputs(Inputs):
    """両端が決まった円弧の半径。"""

    names = (("半径", "mm"),)

    def read(self, points, p):
        try:
            return (ArcShape.through(*points, p).radius,)
        except ShapeError:
            return (None,)

    def place(self, points, p, radius):
        (ax, ay), (bx, by) = points
        half = dist(*points) / 2
        if radius < half - TOL:
            raise ShapeError(f"この2点を通る円弧の半径は、{math.ceil(half * 100) / 100:g} mm以上です")
        # 弦の中点から見て、カーソルのある側へふくらませる
        nx, ny = (ay - by) / (2 * half), (bx - ax) / (2 * half)
        mx, my = (ax + bx) / 2, (ay + by) / 2
        side = (p[0] - mx) * nx + (p[1] - my) * ny
        depth = math.sqrt(max(radius * radius - half * half, 0.0))
        large = dist(p, (mx, my)) > half  # カーソルが弦を直径とする円の外なら、大きい方の円弧
        rise = math.copysign(radius + depth if large else radius - depth, side)
        return mx + nx * rise, my + ny * rise


POLAR = PolarInputs()
RADIAL = RadialInputs()
BOX = BoxInputs()
DIAMETER = DiameterInputs()
RADIUS = RadiusInputs()
