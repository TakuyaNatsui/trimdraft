"""カーソル位置を、図形の特徴点・交点・グリッドに吸着させる。"""

from __future__ import annotations

from collections.abc import Collection, Iterable
from dataclasses import dataclass
from itertools import combinations

from ..geometry import TOL, BBox, Line, Point, dist, intersections
from ..model import Shape

# 同じ距離に複数の候補があるときの優先順
PRIORITY = {"port": 0, "end": 1, "int": 2, "center": 3, "mid": 4, "quad": 5}

# 交点を探す線の本数の上限（全体を縮小表示したときに計算量が膨らむのを防ぐ）
MAX_NEAR_CURVES = 20


@dataclass(frozen=True)
class Snap:
    point: Point
    kind: str | None  # port / end / int / center / mid / quad / on / grid、吸着なしはNone


def near_box(box: BBox, p: Point, margin: float) -> bool:
    return (
        box[0] - margin <= p[0] <= box[2] + margin and box[1] - margin <= p[1] <= box[3] + margin
    )


def find_snap(
    shapes: Iterable[Shape],
    p: Point,
    radius: float,
    grid: float | None,
    exclude: Collection[int] = (),
) -> Snap:
    """半径radius以内の図形の点を優先し、なければgrid間隔の格子点に吸着する。"""
    if radius > 0:
        found: list[Snap] = []
        near = []
        for s in shapes:
            if s.id in exclude or not near_box(s.snap_bbox, p, radius):
                continue
            found += [Snap(q, kind) for q, kind in s.snap_points if dist(p, q) <= radius]
            near += [(d, s.id, c) for c in s.curves if (d := c.distance(p)) <= radius]
        near.sort(key=lambda item: item[0])
        for (_, id_a, a), (_, id_b, b) in combinations(near[:MAX_NEAR_CURVES], 2):
            if id_a != id_b:
                found += [Snap(q, "int") for q in intersections(a, b) if dist(p, q) <= radius]
        if found:
            return min(found, key=lambda s: (round(dist(p, s.point) / TOL), PRIORITY[s.kind]))
    if grid:
        return Snap((_round_to(p[0], grid), _round_to(p[1], grid)), "grid")
    return Snap(p, None)


def find_joint(
    shapes: Iterable[Shape], p: Point, radius: float, grid: float | None, exclude: Collection[int] = ()
) -> Snap | None:
    """配線をつなげる位置。端子や辺の中点などが近くになければ、最も近い線の上に吸着する。"""
    near = [s for s in shapes if s.id not in exclude and near_box(s.snap_bbox, p, radius)]
    points = [(q, kind) for s in near for q, kind in s.snap_points if kind != "center"]
    found = [Snap(q, kind) for q, kind in points if dist(p, q) <= radius]
    if found:
        return min(found, key=lambda s: (round(dist(p, s.point) / TOL), PRIORITY[s.kind]))
    curves = [(d, c) for s in near if s.is_outline for c in s.curves if (d := c.distance(p)) <= radius]
    if not curves:
        return None
    c = min(curves, key=lambda item: item[0])[1]
    q = c.point(c.nearest_param(p))
    if grid and isinstance(c, Line):  # 縦横の線の上では、線に沿って格子にそろえる
        for k in (0, 1):
            if c.p0[1 - k] == c.p1[1 - k]:
                low, high = sorted((c.p0[k], c.p1[k]))
                along = max(low, min(high, _round_to(p[k], grid)))
                q = (along, c.p0[1]) if k == 0 else (c.p0[0], along)
    return Snap(q, "on")


def _round_to(v: float, step: float) -> float:
    # 0.1刻みなどで 0.30000000000000004 のような端数が残らないようにする
    return round(round(v / step) * step, 9)
