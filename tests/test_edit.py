"""トリム・分割・延長・結合の計算。"""

import math
import random
import unittest

from trimdraft.geometry import (
    SLIVER,
    Arc,
    Chain,
    EditError,
    Line,
    corner,
    dist,
    extend,
    intersections,
    join,
    split,
    trim,
)


def line(x0, y0, x1, y1):
    return Chain((Line((x0, y0), (x1, y1)),))


def polyline(*points, closed=False):
    if closed:
        points = (*points, points[0])
    return Chain(tuple(Line(a, b) for a, b in zip(points, points[1:])), closed)


def rect(x0, y0, x1, y1):
    return polyline((x0, y0), (x1, y0), (x1, y1), (x0, y1), closed=True)


def circle(x, y, r):
    return Chain((Arc((x, y), r, 0.0, math.tau),), True)


def arc(x, y, r, start, end):
    """角度は度。startからendまで。"""
    return Chain((Arc((x, y), r, math.radians(start), math.radians(end - start)),))


class EditCase(unittest.TestCase):
    def assertPoint(self, actual, expected):
        self.assertLess(dist(actual, expected), 1e-6, f"{actual} != {expected}")

    def assertEnds(self, chain, *expected):
        """向きを問わず、両端が一致すること。"""
        self.assertFalse(chain.closed)
        ends = sorted(tuple(round(v, 5) + 0.0 for v in p) for p in (chain.p0, chain.p1))
        self.assertEqual(ends, sorted(tuple(round(v, 5) + 0.0 for v in p) for p in expected))

    def assertConnected(self, chain):
        pairs = list(zip(chain.curves, chain.curves[1:]))
        if chain.closed:
            pairs.append((chain.curves[-1], chain.curves[0]))
        for a, b in pairs:
            self.assertLess(dist(a.p1, b.p0), 1e-5)
        for c in chain.curves:
            self.assertGreater(c.length, SLIVER / 2)

    def trim_at(self, chain, p, others, corners=False):
        result = trim(chain, chain.locate(p), others, corners)
        for c in (result.removed, *result.rest):
            self.assertConnected(c)
        total = result.removed.length + sum(c.length for c in result.rest)
        self.assertAlmostEqual(total, chain.length, places=4)
        return result


