"""線の編集: トリム、分割、延長、角での結合、端点の結合。"""

from __future__ import annotations

import math
from bisect import bisect_right
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass

from .chain import SLIVER, Chain
from .curves import TOL, Arc, Curve, Line, Point, dist, overlaps
from .intersect import carrier_intersections, same_carrier, touch_points


class EditError(ValueError):
    """指定された線では操作が成り立たない。"""


# --- トリムと分割 ---------------------------------------------------------


def cut_positions(chain: Chain, others: Iterable[Chain], corners: bool = False) -> list[float]:
    """chainを切る位置。othersとの交点・接点・重なりの端と、自分自身との交点。

    cornersがTrueなら、chainの角でも切る。
    """
    found: list[float] = []
    n = len(chain.curves)
    curves = [*chain.curves, *(b for other in others for b in other.curves)]
    pairs = sorted(_near_pairs(curves, n))
    for i, k in pairs:
        if k >= n:
            found += [chain.position(i, p) for p in touch_points(curves[i], curves[k])]
    for i, j in pairs:
        if j >= n:
            continue
        for p in touch_points(chain.curves[i], chain.curves[j]):
            si, sj = chain.position(i, p), chain.position(j, p)
            gap = sj - si
            if chain.closed:
                gap = min(gap, chain.length - gap)
            if gap > SLIVER:  # 隣どうしが共有する頂点は、交点とみなさない
                found += [si, sj]
    if corners:
        found += chain.offsets[:-1]
    return chain.distinct(found)


def _near_pairs(curves: Sequence[Curve], n: int) -> Iterator[tuple[int, int]]:
    """交わる可能性のある、範囲が重なる2本の番号。小さい方の番号はn未満のものに限る。"""
    boxes = [c.bbox for c in curves]
    active: list[int] = []
    for i in sorted(range(len(curves)), key=lambda i: boxes[i][0]):  # 左から順に、x方向に重なるものを比べる
        box = boxes[i]
        active = [j for j in active if boxes[j][2] + SLIVER >= box[0]]
        for j in active:
            if (i < n or j < n) and overlaps(box, boxes[j], SLIVER):
                yield (i, j) if i < j else (j, i)
        active.append(i)


@dataclass(frozen=True)
class Trimmed:
    removed: Chain
    rest: tuple[Chain, ...]


def trim(
    chain: Chain, at: float, others: Iterable[Chain], corners: bool = False
) -> Trimmed | None:
    """位置atを含む部分を、両側の最寄りの切れ目まで取り除く。

    切れ目がなければ全体を取り除く。atがちょうど切れ目の上ならNoneを返す。
    """
    cuts = cut_positions(chain, others, corners)
    if any(abs(at - s) <= SLIVER for s in cuts):
        return None
    total = chain.length
    k = bisect_right(cuts, at)
    if chain.closed:
        if len(cuts) < 2:
            return Trimmed(chain, ())
        lo, hi = cuts[k - 1], cuts[k % len(cuts)]  # k=0なら最後の切れ目に戻る
        removed = chain.sub(lo, hi if hi > lo else hi + total)
        return Trimmed(removed, (chain.sub(hi, lo if lo > hi else lo + total),))
    lo = cuts[k - 1] if k else 0.0
    hi = cuts[k] if k < len(cuts) else total
    rest = [chain.sub(a, b) for a, b in ((0.0, lo), (hi, total)) if b > a]
    return Trimmed(chain.sub(lo, hi), tuple(rest))


def split(chain: Chain, others: Iterable[Chain]) -> list[Chain]:
    """すべての切れ目で分割する。分かれない場合は元の並びだけを返す。"""
    cuts = cut_positions(chain, others)
    if len(cuts) < (2 if chain.closed else 1):
        return [chain]
    if chain.closed:
        cuts.append(cuts[0] + chain.length)
    else:
        cuts = [0.0, *cuts, chain.length]
    return [chain.sub(a, b) for a, b in zip(cuts, cuts[1:])]


# --- 延長 ---------------------------------------------------------------


@dataclass(frozen=True)
class Extended:
    added: Chain
    result: Chain


