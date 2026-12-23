"""なめらかな曲線、回転・反転、線で囲まれた面。"""

import math
import random
import unittest

from tests.test_region import circle, polygon, rect
from trimdraft.geometry import (
    Arc,
    Chain,
    Line,
    Motion,
    bezier,
    contains,
    corners,
    dist,
    ellipse_arc,
    faces,
    fillet,
    pieces,
    signed_area,
    smooth_through,
)
from trimdraft.geometry.finish import turn_between
from trimdraft.geometry.smooth import biarc, tolerance


def ellipse(rx, ry, center=(0, 0)):
    return Chain(tuple(ellipse_arc(center, rx, ry, 0, math.tau)), True)


def line(*points):
    return Chain(tuple(Line(a, b) for a, b in zip(points, points[1:])))


class CurveTest(unittest.TestCase):
    def check_smooth(self, curves, closed=False):
        joints = list(zip(curves, curves[1:])) + ([(curves[-1], curves[0])] if closed else [])
        for a, b in joints:
            self.assertLess(dist(a.p1, b.p0), 1e-9)
            self.assertLess(abs(turn_between(a, b)), 1e-6)

    def test_ellipse(self):
        for rx, ry in ((50, 25), (10, 9.9), (100, 2), (3, 8), (0.5, 0.3), (4000, 1000)):
            with self.subTest((rx, ry)):
                chain = ellipse(rx, ry)
                self.check_smooth(chain.curves, True)
                for c in chain.curves:
                    for t in (0, 0.3, 0.5, 0.8):
                        x, y = c.point(t)
                        # 陰関数の値を勾配で割ると、楕円までの距離になる
                        f = (x / rx) ** 2 + (y / ry) ** 2 - 1
                        slope = 2 * math.hypot(x / rx**2, y / ry**2)
                        self.assertLess(abs(f / slope), 1.5 * tolerance(max(rx, ry)))
                for p in ((rx, 0), (0, ry), (-rx, 0), (0, -ry)):
                    self.assertLess(min(dist(c.p0, p) for c in chain.curves), 1e-9 * max(rx, ry))

    def test_equal_radii_give_one_arc(self):
        self.assertEqual(ellipse_arc((1, 2), 5, 5, 0, 3), [Arc((1, 2), 5, 0, 3)])

    def test_clockwise_is_reverse(self):
        ahead = Chain(tuple(ellipse_arc((0, 0), 20, 10, 0.3, 2.5)))
        back = Chain(tuple(ellipse_arc((0, 0), 20, 10, 2.5, 0.3)))
        self.assertAlmostEqual(ahead.length, back.length, 6)
        self.assertLess(dist(ahead.p0, back.p1) + dist(ahead.p1, back.p0), 1e-9)

    def test_biarc_ends(self):
        rng = random.Random(3)
        for _ in range(300):
            p0, p1 = ((rng.uniform(-9, 9), rng.uniform(-9, 9)) for _ in range(2))
            a, b = rng.uniform(0, math.tau), rng.uniform(0, math.tau)
            if rng.random() < 0.2:
                b = a + rng.choice((0, math.pi))
            d0, d1 = (math.cos(a), math.sin(a)), (math.cos(b), math.sin(b))
            curves = biarc(p0, d0, p1, d1)
            self.assertLess(dist(curves[0].p0, p0) + dist(curves[-1].p1, p1), 1e-6)
            self.assertLess(dist(curves[0].direction(0), d0), 1e-5)
            self.assertLess(dist(curves[-1].direction(1), d1), 1e-5)
            self.check_smooth(curves)

    def test_biarc_special_directions(self):
        # 真横にある点へ同じ向きで着くときは、半円2つのS字になる
        a, b = biarc((0, 0), (0, 1), (8, 0), (0, 1))
        self.assertAlmostEqual(a.radius, 2)
        self.assertAlmostEqual(b.radius, 2)
        self.assertAlmostEqual(abs(a.sweep), math.pi)
        self.assertEqual(biarc((0, 0), (1, 0), (0, 0), (1, 0)), [])
        # 向きがわずかに違うだけのときも、後ろへ戻るときも、遠くまで大回りしない
        turn = math.pi / 2 + 1e-6
        for ends in (
            ((0, 0), (math.cos(turn), math.sin(turn)), (8, 0), (0, 1)),
            ((0, 0), (-1, 0), (8, 0), (-1, 0)),
            ((0, 0), (-1, 0), (8, 0), (-math.cos(1e-6), math.sin(1e-6))),
        ):
            for c in biarc(*ends):
                self.assertLess(max(map(abs, c.bbox)), 9)

    def test_bezier(self):
        curves = bezier((0, 0), (0, 30), (40, 30), (40, 0))
        self.check_smooth(curves)
        self.assertAlmostEqual(max(c.bbox[3] for c in curves), 22.5, 2)

    def test_smooth_through(self):
        points = [(0, 0), (10, 10), (25, 0), (30, 20)]
        for closed in (False, True):
            curves = smooth_through(points, closed)
            self.check_smooth(curves, closed)
            for p in points:
                self.assertLess(min(min(dist(c.p0, p), dist(c.p1, p)) for c in curves), 1e-9)

    def test_smooth_through_points_on_circle(self):
        points = [(10 * math.cos(a), 10 * math.sin(a)) for a in (0, 1, 2.5, 4)]
        chain = Chain(tuple(smooth_through(points, True)), True).simplified()
        (c,) = chain.curves
        self.assertAlmostEqual(c.radius, 10)
        self.assertTrue(c.full)

    def test_smooth_through_three_points_is_one_arc(self):
        points = [(10 * math.cos(a), 10 * math.sin(a)) for a in (0, 1, 2.5)]
        (c,) = Chain(tuple(smooth_through(points))).simplified().curves
        self.assertAlmostEqual(c.radius, 10)
        self.assertAlmostEqual(c.sweep, 2.5)

    def test_smooth_through_turning_back(self):
        self.check_smooth(smooth_through([(0, 0), (10, 0), (0, 0), (10, 0)]))

    def test_smooth_through_stays_near_points(self):
        """鋭く折り返しても、曲線は点の広がりから大きくはみ出さない。"""
        rng = random.Random(2)
        for n in range(1500):
            step = (0, 1, 5)[n % 3]
            points = []
            while len(points) < 3 + n % 4:
                p = rng.uniform(0, 40), rng.uniform(0, 40)
                if step:
                    p = round(p[0] / step) * step, round(p[1] / step) * step
                if all(dist(p, q) > 0.5 for q in points[-1:] + points[:1]):
                    points.append(p)
            closed = n % 2 == 0
            curves = smooth_through(points, closed)
            self.check_smooth(curves, closed)
            around = [*points, points[0]] if closed else points
            reach = max(dist(p, q) for p, q in zip(around, around[1:]))
            for c in curves:
                x0, y0, x1, y1 = c.bbox
                self.assertGreater(min(x0, y0), -1.5 * reach)
                self.assertLess(max(x1, y1), 40 + 1.5 * reach)

    def test_pieces(self):
        half = Chain((*ellipse_arc((0, 0), 50, 30, 0, math.pi), Line((-50, 0), (50, 0))), True)
        curve, base = pieces(half)
        self.assertEqual((len(curve), len(base)), (len(half.curves) - 1, 1))
        self.assertEqual([len(p) for p in pieces(ellipse(5, 3))], [len(ellipse(5, 3).curves)])
        # 始点をずらしても、曲線は1本にまとまる
        moved = Chain((*half.curves[9:], *half.curves[:9]), True)
        self.assertEqual(sorted(len(p) for p in pieces(moved)), [1, len(curve)])
        # 開いた線では、両端の向きがそろっていても、始点と終点をまたがない
        self.assertEqual(len(pieces(Chain(moved.curves))), 3)
        # 数本の円弧がつながっただけの線は、1本ずつ編集できるようにする
        self.assertEqual(len(pieces(Chain(half.curves[:4]))), 4)
        self.assertEqual(pieces(rect(0, 0, 5, 5)), [(0,), (1,), (2,), (3,)])
        self.assertEqual(pieces(circle(0, 0, 5)), [(0,)])

    def test_fillet_runs_along_curve(self):
        """角に接する円弧が短くても、その先の円弧まで使って丸められる。"""
        half = Chain((*ellipse_arc((0, 0), 50, 30, 0, math.pi), Line((-50, 0), (50, 0))), True)
        for radius in (0.5, 5, 14):
            rounded = fillet(half, corners(half), radius)
            self.assertEqual(corners(rounded), [])
            self.assertLess(signed_area(rounded), signed_area(half))
            self.assertEqual(sum(abs(getattr(c, "radius", 0) - radius) < 1e-9 for c in rounded.curves), 2)


