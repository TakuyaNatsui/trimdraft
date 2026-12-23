"""閉じた輪郭で囲まれた面の合成: 和、差、積、排他、切り出し。

1. すべての線を互いの交点で分割し、重なる線は1本にまとめる。
2. 線ごとに、左側と右側がどの図形の内側にあるかを調べる。
3. 結果の内側と外側の境になる線だけを残し、内側を左に見る向きにつないで輪郭に戻す。
"""

from __future__ import annotations

import math
from collections.abc import Callable, Collection, Iterable, Sequence
from dataclasses import dataclass, field

from .chain import SLIVER, Chain
from .curves import TOL, Arc, BBox, Curve, Line, Point, dist, overlaps
from .edit import EditError
from .intersect import touch_points

# この距離以内の端点は、同じ頂点とみなす [mm]。線どうしが接線に近い角度で交わると、わずかな
# 誤差で交点が大きくずれるため、輪郭がつながらなかった場合だけ、広げてやり直す
VERTEX_REACHES = (2 * SLIVER, 1e-4, 5e-4)


class _Tangled(EditError):
    """線がつながらず、輪郭を組み立てられない。"""

    def __init__(self) -> None:
        super().__init__("図形が複雑に接しているため、合成できませんでした")


# --- 内外の判定 -----------------------------------------------------------


def subtended(c: Curve, q: Point) -> float:
    """点qから見て、線cが始点から終点まで進む間に回る角度（反時計回りが正）。"""
    if isinstance(c, Arc) and c.full:
        inside = dist(q, c.center) < c.radius
        return math.copysign(math.tau, c.sweep) if inside else 0.0
    ax, ay = c.p0[0] - q[0], c.p0[1] - q[1]
    bx, by = c.p1[0] - q[0], c.p1[1] - q[1]
    angle = math.atan2(ax * by - ay * bx, ax * bx + ay * by)
    if isinstance(c, Arc) and dist(q, c.center) < c.radius:
        # 円の内側からは、円弧の進む向きに必ず回り続ける。半周未満の円弧では3/4周を超えない
        # ため、逆向きの小さな角度は誤差とみなす
        if angle * c.sweep < 0 and (abs(c.sweep) >= math.pi or abs(angle) > math.pi / 2):
            angle += math.copysign(math.tau, c.sweep)
    return angle


def contains(loops: Iterable[Chain], q: Point) -> bool:
    """点が面の内側にあるか。穴や自己交差は、囲む回数が奇数なら内側とみなす。"""
    total = sum(subtended(c, q) for loop in loops for c in loop.curves)
    return round(total / math.tau) % 2 == 1


def signed_area(loop: Chain) -> float:
    """輪郭が囲む面積。反時計回りなら正。"""
    total = 0.0
    for c in loop.curves:
        (x0, y0), (x1, y1) = c.p0, c.p1
        total += (x0 * y1 - x1 * y0) / 2
        if isinstance(c, Arc):
            total += c.radius**2 * (c.sweep - math.sin(c.sweep)) / 2
    return total


# --- 分割 ---------------------------------------------------------------


@dataclass
class _Edge:
    curve: Curve
    v0: int
    v1: int
    # 元になった線の番号と、向きが同じか
    owners: list[tuple[int, bool]] = field(default_factory=list)
    # 左側・右側を含む図形の集合（k番目の図形をkビット目で表す）
    left: int = 0
    right: int = 0


@dataclass(frozen=True)
class _Source:
    operand: int
    loop: int
    curve: Curve
    box: BBox


class _Vertices:
    """近い点を同じ頂点番号にまとめる。"""

    def __init__(self, reach: float) -> None:
        self._reach = reach
        self._cells: dict[tuple[int, int], list[tuple[Point, int]]] = {}
        self._count = 0

    def find(self, p: Point) -> int:
        size = 2 * self._reach
        cx, cy = math.floor(p[0] / size), math.floor(p[1] / size)
        for x in (cx - 1, cx, cx + 1):
            for y in (cy - 1, cy, cy + 1):
                for q, index in self._cells.get((x, y), ()):
                    if dist(p, q) <= self._reach:
                        return index
        self._cells.setdefault((cx, cy), []).append((p, self._count))
        self._count += 1
        return self._count - 1


