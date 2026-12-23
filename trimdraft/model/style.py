"""線と塗りの書式。"""

from __future__ import annotations

import math
import re
from collections.abc import Sequence
from dataclasses import dataclass, fields, replace
from typing import Any

from ..geometry import SLIVER, TOL, Arc, Chain, Line, Point, dist

BLACK = "#000000"

# 線種。線と空白の長さを、線の太さに対する倍率で表す
DASHES: dict[str, tuple[float, ...]] = {
    "solid": (),
    "dash": (6, 3),
    "dot": (1, 2),
    "chain": (16, 3, 1, 3),
    "chain2": (16, 3, 1, 3, 1, 3),
}
# ハッチングの線の角度 [°]
HATCHES: dict[str, tuple[float, ...]] = {
    "none": (),
    "right": (45,),
    "left": (135,),
    "cross": (45, 135),
}
HATCH_PITCH = 2.5  # ハッチングの線の間隔 [mm]
ARROWS = ("none", "arrow", "open", "diamond", "dot")
WIDTH_RANGE = (0.01, 100.0)  # mm


@dataclass(frozen=True)
class Style:
    stroke: str | None = BLACK  # 線の色。Noneなら線なし
    width: float = 0.35  # mm
    dash: str = "solid"
    start: str = "none"  # 始点と終点の矢印
    end: str = "none"
    fill: str | None = None  # 塗りの色。Noneなら塗りなし
    hatch: str = "none"

    def __post_init__(self) -> None:
        for color in (self.stroke, self.fill):
            if color is not None and not (
                isinstance(color, str) and re.fullmatch("#[0-9a-f]{6}", color)
            ):
                raise ValueError("色は #rrggbb の形式で指定してください")
        if isinstance(self.width, bool) or not isinstance(self.width, (int, float)):
            raise ValueError("線の太さが数値ではありません")
        if not WIDTH_RANGE[0] <= self.width <= WIDTH_RANGE[1]:
            raise ValueError("線の太さは{}～{:g} mmで指定してください".format(*WIDTH_RANGE))
        if not isinstance(self.dash, str) or self.dash not in DASHES:
            raise ValueError("不明な線種です")
        if self.start not in ARROWS or self.end not in ARROWS:
            raise ValueError("不明な矢印です")
        if not isinstance(self.hatch, str) or self.hatch not in HATCHES:
            raise ValueError("不明なハッチングです")

    @property
    def filled(self) -> bool:
        """面の内側に、塗りかハッチングがあるか。"""
        return self.fill is not None or self.hatch != "none"

    def fit(self, closed: bool) -> Style:
        """閉じた図形では矢印を、開いた線では塗りを除く。見えなくなる場合は線を出す。"""
        if closed:
            stroke = self.stroke or (None if self.filled else BLACK)
            return replace(self, stroke=stroke, start="none", end="none")
        return replace(self, stroke=self.stroke or BLACK, fill=None, hatch="none")

    def to_dict(self) -> dict[str, Any]:
        """既定値と違う項目だけを書き出す。"""
        values = ((f, getattr(self, f.name)) for f in fields(self))
        return {f.name: v for f, v in values if v != f.default}

    @classmethod
    def from_dict(cls, data: Any) -> Style:
        if not isinstance(data, dict):
            raise ValueError("書式の形式が正しくありません")
        return cls(**{f.name: data[f.name] for f in fields(cls) if f.name in data})


def inherited(source: Style, chain: Chain, ends: Sequence[tuple[Point, str]]) -> Style:
    """編集でできた線の書式。

    endsは元の線の端とその矢印で、端がそのまま残っている側にだけ矢印を引き継ぐ。
    """
    style = replace(source, start="none", end="none").fit(chain.closed)
    if chain.closed:
        return style

    def arrow_at(p: Point) -> str:
        return next((arrow for q, arrow in ends if dist(p, q) <= 2 * SLIVER), "none")

    return replace(style, start=arrow_at(chain.p0), end=arrow_at(chain.p1))


# --- 矢印の形 --------------------------------------------------------------


@dataclass(frozen=True)
class Arrowhead:
    outline: Chain
    filled: bool


def with_arrows(chain: Chain, style: Style, unit: float = 1.0) -> tuple[Chain, list[Arrowhead]]:
    """矢印の先から線がはみ出さないように縮めた線と、矢印の形。

    unitは、用紙の1mmに当たる図面上の長さ。
    """
    count = (style.start != "none") + (style.end != "none")
    if chain.closed or not count:
        return chain, []
    size = min((2 + 3.5 * style.width) * unit, chain.length * (0.9 if count == 1 else 0.45))
    heads = []
    trims = []
    for arrow, line in ((style.start, chain.reversed()), (style.end, chain)):
        trims.append(0.6 * size if arrow == "arrow" else 0.0)
        if arrow != "none":
            heads.append(_arrowhead(arrow, line, size))
    if any(trims):
        chain = chain.sub(trims[0], chain.length - trims[1])
    return chain, heads


def _arrowhead(kind: str, line: Chain, size: float) -> Arrowhead:
    """線の終点につける矢印。曲線では、矢印の長さだけ手前の点から見た向きにする。"""
    x, y = line.p1
    if kind == "dot":
        return Arrowhead(Chain((Arc((x, y), size * 0.3, 0.0, math.tau),), True), True)
    at = line.length - size
    i = line.index_at(at)
    bx, by = line.curves[i].point((at - line.offsets[i]) / line.curves[i].length)
    n = dist((bx, by), (x, y))
    if n <= TOL:  # 1周して元に戻る線
        (ux, uy) = line.curves[-1].direction(1)
    else:
        ux, uy = (x - bx) / n, (y - by) / n

    def at_offset(along: float, side: float) -> Point:
        return x + (ux * along - uy * side) * size, y + (uy * along + ux * side) * size

    if kind == "diamond":
        points = [at_offset(*p) for p in ((0.45, 0), (0, 0.3), (-0.45, 0), (0, -0.3))]
    else:
        points = [at_offset(*p) for p in ((-1, 0.35), (0, 0), (-1, -0.35))]
    closed = kind != "open"
    lines = [Line(p, q) for p, q in zip(points, points[1:])]
    if closed:
        lines.append(Line(points[-1], points[0]))
    return Arrowhead(Chain(tuple(lines), closed), closed)