class TrimTest(EditCase):
    def test_line_between_two_lines(self):
        fence = [line(3, -5, 3, 5), line(7, -5, 7, 5), line(1, 5, 1, 9)]
        r = self.trim_at(line(0, 0, 10, 0), (5, 0), fence)
        self.assertEnds(r.removed, (3, 0), (7, 0))
        self.assertEqual(len(r.rest), 2)
        self.assertEnds(r.rest[0], (0, 0), (3, 0))
        self.assertEnds(r.rest[1], (7, 0), (10, 0))

    def test_line_end(self):
        r = self.trim_at(line(0, 0, 10, 0), (9, 0), [line(3, -5, 3, 5), line(7, -5, 7, 5)])
        self.assertEnds(r.removed, (7, 0), (10, 0))
        self.assertEnds(r.rest[0], (0, 0), (7, 0))
        self.assertEqual(len(r.rest), 1)

    def test_nothing_crossing_removes_all(self):
        for c in (line(0, 0, 10, 0), circle(0, 0, 5), rect(0, 0, 10, 10)):
            r = self.trim_at(c, c.p0, [line(50, 0, 60, 0)])
            self.assertEqual(r.rest, ())

    def test_circle_by_line_across_seam(self):
        """円の始点（右端）をまたぐ側も、1本の円弧として扱えること。"""
        c, cutter = circle(0, 0, 5), [line(3, -10, 3, 10)]
        r = self.trim_at(c, (5, 0), cutter)
        self.assertEqual(len(r.removed.curves), 1)
        self.assertEnds(r.removed, (3, 4), (3, -4))
        self.assertEqual(len(r.rest[0].curves), 1)
        self.assertPoint(r.rest[0].curves[0].point(0.5), (-5, 0))
        r = self.trim_at(c, (-5, 0), cutter)
        self.assertEqual(len(r.rest[0].curves), 1)
        self.assertPoint(r.rest[0].curves[0].point(0.5), (5, 0))

    def test_line_by_tangent_circle(self):
        r = self.trim_at(line(-10, 0, 10, 0), (5, 0), [circle(0, 5, 5)])
        self.assertEnds(r.rest[0], (-10, 0), (0, 0))

    def test_circle_with_single_contact_is_removed_whole(self):
        r = self.trim_at(circle(0, 5, 5), (0, 10), [line(-10, 0, 10, 0)])
        self.assertEqual(r.rest, ())

    def test_circle_by_tangent_circles(self):
        r = self.trim_at(circle(0, 0, 5), (0, 5), [circle(8, 0, 3), circle(-2, 0, 3)])
        self.assertEnds(r.removed, (5, 0), (-5, 0))
        self.assertPoint(r.rest[0].curves[0].point(0.5), (0, -5))

    def test_overlapping_lines_cut_at_overlap_ends(self):
        r = self.trim_at(line(0, 0, 10, 0), (5, 0), [line(3, 0, 7, 0)])
        self.assertEnds(r.removed, (3, 0), (7, 0))
        r = self.trim_at(line(0, 0, 10, 0), (9, 0), [line(6, 0, 15, 0)])
        self.assertEnds(r.removed, (6, 0), (10, 0))

    def test_identical_line_removes_all(self):
        r = self.trim_at(line(0, 0, 10, 0), (5, 0), [line(10, 0, 0, 0)])
        self.assertEqual(r.rest, ())

    def test_overlapping_arcs(self):
        r = self.trim_at(arc(0, 0, 5, 0, 180), (0, 5), [arc(0, 0, 5, 60, 270)])
        self.assertEnds(r.removed, (2.5, 5 * math.sqrt(0.75)), (-5, 0))
        same = self.trim_at(arc(0, 0, 5, -30, 180), (0, 5), [circle(0, 0, 5)])
        self.assertEqual(same.rest, ())  # 全円の始点は切れ目にならない

    def test_rect_sharing_edge(self):
        r = self.trim_at(rect(0, 0, 10, 10), (10, 4), [rect(10, 2, 20, 8)])
        self.assertEnds(r.removed, (10, 2), (10, 8))
        self.assertEqual(len(r.rest[0].curves), 5)

    def test_line_touching_corner(self):
        r = self.trim_at(rect(0, 0, 10, 10), (5, 0), [line(-5, 5, 5, -5), line(10, 10, 15, 15)])
        self.assertEnds(r.removed, (0, 0), (10, 10))
        self.assertEqual(len(r.removed.curves), 2)

    def test_rect_goes_around_corner_unless_corners(self):
        square, c = rect(0, 0, 10, 10), [circle(10, 10, 4)]
        r = self.trim_at(square, (9, 10), c)
        self.assertEnds(r.removed, (6, 10), (10, 6))
        self.assertEqual(len(r.removed.curves), 2)
        r = self.trim_at(square, (9, 10), c, corners=True)
        self.assertEnds(r.removed, (6, 10), (10, 10))
        r = self.trim_at(square, (5, 0), [], corners=True)
        self.assertEnds(r.removed, (0, 0), (10, 0))

    def test_self_crossing_path(self):
        loop = polyline((0, 0), (10, 0), (10, 5), (5, 5), (5, -5))
        r = self.trim_at(loop, (10, 3), [])
        self.assertEnds(r.removed, (5, 0), (5, 0))
        self.assertEqual([round(c.length, 6) for c in r.rest], [5, 5])

    def test_path_with_smooth_joint_is_not_self_crossing(self):
        """接線でつながる線と円弧の継ぎ目は、切れ目にならない。"""
        slot = Chain(
            (
                Line((0, 0), (10, 0)),
                Arc((10, 5), 5, -math.pi / 2, math.pi),
                Line((10, 10), (0, 10)),
                Arc((0, 5), 5, math.pi / 2, math.pi),
            ),
            True,
        )
        self.assertEqual(self.trim_at(slot, (5, 0), []).rest, ())
        r = self.trim_at(slot, (15, 5), [line(5, -5, 5, 15)])
        self.assertEnds(r.removed, (5, 0), (5, 10))
        self.assertEqual(len(r.rest[0].curves), 3)

    def test_exactly_on_crossing_is_undecided(self):
        a = line(0, 0, 10, 0)
        self.assertIsNone(trim(a, 5.0, [line(5, -5, 5, 5)]))

    def test_cut_next_to_corner_leaves_no_sliver(self):
        r = self.trim_at(rect(0, 0, 10, 10), (5, 0), [line(1e-6, -5, 1e-6, 15), line(8, -5, 8, 5)])
        for c in (r.removed, *r.rest):
            self.assertTrue(all(k.length > 0.1 for k in c.curves))