class MotionTest(unittest.TestCase):
    def test_points(self):
        self.assertEqual(Motion.about((1, 1), math.pi / 2)((3, 1)), (1, 3))
        self.assertEqual(Motion.about((1, 1), 0, True)((3, 2)), (-1, 2))
        self.assertEqual(Motion.about((1, 1), math.pi, True)((3, 2)), (3, 0))

    def test_curves_and_inverse(self):
        rng = random.Random(1)
        for _ in range(100):
            m = Motion.about((rng.uniform(-9, 9), 3), rng.uniform(-4, 4), rng.random() < 0.5)
            arc = Arc((rng.uniform(-9, 9), 1), 4, rng.uniform(-9, 9), rng.uniform(-6, 6))
            for c in (arc, Line((1, 2), (5, -3))):
                moved = c.transformed(m)
                for t in (0, 0.3, 1):
                    self.assertLess(dist(moved.point(t), m(c.point(t))), 1e-9)
                    self.assertLess(dist(m.inverse(m(c.point(t))), c.point(t)), 1e-9)


class FacesTest(unittest.TestCase):
    def areas(self, *chains):
        return sorted(
            round(sum(signed_area(loop.chain) for loop in region), 6) for region in faces(chains)
        )

    def test_separate_lines(self):
        lines = [line((0, 0), (10, 0)), line((10, 0), (10, 10)), line((10, 10), (0, 0))]
        self.assertEqual(self.areas(*lines), [50])
        self.assertEqual(self.areas(*lines[:2]), [])
        self.assertEqual(self.areas(), [])

    def test_crossing_lines_with_loose_ends(self):
        grid = [line((-1, y), (21, y)) for y in (0, 10)] + [line((x, -1), (x, 11)) for x in (0, 5, 20)]
        self.assertEqual(self.areas(*grid), [50, 150])

    def test_nested_and_separate_outlines(self):
        disc = math.pi * 9
        shapes = rect(0, 0, 20, 20), circle(10, 10, 3), rect(50, 0, 55, 5)
        self.assertEqual(self.areas(*shapes), sorted(round(a, 6) for a in (25, disc, 400 - disc)))

    def test_shape_in_notch_is_not_hole(self):
        corner = polygon((0, 0), (20, 0), (20, 5), (5, 5), (5, 20), (0, 20))
        self.assertEqual(self.areas(corner, rect(10, 10, 15, 15)), [25, 175])

    def test_circle_split_by_chord(self):
        half = math.pi * 50
        self.assertEqual(self.areas(circle(0, 0, 10), line((-12, 0), (12, 0))), [round(half, 6)] * 2)

    def test_bridge_between_loops_is_ignored(self):
        shapes = rect(0, 0, 20, 20), rect(5, 5, 10, 10), line((10, 7), (20, 7))
        self.assertEqual(self.areas(*shapes), [25, 375])

    def test_faces_cover_union(self):
        """乱数で置いた線の面は重ならず、どの点も高々1つの面に入る。"""
        rng = random.Random(5)
        for _ in range(20):
            chains = [line(*((rng.uniform(0, 50), rng.uniform(0, 50)) for _ in range(2))) for _ in range(8)]
            chains += [circle(rng.uniform(10, 40), rng.uniform(10, 40), rng.uniform(5, 20)) for _ in range(2)]
            chains.append(polygon(*((rng.uniform(0, 50), rng.uniform(0, 50)) for _ in range(3))))
            found = [[loop.chain for loop in region] for region in faces(chains)]
            for _ in range(60):
                q = rng.uniform(0, 50), rng.uniform(0, 50)
                count = sum(contains(loops, q) for loops in found)
                inside = any(contains([c], q) for c in chains if c.closed)
                self.assertLessEqual(count, 1)
                self.assertGreaterEqual(count, inside)


if __name__ == "__main__":
    unittest.main()