def extend(chain: Chain, from_start: bool, others: Iterable[Chain]) -> Extended | None:
    """開いた並びの端を、最初に当たる線まで延ばす。当たる線がなければNone。"""
    if from_start:
        found = extend(chain.reversed(), False, others)
        return found and Extended(found.added.reversed(), found.result.reversed())
    last = chain.curves[-1]
    targets = [b for other in others for b in other.curves] + list(chain.curves[:-1])
    if isinstance(last, Line):
        x, y = last.p1
        ux, uy = last.direction(1)
        reach = 1.0 + max(
            (math.hypot(qx - x, qy - y) for b in targets for qx in b.bbox[::2] for qy in b.bbox[1::2]),
            default=0.0,
        )
        ray: Curve = Line(last.p1, (x + ux * reach, y + uy * reach))
    else:
        rest = math.tau - abs(last.sweep)
        if rest * last.radius <= SLIVER:
            return None
        ray = Arc(
            last.center, last.radius, last.angle + last.sweep, math.copysign(rest, last.sweep)
        )
    total = ray.length
    hits = [ray.nearest_param(p) * total for b in targets for p in touch_points(ray, b)]
    hits = [s for s in hits if SLIVER < s < total - SLIVER]
    if not hits:
        return None
    added = ray.sub(0, min(hits) / total)
    return Extended(Chain((added,)), Chain((*chain.curves, added)).simplified())


# --- 角での結合 -----------------------------------------------------------


def corner(a: Chain, at_a: float, b: Chain, at_b: float) -> Chain:
    """2本の線を、延長または切り詰めて角でつなぐ。

    at_a・at_bは選んだ位置で、交点から見てその側を残す。同じ並びの最初と最後の線を
    選んだ場合は、輪郭を閉じる。
    """
    if a.closed or b.closed:
        raise EditError("閉じた図形は角で結合できません")
    ia, ib = a.index_at(at_a), b.index_at(at_b)
    if a == b:
        return _close_corner(a, ia, ib)
    ca, cb = a.curves[ia], b.curves[ib]
    if same_carrier(ca, cb):
        if len(a.curves) == len(b.curves) == 1 and isinstance(ca, Line):
            return Chain((_hull([ca, cb]),))
        raise EditError("同じ直線または円の上にあるため、角を作れません")
    pa, pb = ca.point(_local(a, ia, at_a)), cb.point(_local(b, ib, at_b))
    options = []
    for x in carrier_intersections(ca, cb):
        keep_a, keep_b = _keep(a, ia, at_a, x), _keep(b, ib, at_b, x)
        if keep_a and keep_b:
            options.append((dist(pa, x) + dist(pb, x), keep_a, keep_b))
    if not options:
        raise EditError("延長しても交わらないため、角を作れません")
    _, keep_a, keep_b = min(options, key=lambda o: o[0])
    curves = [*keep_a.curves, *keep_b.reversed().curves]
    return Chain(tuple(_connect(curves, False, 0.0)))


def _local(chain: Chain, index: int, s: float) -> float:
    return (s - chain.offsets[index]) / chain.curves[index].length


def _keep(chain: Chain, index: int, at: float, x: Point) -> Chain | None:
    """chainのindex番目の線を点xまで延長または切り詰め、xで終わる並びにする。"""
    c = chain.curves[index]
    t = c.carrier_param(x)
    eps = SLIVER / c.length
    can_start, can_end = index == 0, index == len(chain.curves) - 1
    if isinstance(c, Arc):
        turn = math.tau / abs(c.sweep)  # 1周分の媒介変数
        if t > turn - eps:
            t -= turn
        # 円弧の外にある点には、両端のうち近い方から延ばす
        if t > 1 + eps and can_start and (not can_end or turn - t < t - 1):
            t -= turn
    if t > 1 + eps and not can_end or t < -eps and not can_start:
        return None
    keep_head = t > 1 - eps or (t > eps and _local(chain, index, at) <= t)
    if keep_head:
        return Chain((*chain.curves[:index], c.sub(0, t)))
    return Chain((c.sub(t, 1), *chain.curves[index + 1 :])).reversed()


def _close_corner(chain: Chain, i: int, j: int) -> Chain:
    if i == j or {i, j} != {0, len(chain.curves) - 1}:
        raise EditError("輪郭を閉じるには、両端の線を選んでください")
    first, last = chain.curves[0], chain.curves[-1]
    options = []
    for x in carrier_intersections(first, last):
        # 先頭の線は終点側、末尾の線は始点側を必ず残す
        head = _keep(Chain((first,)), 0, chain.length, x)
        tail = _keep(Chain((last,)), 0, 0.0, x)
        if head and tail and head.p0 == first.p1 and tail.p0 == last.p0:
            options.append((dist(chain.p0, x) + dist(chain.p1, x), head, tail))
    if not options:
        raise EditError("延長しても交わらないため、角を作れません")
    _, head, tail = min(options, key=lambda o: o[0])
    curves = [head.curves[0].reversed(), *chain.curves[1:-1], tail.curves[0]]
    return Chain(tuple(_connect(curves, True, 0.0)), True)