class SplitTest(EditCase):
    def test_counts(self):
        cross = line(0, 0, 10, 0)
        self.assertEqual(len(split(cross, [line(3, -1, 3, 1), line(7, -1, 7, 1)])), 3)
        self.assertEqual(split(cross, []), [cross])
        self.assertEqual(split(cross, [line(10, 0, 10, 5)]), [cross])  # 端で接するだけ
        c = circle(0, 0, 5)
        self.assertEqual(len(split(c, [line(-9, 0, 9, 0), line(0, -9, 0, 9)])), 4)
        self.assertEqual(split(c, [line(5, -9, 5, 9)]), [c])  # 接点1つでは分かれない

    def test_self_crossing_path(self):
        loop = polyline((0, 0), (10, 0), (10, 5), (5, 5), (5, -5))
        self.assertEqual([round(c.length, 6) for c in split(loop, [])], [5, 20, 5])


class ExtendTest(EditCase):
    def test_line_to_nearest(self):
        targets = [line(20, -5, 20, 5), line(15, -5, 15, 5), line(-5, -5, -5, 5)]
        e = extend(line(0, 0, 10, 0), False, targets)
        self.assertEqual(e.result.curves, (Line((0, 0), (15, 0)),))
        self.assertEnds(e.added, (10, 0), (15, 0))
        e = extend(line(0, 0, 10, 0), True, targets)
        self.assertEqual(e.result.curves, (Line((-5, 0), (10, 0)),))

    def test_line_already_touching_goes_to_next(self):
        e = extend(line(0, 0, 10, 0), False, [line(10, -5, 10, 5), circle(20, 0, 3)])
        self.assertPoint(e.result.p1, (17, 0))

    def test_line_to_tangent_and_to_collinear_line(self):
        e = extend(line(0, 0, 10, 0), False, [circle(20, 5, 5)])
        self.assertPoint(e.result.p1, (20, 0))
        e = extend(line(0, 0, 10, 0), False, [line(30, 0, 25, 0)])
        self.assertPoint(e.result.p1, (25, 0))

    def test_no_target(self):
        self.assertIsNone(extend(line(0, 0, 10, 0), False, [line(20, 1, 20, 5)]))
        self.assertIsNone(extend(line(0, 0, 10, 0), False, []))

    def test_arc(self):
        a = arc(0, 0, 5, 0, 90)
        e = extend(a, False, [line(-9, 0, 0, 0)])
        self.assertEqual(len(e.result.curves), 1)
        self.assertAlmostEqual(e.result.curves[0].sweep, math.pi)
        e = extend(a, True, [line(-9, 0, 0, 0)])
        self.assertAlmostEqual(e.result.curves[0].sweep, 1.5 * math.pi)
        self.assertPoint(e.result.p0, (-5, 0))
        self.assertPoint(e.result.p1, (0, 5))

    def test_path_can_reach_itself(self):
        path = polyline((0, 0), (10, 0), (10, 5), (5, 5), (5, 3))
        self.assertPoint(extend(path, False, []).result.p1, (5, 0))


