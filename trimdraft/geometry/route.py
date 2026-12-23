"""水平と垂直の線だけでできた経路。頂点の並びで表す。"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from dataclasses import dataclass

from .curves import TOL, Point, dist

RIGHT, UP, LEFT, DOWN = (1.0, 0.0), (0.0, 1.0), (-1.0, 0.0), (0.0, -1.0)
ANY = frozenset((RIGHT, UP, LEFT, DOWN))
WRONG_EXIT = 1e6  # 出てよい向きに反する経路の費用


@dataclass(frozen=True)
class Port:
    """経路の端と、そこから線が出る向き。"""

    point: Point
    exits: frozenset[Point] = ANY  # 出てよい向き
    ahead: Point | None = None  # できれば出たい向き


def opposite(u: Point) -> Point:
    return next(v for v in ANY if v[0] == -u[0] and v[1] == -u[1])


def heading(p: Point, q: Point) -> Point:
    """pからqへの向き。上下左右のうち、最も近いもの。"""
    dx, dy = q[0] - p[0], q[1] - p[1]
    if abs(dx) >= abs(dy):
        return RIGHT if dx > 0 else LEFT
    return UP if dy > 0 else DOWN


def aligned(p: Point, q: Point) -> bool:
    """水平または垂直に並ぶか。"""
    return abs(p[0] - q[0]) <= TOL or abs(p[1] - q[1]) <= TOL


def tidy(points: Sequence[Point]) -> list[Point]:
    """重なる点、まっすぐ続く途中の点、来た道を戻る部分を除く。すべて重なれば1点になる。"""
    result: list[Point] = []
    for p in points:
        if len(result) > 1 and _straight(result[-2], result[-1], p):
            result.pop()
        if not result or dist(result[-1], p) > TOL:
            result.append(p)
    return result


def _straight(a: Point, b: Point, c: Point) -> bool:
    return any(abs(a[k] - b[k]) <= TOL and abs(b[k] - c[k]) <= TOL for k in (0, 1))


def middle(u: float, v: float, grid: float | None) -> float:
    """uとvの真ん中。間に格子の目盛りがあれば、それにそろえる。"""
    m = (u + v) / 2
    if grid:
        on_grid = round(round(m / grid) * grid, 9)
        if min(u, v) < on_grid < max(u, v):
            return on_grid
    return m


# --- 経路を決める -------------------------------------------------------------


def route(
    a: Port, b: Port, stub: float, grid: float | None = None, swap: bool = False
) -> list[Point]:
    """2つの端を結ぶ、短くて曲がりの少ない経路。端が重なっていれば、1点だけを返す。

    stubは、遠回りをするときに端から離す長さ。swapなら、できれば最初の線の縦横を入れ替える。
    """
    best: dict[bool, tuple[float, list[Point]]] = {}  # 最初の線が水平か → (費用, 経路)
    for points in _candidates(a.point, b.point, stub, grid):
        path = tidy(points)
        if len(path) < 2:
            return path
        start, end = heading(path[0], path[1]), heading(path[-1], path[-2])
        cost = sum(dist(p, q) for p, q in zip(path, path[1:])) + 2 * stub * (len(path) - 2)
        for port, u in ((a, start), (b, end)):
            if u not in port.exits:
                cost += WRONG_EXIT
            elif port.ahead and u != port.ahead:
                cost += stub
        flat = start in (LEFT, RIGHT)
        # 費用が同じなら、先に挙げた候補を選ぶ
        if flat not in best or cost < best[flat][0] - TOL:
            best[flat] = cost, path
    found = [best[flat] for flat in (True, False) if flat in best]
    found.sort(key=lambda item: item[0])
    swap = swap and len(found) > 1 and found[1][0] < found[0][0] + WRONG_EXIT / 2
    return found[1 if swap else 0][1]


def _candidates(p: Point, q: Point, stub: float, grid: float | None) -> Iterator[list[Point]]:
    (x0, y0), (x1, y1) = p, q
    if aligned(p, q):
        yield [p, q] if x0 == x1 or y0 == y1 else [p, (x1, y0), q]
    yield [p, (x1, y0), q]
    yield [p, (x0, y1), q]
    xs = _levels(x0, x1, stub, grid)
    ys = _levels(y0, y1, stub, grid)
    yield from ([p, (x, y0), (x, y1), q] for x in xs)
    yield from ([p, (x0, y), (x1, y), q] for y in ys)
    for x in xs:
        for y in ys:
            yield [p, (x, y0), (x, y), (x1, y), q]
            yield [p, (x0, y), (x, y), (x, y1), q]
    for i in (-stub, stub):
        for j in (-stub, stub):
            yield from ([p, (x0 + i, y0), (x0 + i, y), (x1 + j, y), (x1 + j, y1), q] for y in ys)
            yield from ([p, (x0, y0 + i), (x, y0 + i), (x, y1 + j), (x1, y1 + j), q] for x in xs)


def _levels(u: float, v: float, stub: float, grid: float | None) -> list[float]:
    """途中の線を置く位置の候補。"""
    return [middle(u, v, grid), min(u, v) - stub, max(u, v) + stub, min(u, v) + stub, max(u, v) - stub]


# --- 端を動かす -------------------------------------------------------------


def with_end(points: Sequence[Point], q: Point, grid: float | None = None) -> list[Point]:
    """終点をqへ動かした経路。曲がり方は、なるべく変えない。"""
    *head, u, p = points
    k = 0 if abs(u[1] - p[1]) <= abs(u[0] - p[0]) else 1  # 最後の線が伸びる向き。0ならx、1ならy
    if not head:
        if aligned(u, q):
            return tidy([u, q])
        m = middle(u[k], q[k], grid)
        return [u, _at(k, m, u), _at(k, m, q), q]
    turn = u[k]
    if len(head) == 2:
        # コの字ではなく段違いの形なら、途中の線を両端の間に保つ
        a = head[0]
        if (turn - a[k]) * (p[k] - turn) > 0 and (turn - a[k]) * (q[k] - turn) <= 0:
            turn = middle(a[k], q[k], grid)
            head = [a, _at(k, turn, a)]
    return tidy([*head, _at(k, turn, q), q])


def _at(k: int, value: float, p: Point) -> Point:
    """pの、k番目の座標だけをvalueに変えた点。"""
    return (value, p[1]) if k == 0 else (p[0], value)


def with_start(points: Sequence[Point], q: Point, grid: float | None = None) -> list[Point]:
    return with_end(points[::-1], q, grid)[::-1]
