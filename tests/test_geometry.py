import math
import random
import unittest

from trimdraft.geometry import TOL, Arc, Line, dist, intersections


def circle(x, y, r):
    return Arc((x, y), r, 0.0, math.tau)


class GeometryCase(unittest.TestCase):
    def assertPoints(self, actual, expected, delta=1e-6):
        """順序を問わず、同じ点の集まりであること。"""
        self.assertEqual(len(actual), len(expected), actual)
        for e in expected:
            self.assertTrue(any(dist(a, e) <= delta for a in actual), f"{e} が {actual} にない")


class CurveTest(GeometryCase):
    def test_line_distance_beyond_ends(self):
        line = Line((0, 0), (10, 0))
        self.assertAlmostEqual(line.distance((5, 3)), 3)
        self.assertAlmostEqual(line.distance((13, 4)), 5)

    def test_arc_distance_outside_sweep_uses_ends(self):
        arc = Arc((0, 0), 10, 0, math.pi / 2)
        self.assertAlmostEqual(arc.distance((3, 4)), 5)
        self.assertAlmostEqual(arc.distance((0, -10)), math.hypot(10, 10))

    def test_arc_bbox_includes_only_quadrants_on_arc(self):
        box = Arc((0, 0), 10, math.radians(45), math.radians(90)).bbox
        s = 10 * math.sqrt(0.5)
        for actual, expected in zip(box, (-s, s, s, 10)):
            self.assertAlmostEqual(actual, expected)

    def test_arc_bbox_is_same_when_reversed(self):
        a = Arc((1, 2), 5, 0.3, 4.0)
        b = Arc((1, 2), 5, 4.3, -4.0)
        for x, y in zip(a.bbox, b.bbox):
            self.assertAlmostEqual(x, y)

    def test_arc_through_passes_three_points(self):
        rng = random.Random(1)
        for _ in range(500):
            p0, p1, via = ((rng.uniform(-50, 50), rng.uniform(-50, 50)) for _ in range(3))
            arc = Arc.through(p0, p1, via)
            self.assertLess(dist(arc.p0, p0), 1e-6)
            self.assertLess(dist(arc.p1, p1), 1e-6)
            self.assertLess(arc.distance(via), 1e-6)

    def test_arc_through_collinear_points(self):
        self.assertIsNone(Arc.through((0, 0), (10, 0), (5, 0)))
        self.assertIsNone(Arc.through((0, 0), (0, 0), (5, 0)))


class IntersectionTest(GeometryCase):
    def test_line_line(self):
        self.assertPoints(intersections(Line((0, 0), (10, 10)), Line((0, 10), (10, 0))), [(5, 5)])
        self.assertPoints(intersections(Line((0, 0), (4, 4)), Line((0, 10), (10, 0))), [])

    def test_line_line_touching_at_end(self):
        self.assertPoints(intersections(Line((0, 0), (10, 0)), Line((5, 0), (5, 5))), [(5, 0)])

    def test_parallel_or_overlapping_lines(self):
        a = Line((0, 0), (10, 0))
        self.assertPoints(intersections(a, Line((0, 1), (10, 1))), [])
        self.assertPoints(intersections(a, Line((5, 0), (15, 0))), [])

    def test_line_circle(self):
        c = circle(0, 0, 5)
        self.assertPoints(intersections(Line((-10, 3), (10, 3)), c), [(-4, 3), (4, 3)])
        self.assertPoints(intersections(Line((0, 0), (10, 0)), c), [(5, 0)])
        self.assertPoints(intersections(Line((-1, 0), (1, 0)), c), [])

    def test_line_tangent_to_circle_gives_one_point(self):
        for error in (0, TOL / 2, -TOL / 2):
            points = intersections(Line((-10, 5 + error), (10, 5 + error)), circle(0, 0, 5))
            self.assertPoints(points, [(0, 5)])

    def test_line_arc_ignores_missing_part(self):
        upper = Arc((0, 0), 5, 0, math.pi)
        self.assertPoints(intersections(Line((3, -10), (3, 10)), upper), [(3, 4)])

    def test_circle_circle(self):
        self.assertPoints(intersections(circle(0, 0, 5), circle(6, 0, 5)), [(3, 4), (3, -4)])
        self.assertPoints(intersections(circle(0, 0, 5), circle(20, 0, 5)), [])
        self.assertPoints(intersections(circle(0, 0, 5), circle(1, 0, 2)), [])

    def test_circle_tangent(self):
        big = circle(0, 0, 5)
        for small, expected in ((circle(8, 0, 3), (5, 0)), (circle(2, 0, 3), (5, 0))):
            self.assertPoints(intersections(big, small), [expected])
            self.assertPoints(intersections(small, big), [expected])

    def test_same_circle_has_no_isolated_point(self):
        self.assertPoints(intersections(circle(0, 0, 5), circle(0, 0, 5)), [])

    def test_random_curves(self):
        """交点が両方の線上にあり、引数の順序で変わらず、数え漏れがないこと。"""
        rng = random.Random(2)

        def curve():
            x, y = rng.uniform(-20, 20), rng.uniform(-20, 20)
            if rng.random() < 0.5:
                return Line((x, y), (rng.uniform(-20, 20), rng.uniform(-20, 20)))
            return Arc((x, y), rng.uniform(1, 20), rng.uniform(-9, 9), rng.uniform(-6.2, 6.2))

        def side(c, p):
            """線の延長（無限直線・全円）のどちら側にあるか。"""
            if isinstance(c, Arc):
                return dist(p, c.center) - c.radius
            (x0, y0), (x1, y1) = c.p0, c.p1
            return (x1 - x0) * (p[1] - y0) - (y1 - y0) * (p[0] - x0)

        total = 0
        for _ in range(400):
            a, b = curve(), curve()
            found = intersections(a, b)
            self.assertPoints(intersections(b, a), found)
            for p in found:
                self.assertLess(a.distance(p), 1e-5)
                self.assertLess(b.distance(p), 1e-5)
            # aを細かくたどり、bの表裏が入れ替わる位置を別の方法で数える
            n, count = 4000, 0
            samples = [a.point(i / n) for i in range(n + 1)]
            for p, q in zip(samples, samples[1:]):
                if side(b, p) * side(b, q) < 0 and b.distance(p) <= dist(p, q):
                    count += 1
            # 接点や端点の近くでは数え方がずれるため、全体として一致することを見る
            total += abs(count - len(found))
        self.assertLessEqual(total, 4)


if __name__ == "__main__":
    unittest.main()