class CornerTest(EditCase):
    def corner_at(self, a, pa, b, pb):
        result = corner(a, a.locate(pa), b, b.locate(pb))
        self.assertConnected(result)
        return result

    def test_extends_both(self):
        r = self.corner_at(line(0, 0, 5, 0), (4, 0), line(10, 5, 10, 9), (10, 6))
        self.assertEnds(r, (0, 0), (10, 9))
        self.assertPoint(r.curves[0].p1, (10, 0))

    def test_crossing_lines_keep_clicked_side(self):
        a, b = line(0, 0, 10, 0), line(5, -5, 5, 5)
        self.assertEnds(self.corner_at(a, (1, 0), b, (5, 4)), (0, 0), (5, 5))
        self.assertEnds(self.corner_at(a, (9, 0), b, (5, 4)), (10, 0), (5, 5))
        self.assertEnds(self.corner_at(a, (9, 0), b, (5, -4)), (10, 0), (5, -5))

    def test_line_and_arc_use_near_intersection(self):
        r = self.corner_at(line(0, 3, 2, 3), (1, 3), arc(0, 0, 5, 60, 90), (1, 5))
        self.assertPoint(r.curves[0].p1, (4, 3))
        self.assertEnds(r, (0, 3), (0, 5))

    def test_arc_extends_from_nearer_end(self):
        r = self.corner_at(arc(0, 0, 5, 0, 90), (4, 3), line(3, -9, 3, -8), (3, -8))
        self.assertPoint(r.curves[0].p1, (3, -4))
        self.assertEnds(r, (0, 5), (3, -9))

    def test_collinear_lines_become_one(self):
        r = self.corner_at(line(0, 0, 3, 0), (1, 0), line(9, 0, 7, 0), (8, 0))
        self.assertEqual(len(r.curves), 1)
        self.assertEnds(r, (0, 0), (9, 0))

    def test_paths_keep_their_other_curves(self):
        a = polyline((0, 5), (0, 0), (4, 0))
        r = self.corner_at(a, (3, 0), polyline((10, 3), (10, 8), (20, 8)), (10, 4))
        self.assertEnds(r, (0, 5), (20, 8))
        self.assertEqual(len(r.curves), 4)

    def test_meeting_at_start_of_last_arc(self):
        """交点が円弧の始点とわずかにずれていても、始点として扱えること。"""
        start = -math.pi / 2 + 1e-9
        path = Chain((Line((0, 0), (10, 0)), Arc((10, 5), 5, start, math.pi)))
        r = self.corner_at(path, (15, 5), line(10, -8, 10, -2), (10, -5))
        self.assertEnds(r, (10, 10), (10, -8))
        self.assertEqual(len(r.curves), 2)

    def test_same_path_is_closed(self):
        path = polyline((3, 0), (0, 0), (0, 10), (10, 10), (10, 4))
        r = self.corner_at(path, (2, 0), path, (10, 5))
        self.assertTrue(r.closed)
        self.assertAlmostEqual(r.length, 40)

    def test_errors(self):
        a = line(0, 0, 10, 0)
        for b in (line(0, 5, 10, 5), circle(5, 0, 2), arc(5, 20, 3, 0, 90)):
            with self.assertRaises(EditError):
                corner(a, 1.0, b, 1.0)
        path = polyline((0, 0), (10, 0), (10, 10), (0, 10))
        with self.assertRaises(EditError):  # 途中の線は延ばせない
            corner(path, path.locate((10, 5)), line(20, 30, 30, 30), 1.0)
        with self.assertRaises(EditError):
            corner(path, 1.0, path, 1.0)


