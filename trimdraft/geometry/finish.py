"""輪郭の加工: フィレット、面取り、オフセット。"""

from __future__ import annotations

import math
from collections.abc import Callable, Collection, Sequence

from .chain import SLIVER, Chain, follows
from .curves import Arc, Curve, Line, Point, dist
from .edit import EditError
from .intersect import carrier_intersections
from .region import Loop, Region, combine, outline

# 向きの変化がこれ以下の頂点は、なめらかにつながっているとみなす [rad]
SMOOTH = 1e-4

# なめらかに続く円弧がこの本数以上なら、1本の曲線とみなす
SPAN = 6

# とがった角をオフセットしたとき、先端がこの倍率より遠くなるなら丸くつなぐ
MITER_LIMIT = 4.0


def turn_between(a: Curve, b: Curve) -> float:
    """aの終点からbの始点へ移るときに曲がる角度（左が正）。"""
    (ax, ay), (bx, by) = a.direction(1), b.direction(0)
    return math.atan2(ax * by - ay * bx, ax * bx + ay * by)


def pieces(chain: Chain) -> list[tuple[int, ...]]:
    """線の番号を、編集するときの単位ごとにまとめる。

    楕円や自由曲線は多数の円弧でできているため、SPAN本以上の円弧がなめらかに続く部分は
    1本の曲線として扱う。ベジエ曲線を近似した円弧も、元の曲線ごとにまとめる。ほかの線は
    1本ずつになる。閉じた並びでは、始点をまたいでまとめる。
    """
    curves, n = chain.curves, len(chain.curves)

    def continues(i: int) -> bool:
        a, b = curves[i - 1], curves[i]
        if n == 1 or (i == 0 and not chain.closed):
            return False
        if a.origin or b.origin:
            return follows(a, b)
        return isinstance(a, Arc) and isinstance(b, Arc) and abs(turn_between(a, b)) <= SMOOTH

    starts = [i for i in range(n) if not continues(i)] or [0]
    result: list[tuple[int, ...]] = []
    for start, end in zip(starts, [*starts[1:], starts[0] + n]):
        run = tuple(i % n for i in range(start, end))
        result += [run] if len(run) >= SPAN or curves[run[0]].origin else [(i,) for i in run]
    return result


def _shifted(c: Curve, h: float) -> Curve | None:
    """進む向きの左へhだけ平行にずらした線。円弧の半径がなくなる場合はNone。"""
    if isinstance(c, Line):
        dx, dy = c.direction(0)
        return c.moved(-dy * h, dx * h)
    radius = c.radius - math.copysign(h, h * c.sweep)
    return Arc(c.center, radius, c.angle, c.sweep) if radius > SLIVER else None


# --- フィレットと面取り -----------------------------------------------------

# 角に入れる線と、角の手前・先で取り除く長さ
_Cut = tuple[Curve, float, float]


def corners(chain: Chain) -> list[int]:
    """角になっている頂点の番号。頂点iは、i番目の線の始点を指す。"""
    n = len(chain.curves)
    if n < 2:
        return []
    return [
        i
        for i in range(0 if chain.closed else 1, n)
        if SMOOTH < abs(turn_between(chain.curves[i - 1], chain.curves[i])) < math.pi - SMOOTH
    ]


def fillet(chain: Chain, vertices: Collection[int], radius: float) -> Chain:
    """指定した角を、両側の線に接する円弧で丸める。"""
    return _cut_corners(chain, vertices, lambda before, after: _fillet(before, after, radius))


def chamfer(chain: Chain, vertices: Collection[int], size: float) -> Chain:
    """指定した角を、両側の線に沿って角からsizeの位置どうしを結ぶ直線で落とす。"""

    def cut(before: Sequence[Curve], after: Sequence[Curve]) -> _Cut:
        ends = []
        for run in (before, after):
            chain = Chain(tuple(run))
            if chain.length < size - SLIVER:
                raise _too_large()
            i = chain.index_at(size)
            ends.append(chain.curves[i].point((size - chain.offsets[i]) / chain.curves[i].length))
        return Line(*ends), size, size

    return _cut_corners(chain, vertices, cut)


def _too_large() -> EditError:
    return EditError("寸法が大きすぎて、この角には入りません")