# --- 端点の結合 -----------------------------------------------------------


@dataclass(frozen=True)
class Joined:
    chain: Chain
    members: tuple[int, ...]  # 元の並びの番号


def join(chains: Sequence[Chain], gap: float) -> list[Joined]:
    """すき間がgap以内の端点をつなぐ。

    同じ直線・同じ円の上で重なる、または続く線は1本にまとめる。1点に3本以上が
    集まる場合は、最もなめらかに続く2本をつなぐ。閉じた並びには手を加えない。
    """
    done = [Joined(c, (i,)) for i, c in enumerate(chains) if c.closed]
    items = _merge_overlaps([Joined(c, (i,)) for i, c in enumerate(chains) if not c.closed], gap)
    done += [item for item in items if item.chain.closed]
    items = [item for item in items if not item.chain.closed]
    partner = _pair_ends([item.chain for item in items], gap)

    visited: set[int] = set()
    # 相手のいない端から順にたどり、残ったものは輪になっている
    starts = [(i, e) for i in range(len(items)) for e in (0, 1) if (i, e) not in partner]
    starts += [(i, 0) for i in range(len(items))]
    for start in starts:
        if start[0] in visited:
            continue
        curves: list[Curve] = []
        members: list[int] = []
        entry: tuple[int, int] | None = start
        while entry and entry[0] not in visited:
            i, end = entry
            visited.add(i)
            chain = items[i].chain if end == 0 else items[i].chain.reversed()
            curves += chain.curves
            members += items[i].members
            entry = partner.get((i, 1 - end))
        closed = entry is not None
        if len(members) > 1 or closed:
            chain = Chain(tuple(_connect(curves, closed, gap)), closed).simplified()
            done.append(Joined(chain, tuple(sorted(members))))
        else:
            done.append(items[start[0]])
    return sorted(done, key=lambda item: item.members)


def _pair_ends(chains: Sequence[Chain], gap: float) -> dict[tuple[int, int], tuple[int, int]]:
    """つなぐ端どうしの対応。端は (並びの番号, 0=始点・1=終点) で表す。"""
    reach = max(gap, TOL)
    cells: dict[tuple[int, int], list] = {}
    pairs = []
    for i, chain in enumerate(chains):
        for end in (0, 1):
            p = chain.p1 if end else chain.p0
            dx, dy = chain.curves[-1].direction(1) if end else chain.curves[0].direction(0)
            out = (dx, dy) if end else (-dx, -dy)
            cx, cy = math.floor(p[0] / reach), math.floor(p[1] / reach)
            for nx in (cx - 1, cx, cx + 1):
                for ny in (cy - 1, cy, cy + 1):
                    for j, other_end, q, other_out in cells.get((nx, ny), ()):
                        d = dist(p, q)
                        if d > reach or (i == j and len(chain.curves) == 1):
                            continue
                        if _twin_lines(chain, chains[j], reach):
                            continue
                        # 外向きの方向が正反対なら、なめらかに続く
                        bend = round(out[0] * other_out[0] + out[1] * other_out[1], 9)
                        pairs.append((0.0 if d <= TOL else d, bend, (j, other_end), (i, end)))
            cells.setdefault((cx, cy), []).append((i, end, p, out))
    partner: dict[tuple[int, int], tuple[int, int]] = {}
    for _, _, a, b in sorted(pairs):
        if a not in partner and b not in partner:
            partner[a], partner[b] = b, a
    return partner


def _twin_lines(a: Chain, b: Chain, reach: float) -> bool:
    """両端とも近い、ほぼ重複した2本の線分か。つなぐと面積のない輪郭になってしまう。"""
    if any(len(c.curves) > 1 or isinstance(c.curves[0], Arc) for c in (a, b)):
        return False
    return any(
        dist(a.p0, p) <= reach and dist(a.p1, q) <= reach for p, q in ((b.p0, b.p1), (b.p1, b.p0))
    )