def cut_curve(c: Curve, others: Iterable[Curve]) -> list[Curve]:
    """線を、ほかの線との交点・接点・重なりの端ですべて分割する。"""
    whole = Chain((c,), isinstance(c, Arc) and c.full)
    cuts = whole.distinct(whole.position(0, p) for b in others for p in touch_points(c, b))
    if not cuts:
        return [c]
    if whole.closed:
        cuts.append(cuts[0] + whole.length)
    else:
        cuts = [0.0, *cuts, whole.length]
    return [piece for a, b in zip(cuts, cuts[1:]) for piece in whole.sub(a, b).curves]


def _arrange(sources: Sequence[_Source], reach: float) -> list[_Edge]:
    """すべての線を互いに分割し、重複をまとめた線の一覧を作る。"""
    near: list[list[Curve]] = [[] for _ in sources]
    active: list[int] = []
    for i in sorted(range(len(sources)), key=lambda i: sources[i].box[0]):
        box = sources[i].box
        active = [j for j in active if sources[j].box[2] + SLIVER >= box[0]]
        for j in active:
            if overlaps(box, sources[j].box, SLIVER):
                near[i].append(sources[j].curve)
                near[j].append(sources[i].curve)
        active.append(i)

    vertices = _Vertices(reach)
    edges: dict[tuple[int, int], list[_Edge]] = {}
    for i, s in enumerate(sources):
        for c in cut_curve(s.curve, near[i]):
            v0, v1 = vertices.find(c.p0), vertices.find(c.p1)
            if v0 == v1 and c.length <= 2 * reach:
                continue
            group = edges.setdefault((min(v0, v1), max(v0, v1)), [])
            middle = c.point(0.5)
            for e in group:
                if dist(e.curve.point(0.5), middle) <= reach:
                    (ax, ay), (bx, by) = e.curve.direction(0.5), c.direction(0.5)
                    e.owners.append((i, ax * bx + ay * by > 0))
                    break
            else:
                group.append(_Edge(c, v0, v1, [(i, True)]))
    return [e for group in edges.values() for e in group]


def _classify(edges: Sequence[_Edge], sources: Sequence[_Source], reach: float) -> None:
    """各線の左右が、どの図形の内側にあるかを求める。"""
    members: dict[tuple[int, int], list[int]] = {}
    for i, s in enumerate(sources):
        members.setdefault((s.operand, s.loop), []).append(i)
    loops = []
    for (k, _), indexes in members.items():
        x0, y0, x1, y1 = zip(*(sources[i].box for i in indexes))
        loops.append((k, (min(x0), min(y0), max(x1), max(y1)), indexes))
    for e in edges:
        q = e.curve.point(0.5)
        here = (*q, *q)
        owners = dict(e.owners)
        for k, box, indexes in loops:
            if not overlaps(box, here, 2 * reach):  # 重複としてまとめた線の分だけ広げる
                continue
            left = right = 0.0
            for i in indexes:
                c = sources[i].curve
                if i in owners:
                    # 線の上の点では、左から近づいた場合と右から近づいた場合で1周分違う
                    half = c.sweep / 2 if isinstance(c, Arc) else 0.0
                    a, b = half + math.pi, half - math.pi
                    if not owners[i]:
                        a, b = b, a
                    left += a
                    right += b
                else:
                    angle = subtended(c, q)
                    left += angle
                    right += angle
            if round(left / math.tau) % 2:
                e.left ^= 1 << k
            if round(right / math.tau) % 2:
                e.right ^= 1 << k


# --- 輪郭の組み立て --------------------------------------------------------

_Half = tuple[int, bool]  # 線の番号と、元の向きにたどるか