class JoinTest(EditCase):
    def join(self, *chains, gap=0.1):
        result = join(chains, gap)
        for item in result:
            self.assertConnected(item.chain)
        self.assertEqual(sorted(m for item in result for m in item.members), list(range(len(chains))))
        return result

    def test_scattered_lines_become_closed_path(self):
        (r,) = self.join(line(10, 0, 0, 0), line(10, 10, 0, 10), line(10, 0, 10, 10), line(0, 0, 0, 10))
        self.assertTrue(r.chain.closed)
        self.assertEqual(len(r.chain.curves), 4)

    def test_touching_ends_keep_exact_coordinates(self):
        (r,) = self.join(line(100, 60, 100, 90), arc(100, 110, 20, 270, 180))
        self.assertEqual(r.chain.curves[0], Line((100, 60), (100, 90)))

    def test_gap(self):
        a, b = line(0, 0, 9.95, 0), line(10, 0.05, 10, 10)
        (r,) = self.join(a, b)
        self.assertPoint(r.chain.curves[0].p1, (10, 0))  # 向きを変えずに交点まで延ばす
        self.assertEqual(len(self.join(a, b, gap=0.01)), 2)

    def test_gap_beside_arc_keeps_arc(self):
        a = arc(0, 0, 5, 0, 90)
        (r,) = self.join(line(5.05, -10, 5.05, 0), a)
        self.assertIn(a.curves[0].radius, [c.radius for c in r.chain.curves if isinstance(c, Arc)])
        self.assertEnds(r.chain, (5.05, -10), (0, 5))
        (r,) = self.join(a, arc(-0.05, 0, 5, 90, 180))
        self.assertEqual(len(r.chain.curves), 3)  # 円弧どうしは短い線で埋める

    def test_collinear_lines(self):
        for b in (line(5, 0, 15, 0), line(15, 0, 10, 0), line(3, 0, 4, 0), line(10.05, 0, 15, 0)):
            (r,) = self.join(line(0, 0, 10, 0), b)
            self.assertEqual(len(r.chain.curves), 1)
            self.assertEnds(r.chain, (0, 0), (max(10, b.p0[0], b.p1[0]), 0))
        self.assertEqual(len(self.join(line(0, 0, 10, 0), line(11, 0, 15, 0))), 2)

    def test_collinear_lines_in_any_order(self):
        pieces = [line(i, 2 * i, i + 1, 2 * i + 2) for i in range(6)]
        for seed in range(20):
            random.Random(seed).shuffle(pieces)
            (r,) = self.join(*pieces)
            self.assertEqual(len(r.chain.curves), 1)
            self.assertEnds(r.chain, (0, 0), (6, 12))

    def test_arcs_on_same_circle(self):
        (r,) = self.join(arc(0, 0, 5, 0, 90), arc(0, 0, 5, 200, 45))
        self.assertEqual(len(r.chain.curves), 1)
        self.assertAlmostEqual(abs(r.chain.curves[0].sweep), math.radians(200))
        self.assertEqual(len(self.join(arc(0, 0, 5, 0, 90), arc(0, 0, 5, 180, 270))), 2)

    def test_arcs_make_full_circle(self):
        for parts in (
            (arc(0, 0, 5, 0, 180), arc(0, 0, 5, 0, -180)),
            (arc(0, 0, 5, 10, 200), arc(0, 0, 5, 150, 300), arc(0, 0, 5, 290, 380)),
        ):
            (r,) = self.join(*parts)
            self.assertTrue(r.chain.closed)
            self.assertEqual(len(r.chain.curves), 1)
            self.assertTrue(r.chain.curves[0].full)

    def test_nearly_duplicate_lines_are_not_joined(self):
        a = line(0, 0, 10, 0)
        for b in (line(0, 0.05, 10, 0.05), line(10, 0.02, 0, 0.05)):
            self.assertEqual([item.chain for item in self.join(a, b)], [a, b])

    def test_two_curves_make_closed_path(self):
        (r,) = self.join(arc(0, 0, 5, 0, 180), line(-5, 0, 5, 0))
        self.assertTrue(r.chain.closed)
        self.assertEqual(len(r.chain.curves), 2)

    def test_branch_prefers_smooth_continuation(self):
        up, left, right = line(0, 0, 0, 10), line(-10, 1, 0, 0), line(0, 0, 10, 0)
        result = self.join(up, left, right)
        self.assertEqual([item.members for item in result], [(0,), (1, 2)])

    def test_closed_shapes_are_untouched(self):
        c, a = circle(0, 0, 5), line(5, 0, 10, 0)
        self.assertEqual([item.chain for item in self.join(c, a)], [c, a])

    def test_open_path_closes_itself(self):
        path = polyline((0, 0), (10, 0), (10, 10), (0, 0.05))
        (r,) = self.join(path)
        self.assertTrue(r.chain.closed)