def _connect(curves: list[Curve], closed: bool, gap: float) -> list[Curve]:
    """隣り合う線の端のずれをなくす。円弧や曲線は変えず、線分の端を動かす。

    TOL以内のずれは、座標に端数が入らないようにそのまま残す。
    """
    curves = list(curves)
    result: list[Curve] = []
    n = len(curves)
    for i in range(n):
        j = (i + 1) % n
        bridge = None
        a, b = curves[i], curves[j]
        p, q = a.p1, b.p0
        if (j or closed) and dist(p, q) > TOL:
            free_a, free_b = (isinstance(c, Line) and not c.origin for c in (a, b))
            if free_a and free_b:
                x = _meeting_point(a, b, gap)
                curves[i], curves[j] = Line(a.p0, x), Line(x, b.p1)
            elif free_a:
                curves[i] = Line(a.p0, q)
            elif free_b:
                curves[j] = Line(p, b.p1)
            else:
                bridge = Line(p, q)
        result.append(curves[i])
        if bridge:
            result.append(bridge)
    if closed:
        result[0] = curves[0]  # 最後の線とのずれを直した結果を反映する
    return [c for c in result if c.length > TOL]


def _meeting_point(a: Line, b: Line, gap: float) -> Point:
    """向きを変えずにつながる交点が近くにあればその点、なければ中点。"""
    p, q = a.p1, b.p0
    for x in carrier_intersections(a, b):
        if dist(x, p) <= 2 * gap and dist(x, q) <= 2 * gap:
            return x
    return (p[0] + q[0]) / 2, (p[1] + q[1]) / 2


def _hull(lines: Sequence[Line]) -> Line:
    """同じ直線上の線分すべてを含む線分。"""
    base = max(lines, key=lambda c: c.length)
    points = sorted((p for c in lines for p in (c.p0, c.p1)), key=base.carrier_param)
    return Line(points[0], points[-1])


def _merge_overlaps(items: list[Joined], gap: float) -> list[Joined]:
    """1本だけの線のうち、同じ直線・同じ円の上で重なるか続くものをまとめる。"""
    single = [
        i for i, item in enumerate(items) if len(c := item.chain.curves) == 1 and not c[0].origin
    ]
    curve = {i: items[i].chain.curves[0] for i in single}
    box = {i: curve[i].bbox for i in single}
    group = {i: i for i in single}

    def root(i: int) -> int:
        while group[i] != i:
            group[i] = group[group[i]]
            i = group[i]
        return i

    # x方向に重なるものだけを比べる
    active: list[int] = []
    for i in sorted(single, key=lambda i: box[i][0]):
        active = [j for j in active if box[j][2] + gap >= box[i][0]]
        for j in active:
            near_y = box[j][1] <= box[i][3] + gap and box[i][1] <= box[j][3] + gap
            if near_y and same_carrier(curve[i], curve[j]) and _touching(curve[i], curve[j], gap):
                group[root(i)] = root(j)
        active.append(i)

    result = [item for i, item in enumerate(items) if i not in curve]
    members: dict[int, list[int]] = {}
    for i in single:
        members.setdefault(root(i), []).append(i)
    for indexes in members.values():
        curves = [curve[i] for i in indexes]
        if isinstance(curves[0], Line):
            chain = Chain((_hull(curves),)) if len(curves) > 1 else items[indexes[0]].chain
        else:
            chain = _union_arcs(curves, gap)
        result.append(Joined(chain, tuple(sorted(m for i in indexes for m in items[i].members))))
    return result


def _touching(a: Curve, b: Curve, gap: float) -> bool:
    reach = max(gap, TOL)
    return any(a.distance(p) <= reach for p in (b.p0, b.p1)) or any(
        b.distance(p) <= reach for p in (a.p0, a.p1)
    )


def _union_arcs(arcs: Sequence[Arc], gap: float) -> Chain:
    """同じ円の上でつながった円弧を1本にまとめる。1周すれば円になる。"""
    if len(arcs) == 1 and (math.tau - abs(arcs[0].sweep)) * arcs[0].radius > max(gap, TOL):
        return Chain((arcs[0],))
    base = max(arcs, key=lambda c: c.length)
    ccw = [c if c.sweep > 0 else c.reversed() for c in arcs]
    limit = max(gap, TOL) / base.radius
    for c in ccw:
        end = c.angle + c.sweep
        # endの先で、次の円弧が始まるまでの空き
        empty = min(
            0.0 if (end - o.angle) % math.tau < o.sweep - limit else (o.angle - end) % math.tau
            for o in ccw
        )
        if limit < empty < math.tau - limit:
            union = Arc(base.center, base.radius, end + empty, math.tau - empty)
            return Chain((union if base.sweep > 0 else union.reversed(),))
    return Chain((Arc(base.center, base.radius, 0.0, math.tau),), True)