def _trace(edges: Sequence[_Edge], inside: Callable[[int], bool]) -> list[list[_Half]]:
    """内側と外側の境になる線を、内側を左に見る向きの輪に組み立てる。"""
    halves: list[_Half] = []
    for i, e in enumerate(edges):
        left, right = inside(e.left), inside(e.right)
        if left != right:
            halves.append((i, left))

    def ends(h: _Half) -> tuple[int, int]:
        e = edges[h[0]]
        return (e.v0, e.v1) if h[1] else (e.v1, e.v0)

    at_vertex: dict[int, list[tuple[_Half, bool]]] = {}  # (線, 頂点から出ていくか)
    for h in halves:
        start, end = ends(h)
        at_vertex.setdefault(start, []).append((h, True))
        at_vertex.setdefault(end, []).append((h, False))

    following: dict[_Half, _Half] = {}
    for rays in at_vertex.values():
        away = []  # 頂点から離れる向きにそろえた線
        for (i, forward), leaving in rays:
            c = edges[i].curve
            away.append(c if forward == leaving else c.reversed())
        reach = min(_reach(c) for c in away)
        # 頂点のまわりに時計回りに並べると、入ってくる線の次が、同じ面の縁を続ける線になる
        order = sorted(range(len(rays)), key=lambda n: -_bearing(away[n], reach))
        waiting = [n for n in order if rays[n][1]]
        for position, n in enumerate(order):
            if rays[n][1]:
                continue
            cycle = order[position + 1 :] + order[: position + 1]
            target = next((m for m in cycle if m in waiting), None)
            if target is None:
                raise _Tangled
            waiting.remove(target)
            following[rays[n][0]] = rays[target][0]

    loops = []
    visited: set[_Half] = set()
    for h in halves:
        loop = []
        while h not in visited:
            visited.add(h)
            loop.append(h)
            h = following[h]
        if loop:
            loops += _separate(loop, lambda h: ends(h)[0])
    return loops


def _reach(c: Curve) -> float:
    """線をたどる間、始点からの直線距離が増え続ける範囲（線の半分まで）。"""
    if isinstance(c, Line):
        return c.length / 2
    return 2 * c.radius * math.sin(min(abs(c.sweep) / 2, math.pi) / 2)


def _bearing(c: Curve, reach: float) -> float:
    """始点からreachだけ離れた線上の点の方角。接している線どうしも、曲がり方の差で区別できる。"""
    x, y = c.p0
    if isinstance(c, Line):
        return math.atan2(c.p1[1] - y, c.p1[0] - x)
    turn = 2 * math.asin(min(1.0, reach / (2 * c.radius)))
    px, py = c.point(turn / abs(c.sweep))
    return math.atan2(py - y, px - x)


def _separate(loop: list[_Half], start: Callable[[_Half], int]) -> list[list[_Half]]:
    """同じ頂点を2回通る輪を、その頂点で別々の輪に分ける。"""
    result = []
    path: list[_Half] = []
    seen: dict[int, int] = {}
    for h in loop:
        v = start(h)
        if v in seen:
            result.append(path[seen[v] :])
            for passed in result[-1]:
                del seen[start(passed)]
            path = path[: len(path) - len(result[-1])]
        seen[v] = len(path)
        path.append(h)
    result.append(path)
    return result


# --- 合成 ---------------------------------------------------------------


@dataclass(frozen=True)
class Loop:
    chain: Chain
    # 合成しても変化しなかった場合に、元の (図形, 輪郭) の番号
    origin: tuple[int, int] | None = None


# 1つの面。最初が外周（反時計回り）、残りが穴（時計回り）
Region = tuple[Loop, ...]


@dataclass(frozen=True)
class Combined:
    regions: tuple[Region, ...]
    used: frozenset[int]  # 合成に関わった図形の番号。ほかは重なっておらず、結果に含めない

OPERATIONS = ("union", "subtract", "intersect", "exclude", "fragment")


def combine(operands: Sequence[Sequence[Chain]], operation: str) -> Combined:
    """面を合成する。operandsの各要素は、1つの図形の輪郭（外周と穴）。

    subtractは最初の図形から残りを引く。fragmentは重なり方が異なる部分ごとに切り分ける。
    図形が1つだけなら、自己交差をほどいて整える。重なる図形がなければEditError。
    """
    return _retry(lambda reach: _combine(operands, operation, reach))