class RandomTest(EditCase):
    """形を決め打ちせず、どんな図形でも成り立つはずの性質を確かめる。"""

    def setUp(self):
        self.rng = random.Random(7)

    def shape(self):
        rng = self.rng
        x, y = rng.uniform(-20, 20), rng.uniform(-20, 20)
        kind = rng.randrange(5)
        if kind == 0:
            return line(x, y, rng.uniform(-20, 20), rng.uniform(-20, 20))
        if kind == 1:
            return rect(x, y, x + rng.uniform(1, 20), y + rng.uniform(1, 20))
        if kind == 2:
            return circle(x, y, rng.uniform(1, 15))
        if kind == 3:
            start = rng.uniform(-180, 180)
            return arc(x, y, rng.uniform(1, 15), start, start + rng.choice((-1, 1)) * rng.uniform(5, 355))
        points = [(rng.uniform(-20, 20), rng.uniform(-20, 20)) for _ in range(rng.randint(3, 6))]
        return polyline(*points, closed=rng.random() < 0.5)

    def grid_shape(self):
        """整数座標だけを使い、重なり・接触・頂点の一致が多発する図形。"""
        rng = self.rng
        x, y = rng.randint(0, 6), rng.randint(0, 6)
        kind = rng.randrange(4)
        if kind == 0:
            return line(x, y, x + rng.randint(1, 4), y + rng.randint(-2, 2))
        if kind == 1:
            return rect(x, y, x + rng.randint(1, 4), y + rng.randint(1, 4))
        if kind == 2:
            return circle(x, y, rng.randint(1, 3))
        start = 90 * rng.randint(0, 3)
        return arc(x, y, rng.randint(1, 3), start, start + 90 * rng.choice((-3, -2, -1, 1, 2, 3)))

    def crosses_inside(self, piece, others):
        """pieceの途中（端を除く）を、ほかの線が横切っているか。"""
        for c in piece.curves:
            for other in others:
                for b in other.curves:
                    for p in intersections(c, b):
                        if min(dist(p, piece.p0), dist(p, piece.p1)) > 1e-3:
                            return True
        return False

    def test_trim(self):
        for make in (self.shape, self.grid_shape):
            for _ in range(1500):
                chain, others = make(), [make() for _ in range(self.rng.randint(0, 4))]
                at = self.rng.uniform(0, chain.length)
                r = trim(chain, at, others)
                if r is None:
                    continue
                p = chain.sub(0, at).p1 if at > 1e-3 else chain.p0
                self.assertLess(min(c.distance(p) for c in r.removed.curves), 1e-5)
                total = r.removed.length + sum(c.length for c in r.rest)
                self.assertAlmostEqual(total, chain.length, places=4)
                for c in (r.removed, *r.rest):
                    self.assertConnected(c)
                if r.rest:
                    self.assertFalse(self.crosses_inside(r.removed, others))
                    for q in (r.removed.p0, r.removed.p1):
                        on_other = any(c.distance(q) < 1e-5 for o in others for c in o.curves)
                        at_end = not chain.closed and min(dist(q, chain.p0), dist(q, chain.p1)) < 1e-5
                        on_self = sum(c.distance(q) < 1e-5 for c in chain.curves) >= 2
                        self.assertTrue(on_other or at_end or on_self)

    def test_reversed_chain_trims_same_part(self):
        for _ in range(500):
            chain, others = self.shape(), [self.shape() for _ in range(3)]
            at = self.rng.uniform(0, chain.length)
            a, b = trim(chain, at, others), trim(chain.reversed(), chain.length - at, others)
            self.assertAlmostEqual(a.removed.length, b.removed.length, places=5)
            self.assertEqual(len(a.rest), len(b.rest))

    def test_split_then_join_restores_shape(self):
        for make in (self.shape, self.grid_shape):
            for _ in range(1000):
                chain, others = make(), [make() for _ in range(self.rng.randint(1, 4))]
                pieces = split(chain, others)
                self.assertAlmostEqual(sum(c.length for c in pieces), chain.length, places=4)
                for c in pieces:
                    self.assertConnected(c)
                    if len(pieces) > 1:
                        self.assertFalse(self.crosses_inside(c, others))
                if len(split(chain, [])) > 1:
                    continue  # 自分自身と交わる線は、つなぎ方が1通りに決まらない
                self.rng.shuffle(pieces)
                pieces = [c.reversed() if self.rng.random() < 0.5 else c for c in pieces]
                (joined,) = join(pieces, 0.0)
                self.assertEqual(joined.chain.closed, chain.closed)
                self.assertEqual(len(joined.chain.curves), len(chain.curves))
                self.assertAlmostEqual(joined.chain.length, chain.length, places=4)

    def test_extend_reaches_boundary(self):
        reached = 0
        for _ in range(1500):
            chain, others = self.shape(), [self.shape() for _ in range(5)]
            if chain.closed:
                continue
            start = self.rng.random() < 0.5
            e = extend(chain, start, others)
            if e is None:
                continue
            reached += 1
            self.assertConnected(e.result)
            self.assertAlmostEqual(e.result.length, chain.length + e.added.length, places=4)
            tip, kept = (e.result.p0, chain.p1) if start else (e.result.p1, chain.p0)
            self.assertPoint(e.result.p1 if start else e.result.p0, kept)
            targets = [c for o in (*others, chain) for c in o.curves]
            self.assertLess(min(c.distance(tip) for c in targets), 1e-5)
            self.assertFalse(self.crosses_inside(e.added, others))
        self.assertGreater(reached, 300)


if __name__ == "__main__":
    unittest.main()