def _cut_corners(
    chain: Chain,
    vertices: Collection[int],
    cut: Callable[[Sequence[Curve], Sequence[Curve]], _Cut],
) -> Chain:
    """角を切り取り、cutが返す線を入れる。

    cutには、角からなめらかに続く線を、角から離れる向きと順で渡す（手前側、先の側）。
    """
    total = chain.length
    cuts = []
    for i in sorted(vertices):
        added, back, ahead = cut(*_runs(chain, i))
        cuts.append((chain.offsets[i], added, back, ahead))
    if not cuts:
        return chain
    result: list[Curve] = []

    def keep(s0: float, s1: float) -> None:
        if s1 - s0 < -SLIVER:
            raise _too_large()
        if s1 - s0 > SLIVER:
            result.extend(chain.sub(s0, s1).curves)

    if not chain.closed:
        keep(0.0, cuts[0][0] - cuts[0][2])
    for n, (s, added, _, ahead) in enumerate(cuts):
        result.append(added)
        if n + 1 < len(cuts):
            keep(s + ahead, cuts[n + 1][0] - cuts[n + 1][2])
        else:
            keep(s + ahead, total + cuts[0][0] - cuts[0][2] if chain.closed else total)
    return Chain(tuple(result), chain.closed).simplified()


def _runs(chain: Chain, vertex: int) -> tuple[list[Curve], list[Curve]]:
    """頂点から両側へ、次の角までなめらかに続く線。どちらも頂点から離れる向きにする。"""
    curves, n = chain.curves, len(chain.curves)
    before = [curves[vertex - 1].reversed()]
    after = [curves[vertex]]
    for run, step, reverse in ((before, -1, True), (after, 1, False)):
        i = vertex - 1 if reverse else vertex
        while len(run) < n:
            i += step
            if not chain.closed and not 0 <= i < n:
                break
            c = curves[i % n].reversed() if reverse else curves[i % n]
            if abs(turn_between(run[-1], c)) > SMOOTH:
                break
            run.append(c)
    return before, after


def _fillet(before: Sequence[Curve], after: Sequence[Curve], radius: float) -> _Cut:
    turn = turn_between(before[0].reversed(), after[0])
    # 円弧の中心は、曲がる側へ半径だけずらした2本の線の交点になる
    h = math.copysign(radius, turn)
    # (線, ずらした線, 角からの長さ, 角からそこまでに進行方向が変わる量)
    sides: list[list[tuple[Curve, Curve | None, float, float]]] = []
    for run, sign in ((before, -1), (after, 1)):
        side, length, bend = [], 0.0, 0.0
        for c in run:
            side.append((c, _shifted(c, h * sign), length, bend))
            length += c.length
            bend += c.sweep * sign if isinstance(c, Arc) else 0
        sides.append(side)
    best: tuple[float, _Cut] | None = None
    for a, side_a, la, bend_a in sides[0]:
        for b, side_b, lb, bend_b in sides[1]:
            if best and la + lb >= best[0]:
                break
            for center in carrier_intersections(side_a, side_b) if side_a and side_b else ():
                ta, tb = _foot(a, center), _foot(b, center)
                if not all(-SLIVER / c.length <= t <= 1 + SLIVER / c.length for c, t in ((a, ta), (b, tb))):
                    continue
                # 進む向きが変わる量は、取り除いた線と角で曲がっていた量に等しい
                sweep = turn + bend_a + bend_b
                sweep -= a.sweep * ta if isinstance(a, Arc) else 0
                sweep += b.sweep * tb if isinstance(b, Arc) else 0
                if not 0 < sweep / h * radius < math.tau:
                    continue
                pa, pb = a.point(ta), b.point(tb)
                arc = Arc(center, radius, math.atan2(pa[1] - center[1], pa[0] - center[0]), sweep)
                back, ahead = la + ta * a.length, lb + tb * b.length
                if dist(arc.p1, pb) <= SLIVER and (best is None or back + ahead < best[0]):
                    best = back + ahead, (arc, back, ahead)
    if best is None:
        raise _too_large()
    return best[1]


def _foot(c: Curve, p: Point) -> float:
    """pから下ろした垂線の足の媒介変数。円弧の始点のわずかに手前なら、負の値で返す。"""
    t = c.carrier_param(p)
    if isinstance(c, Arc):
        lap = math.tau / abs(c.sweep)
        if t > lap - SLIVER / c.length:
            t -= lap
    return t


# --- オフセット ------------------------------------------------------------