def _combine(operands: Sequence[Sequence[Chain]], operation: str, reach: float) -> Combined:
    edges, sources = _analyze(operands, reach)
    used = _involved(edges, len(operands), operation)
    mask = sum(1 << k for k in used)
    tests: list[Callable[[int], bool]]
    if operation == "union":
        tests = [lambda bits: bits & mask != 0]
    elif operation == "subtract":
        tests = [lambda bits: bits & mask == 1]
    elif operation == "intersect":
        tests = [lambda bits: bits == mask]
    elif operation == "exclude":
        tests = [lambda bits: (bits & mask).bit_count() % 2 == 1]
    elif operation == "fragment":
        patterns = sorted({bits & mask for e in edges for bits in (e.left, e.right)} - {0})
        tests = [lambda bits, pattern=pattern: bits & mask == pattern for pattern in patterns]
    else:
        raise ValueError(operation)

    regions: list[Region] = []
    for inside in tests:
        loops = []
        for halves in _trace(edges, inside):
            chain = _chain_of(edges, halves, True)
            # 誤差でできた、ごく薄い輪郭は捨てる
            if abs(signed_area(chain)) > SLIVER * chain.length:
                loops.append(Loop(chain, _origin(halves, chain, edges, sources, operands)))
        regions += _group(loops)
    return Combined(tuple(regions), used)


def outline(operands: Sequence[Sequence[Chain]], wanted: Collection[Curve]) -> list[Chain]:
    """すべての面を合わせた輪郭のうち、wantedの線の上にある部分。"""
    return _retry(lambda reach: _outline(operands, wanted, reach))


def _outline(
    operands: Sequence[Sequence[Chain]], wanted: Collection[Curve], reach: float
) -> list[Chain]:
    edges, sources = _analyze(operands, reach)
    result = []
    for loop in _trace(edges, lambda bits: bits != 0):
        flags = [any(sources[n].curve in wanted for n, _ in edges[i].owners) for i, _ in loop]
        if all(flags):
            result.append(_chain_of(edges, loop, True))
            continue
        start = flags.index(False)
        run: list[_Half] = []
        for h, flag in zip(loop[start:] + loop[: start + 1], flags[start:] + flags[: start + 1]):
            if flag:
                run.append(h)
            elif run:
                result.append(_chain_of(edges, run, False))
                run = []
    return result


# --- 線で囲まれた面 --------------------------------------------------------


def faces(chains: Iterable[Chain]) -> list[Region]:
    """線で仕切られた、有限の面をすべて求める。行き止まりの線は無視する。"""
    sources = [_Source(0, n, c, c.bbox) for n, chain in enumerate(chains) for c in chain.curves]
    edges = _arrange(sources, VERTEX_REACHES[0])
    rays: dict[int, list[_Half]] = {}  # 頂点から出ていく線
    for i, e in enumerate(edges):
        rays.setdefault(e.v0, []).append((i, True))
        rays.setdefault(e.v1, []).append((i, False))

    following: dict[_Half, _Half] = {}
    for leaving in rays.values():
        away = [edges[i].curve if f else edges[i].curve.reversed() for i, f in leaving]
        reach = min(_reach(c) for c in away)
        order = sorted(range(len(leaving)), key=lambda n: -_bearing(away[n], reach))
        # 入ってきた線から時計回りに見て次の線へ進むと、左側の面を一周する
        for n, after in zip(order, [*order[1:], order[0]]):
            i, forward = leaving[n]
            following[i, not forward] = leaving[after]

    loops = []
    visited: set[_Half] = set()
    for start in following:
        path, h = [], start
        while h not in visited:
            visited.add(h)
            path.append(h)
            h = following[h]
        if not path:
            continue
        for part in _separate(path, lambda h: edges[h[0]].v0 if h[1] else edges[h[0]].v1):
            chain = _chain_of(edges, part, True)
            # 行き止まりの線は、往復して面積のない輪になるので、ここで除かれる
            if abs(signed_area(chain)) > SLIVER * chain.length:
                loops.append(Loop(chain))
    return _group(loops, False)


def _retry[T](solve: Callable[[float], T]) -> T:
    for reach in VERTEX_REACHES[:-1]:
        try:
            return solve(reach)
        except _Tangled:
            pass
    return solve(VERTEX_REACHES[-1])


def _analyze(
    operands: Sequence[Sequence[Chain]], reach: float
) -> tuple[list[_Edge], list[_Source]]:
    sources = [
        _Source(k, n, c, c.bbox)
        for k, loops in enumerate(operands)
        for n, loop in enumerate(loops)
        for c in loop.curves
    ]
    edges = _arrange(sources, reach)
    _classify(edges, sources, reach)
    return edges, sources


def _involved(edges: Sequence[_Edge], count: int, operation: str) -> frozenset[int]:
    """ほかの図形と重なり、合成の対象になる図形の番号。"""
    if count == 1 or operation == "intersect":
        return frozenset(range(count))
    if operation in ("union", "exclude"):  # 辺を共有するだけでも1つにつながる
        groups = {e.left | e.right for e in edges}
    else:
        groups = {bits for e in edges for bits in (e.left, e.right)}
    if operation == "subtract":
        groups = {bits for bits in groups if bits & 1}
    bits = 0
    for group in groups:
        if group.bit_count() > 1:
            bits |= group
    if not bits:
        raise EditError("重なる部分がありません")
    return frozenset(k for k in range(count) if bits >> k & 1)


def _chain_of(edges: Sequence[_Edge], halves: Iterable[_Half], closed: bool) -> Chain:
    curves = [edges[i].curve if forward else edges[i].curve.reversed() for i, forward in halves]
    for j in range(0 if closed else 1, len(curves)):
        a, b = curves[j - 1], curves[j]
        # 同じ頂点とみなした端点のずれを、線分の端を動かしてなくす
        if dist(a.p1, b.p0) > TOL:
            if isinstance(a, Line):
                curves[j - 1] = Line(a.p0, b.p0)
            elif isinstance(b, Line):
                curves[j] = Line(a.p1, b.p1)
    return Chain(tuple(curves), closed).simplified()


def _origin(halves, chain, edges, sources, operands) -> tuple[int, int] | None:
    """輪郭が、元の図形の輪郭の1つと完全に一致していれば、その番号。"""
    common: set[tuple[int, int]] | None = None
    for i, _ in halves:
        owners = {(sources[n].operand, sources[n].loop) for n, _ in edges[i].owners}
        common = owners if common is None else common & owners
    for k, n in sorted(common or ()):
        if abs(operands[k][n].length - chain.length) <= SLIVER:
            return k, n
    return None


def _group(loops: Sequence[Loop], strict: bool = True) -> list[Region]:
    """穴を、それを囲む最も小さい外周に割り当てる。

    囲む外周がない穴は、strictなら誤りとし、そうでなければ捨てる。
    """
    areas = [signed_area(loop.chain) for loop in loops]
    boxes = [_box(loop.chain) for loop in loops]
    outers = sorted((n for n, area in enumerate(areas) if area > 0), key=lambda n: areas[n])
    holes: dict[int, list[Loop]] = {n: [] for n in outers}
    for loop, area, box in zip(loops, areas, boxes):
        if area > 0:
            continue
        for n in outers:  # 小さい順に調べ、最初に見つかったものに割り当てる
            # 穴は外周より必ず小さい。同じ輪郭を裏返したものも、ここで除かれる
            if areas[n] <= -area * (1 + 1e-9) or not _covers(boxes[n], box):
                continue
            if _surrounds(loops[n].chain, loop.chain):
                holes[n].append(loop)
                break
        else:
            if strict:
                raise _Tangled
    return [(loop, *holes[n]) for n, loop in enumerate(loops) if n in holes]


def _box(chain: Chain) -> BBox:
    x0, y0, x1, y1 = zip(*(c.bbox for c in chain.curves))
    return min(x0), min(y0), max(x1), max(y1)


def _covers(outer: BBox, inner: BBox) -> bool:
    return (
        outer[0] - SLIVER <= inner[0]
        and outer[1] - SLIVER <= inner[1]
        and outer[2] + SLIVER >= inner[2]
        and outer[3] + SLIVER >= inner[3]
    )


def _surrounds(outer: Chain, hole: Chain) -> bool:
    """holeがouterの内側にあるか。2つの輪郭は、点で接することはあっても交わらない。"""
    points = (c.point(t) for t in (0.5, 0.2, 0.7) for c in hole.curves)
    q = next((q for q in points if min(c.distance(q) for c in outer.curves) > SLIVER), None)
    return q is not None and contains([outer], q)