def offset_face(loops: Sequence[Chain], distance: float) -> tuple[Region, ...]:
    """面の縁を、distanceだけ外へ広げる。負なら内へ狭め、消えてしまえば空になる。

    縁に沿った幅distanceの帯を作り、元の面に足すか、元の面から引く。
    """
    regions = combine([loops], "union").regions
    face = [loop.chain for region in regions for loop in region]
    bands = []
    for chain in face:  # 輪郭は、面を左に見る向きにそろっている
        parts, _ = _bands(chain, -distance, True)
        bands += parts
    result = combine([face, *bands], "union" if distance > 0 else "subtract").regions
    # originは帯などの内部の番号なので、呼び出し元には渡さない
    return tuple(tuple(Loop(loop.chain) for loop in region) for region in result)


def offset_line(chain: Chain, h: float) -> list[Chain]:
    """開いた線を、左へhだけ平行にずらした線。元の線からの距離がh未満になる部分は除く。"""
    parts, edge = _bands(chain, h, True)
    others, _ = _bands(chain, -h, False)
    ends = [[Chain((Arc(p, abs(h), 0.0, math.tau),), True)] for p in (chain.p0, chain.p1)]
    result = outline([*parts, *others, *ends], edge)
    return [c.reversed() for c in result] if h > 0 else result


def side_of(chain: Chain, q: Point) -> int:
    """点qが線の左側なら1、右側なら-1。"""
    curves = chain.curves
    i = min(range(len(curves)), key=lambda i: curves[i].distance(q))
    t = curves[i].nearest_param(q)
    for k, at_joint in ((i, t <= 0), (i + 1, t >= 1)):
        # 角の外側では、どちらの線を基準にするかで左右が変わるため、曲がる向きで決める
        if at_joint and 0 < k < len(curves):
            turn = turn_between(curves[k - 1], curves[k])
            if abs(turn) > SMOOTH:
                return -1 if turn > 0 else 1
    (x, y), (dx, dy) = curves[i].point(t), curves[i].direction(t)
    return 1 if dx * (q[1] - y) - dy * (q[0] - x) >= 0 else -1


def _bands(chain: Chain, h: float, sharp: bool) -> tuple[list[list[Chain]], set[Curve]]:
    """線の左側（hが負なら右側）の幅|h|の帯と、その外側の縁になる線。"""
    parts: list[list[Chain]] = []
    edge: set[Curve] = set()
    for c in chain.curves:
        far = _shifted(c, h)
        back = far.reversed() if far else None
        if back:
            edge.add(back)
        if isinstance(c, Arc) and c.full:
            parts.append([Chain((x,), True) for x in (c, back) if x])
        elif back:
            sides = Line(c.p1, back.p0), Line(back.p1, c.p0)
            parts.append([Chain((c, sides[0], back, sides[1]), True)])
        else:  # 円弧の中心までで帯が終わる
            parts.append([Chain((c, Line(c.p1, c.center), Line(c.center, c.p0)), True)])
    curves = chain.curves
    for i in range(0 if chain.closed and len(curves) > 1 else 1, len(curves)):
        a, b = curves[i - 1], curves[i]
        turn = turn_between(a, b)
        # 帯と反対側へ曲がる角では、2本の帯の間にすき間ができる
        if turn * h < 0 and abs(turn * h) > SLIVER:
            tip = (_sharp_tip(a, b, h) if sharp else None) or _round_tip(a, b, h, turn)
            tip = [c for c in tip if c.length > SLIVER]
            if tip:
                edge.update(tip)
                piece = Line(b.p0, tip[0].p0), *tip, Line(tip[-1].p1, b.p0)
                parts.append([Chain(piece, True)])
    return parts, edge


def _round_tip(a: Curve, b: Curve, h: float, turn: float) -> tuple[Curve, ...]:
    dx, dy = a.direction(1)
    return (Arc(b.p0, abs(h), math.atan2(dx * h, -dy * h), turn),)


def _sharp_tip(a: Curve, b: Curve, h: float) -> tuple[Curve, ...] | None:
    """ずらした2本の線を、交わるまで延ばした部分。遠すぎるか、交わらなければNone。"""
    far_a, far_b = _shifted(a, h), _shifted(b, h)
    if far_a is None or far_b is None:
        return None
    back = far_b.reversed()
    options = []
    for x in carrier_intersections(far_a, far_b):
        ta, tb = far_a.carrier_param(x), back.carrier_param(x)
        reach = dist(b.p0, x)
        if ta > 1 and tb > 1 and reach <= MITER_LIMIT * abs(h):
            tip = far_a.sub(1, ta), back.sub(1, tb).reversed()
            if all(isinstance(c, Line) or abs(c.sweep) < math.pi / 2 for c in tip):
                options.append((reach, tip))
    return min(options, key=lambda o: o[0])[1] if options else None
