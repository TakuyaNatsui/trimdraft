"""フィレット、面取り、オフセット。"""

import math
import random
import unittest

from tests.test_region import area, circle, polygon, rect, slot
from trimdraft.geometry import Arc, Chain, EditError, Line, dist
from trimdraft.geometry.finish import (
    MITER_LIMIT,
    chamfer,
    corners,
    fillet,
    offset_face,
    offset_line,
    side_of,
)
from trimdraft.geometry.region import contains, signed_area

try:
    import shapely
except ImportError:
    shapely = None


def path(*points):
    return Chain(tuple(Line(a, b) for a, b in zip(points, points[1:])))


def distance(loops, q):
    return min(c.distance(q) for loop in loops for c in loop.curves)


class FinishCase(unittest.TestCase):
    def setUp(self):
        self.rng = random.Random(11)

    def check_connected(self, chain):
        joints = list(zip(chain.curves, chain.curves[1:]))
        if chain.closed:
            joints.append((chain.curves[-1], chain.curves[0]))
        for a, b in joints:
            self.assertLess(dist(a.p1, b.p0), 1e-4)

    def star(self, x=0, y=0):
        """自己交差しない、直線と円弧の混ざった輪郭。"""
        n = self.rng.randint(3, 8)
        angles = [(i + self.rng.uniform(0, 0.4)) * math.tau / n for i in range(n)]
        radii = [self.rng.uniform(8, 30) for _ in range(n)]
        points = [(x + r * math.cos(a), y + r * math.sin(a)) for a, r in zip(angles, radii)]
        curves = []
        for a, b in zip(points, (*points[1:], points[0])):
            bulge = self.rng.uniform(-0.15, 0.15) * dist(a, b)
            mx, my = (a[0] + b[0]) / 2, (a[1] + b[1]) / 2
            nx, ny = (b[1] - a[1]) / dist(a, b), (a[0] - b[0]) / dist(a, b)
            arc = Arc.through(a, b, (mx + nx * bulge, my + ny * bulge))
            curves.append(arc if arc and self.rng.random() < 0.5 else Line(a, b))
        return Chain(tuple(curves), True)


class CornerCutTest(FinishCase):
    def test_all_corners_of_rect(self):
        r = rect(0, 0, 40, 30)
        self.assertEqual(corners(r), [0, 1, 2, 3])
        rounded = fillet(r, corners(r), 5)
        self.check_connected(rounded)
        self.assertEqual(corners(rounded), [])
        self.assertEqual(len(rounded.curves), 8)
        self.assertAlmostEqual(signed_area(rounded), 1200 - (4 - math.pi) * 25)
        self.assertEqual({c.radius for c in rounded.curves if isinstance(c, Arc)}, {5})
        cut = chamfer(r, corners(r), 5)
        self.assertAlmostEqual(signed_area(cut), 1200 - 4 * 12.5)

    def test_one_corner(self):
        r = fillet(rect(0, 0, 40, 30), [2], 5)
        self.assertEqual(len(r.curves), 5)
        (arc,) = (c for c in r.curves if isinstance(c, Arc))
        self.assertAlmostEqual(dist(arc.center, (35, 25)), 0)
        self.assertEqual(len(corners(r)), 3)

    def test_limit_size_uses_up_edges(self):
        slotted = fillet(rect(0, 0, 40, 30), range(4), 15)
        self.assertEqual(len(slotted.curves), 4)
        whole = fillet(rect(0, 0, 30, 30), range(4), 15)
        self.assertEqual(len(whole.curves), 1)
        self.assertAlmostEqual(whole.length, 30 * math.pi)
        diamond = chamfer(rect(0, 0, 30, 30), range(4), 15)
        self.assertEqual(len(diamond.curves), 4)

    def test_too_large(self):
        r = rect(0, 0, 40, 30)
        fillet(r, [0], 30)
        for cut in (fillet, chamfer):
            with self.assertRaises(EditError):
                cut(r, [0], 30.1)
            with self.assertRaises(EditError):
                cut(r, range(4), 15.1)

    def test_concave_corner(self):
        ell = polygon((0, 0), (30, 0), (30, 10), (10, 10), (10, 30), (0, 30))
        r = fillet(ell, [3], 4)
        self.assertAlmostEqual(signed_area(r), 500 + (4 - math.pi) * 4)

    def test_open_path_ends_are_not_corners(self):
        p = path((0, 0), (20, 0), (20, 20))
        self.assertEqual(corners(p), [1])
        r = fillet(p, [1], 5)
        self.assertEqual((r.p0, r.p1), ((0, 0), (20, 20)))
        self.assertAlmostEqual(r.length, 30 + 2.5 * math.pi)

    def test_line_and_arc(self):
        """半円と弦の2つの角。"""
        half = Chain((Line((-10, 0), (10, 0)), Arc((0, 0), 10, 0, math.pi)), True)
        r = fillet(half, corners(half), 2)
        self.check_connected(r)
        self.assertEqual((len(r.curves), corners(r)), (4, []))
        x = math.sqrt(8**2 - 2**2)  # 中心は、弦から2・大きい円の中心から8の位置
        centers = sorted(c.center for c in r.curves if isinstance(c, Arc) and c.radius == 2)
        for got, want in zip(centers, ((-x, 2), (x, 2)), strict=True):
            self.assertAlmostEqual(dist(got, want), 0)

    def test_arc_outside_corner(self):
        """外側へふくらむ角（円弧の外側に中心がくる）。"""
        p = Chain((Line((-20, 0), (0, 0)), Arc((0, -10), 10, math.pi / 2, -math.pi / 2)))
        self.assertEqual(corners(p), [])
        p = Chain((Line((-20, 5), (0, 0)), Arc((10, 0), 10, math.pi, -math.pi / 2)))
        r = fillet(p, [1], 3)
        self.check_connected(r)
        self.assertEqual((len(r.curves), corners(r)), (3, []))
        (added,) = (c for c in r.curves if isinstance(c, Arc) and c.radius == 3)
        self.assertAlmostEqual(dist(added.center, (10, 0)), 13)

    def test_fillet_uses_up_whole_arc(self):
        """円弧の始点までちょうど使い切る半径。誤差で始点の手前になっても受け付ける。"""
        for k in range(40):
            c, s = math.cos(k / 3), math.sin(k / 3)
            quarter = Arc((0, 0), 10, k / 3, math.pi / 2)
            r = fillet(Chain((quarter, Line((-10 * s, 10 * c), (5 * s, -5 * c)))), [1], 5)
            self.assertEqual(len(r.curves), 2)
            self.assertAlmostEqual(dist(r.curves[0].center, (5 * c, 5 * s)), 0)

    def test_random_fillets_are_tangent(self):
        done = 0
        for _ in range(400):
            shape = self.star()
            vertices = corners(shape)
            i = self.rng.choice(vertices)
            radius = self.rng.uniform(0.2, 6)
            a, b = shape.curves[i - 1], shape.curves[i]
            try:
                r = fillet(shape, [i], radius)
            except EditError:
                if isinstance(a, Line) and isinstance(b, Line):
                    (ax, ay), (bx, by) = a.direction(0), b.direction(0)
                    half = math.atan2(abs(ax * by - ay * bx), ax * bx + ay * by) / 2
                    self.assertGreater(radius * math.tan(half), min(a.length, b.length) - 1e-4)
                continue
            done += 1
            self.check_connected(r)
            self.assertEqual(len(corners(r)), len(vertices) - 1)
            (arc,) = (c for c in r.curves if isinstance(c, Arc) and c.radius == radius)
            self.assertAlmostEqual(a.distance(arc.p0), 0, places=5)
            self.assertAlmostEqual(b.distance(arc.p1), 0, places=5)
            # 面積の変わり方は、角が凸か凹かで決まる
            gained = signed_area(r) - signed_area(shape)
            self.assertLess(gained * (1 if arc.sweep > 0 else -1), 1e-6)
        self.assertGreater(done, 250)


class OffsetFaceTest(FinishCase):
    def test_rect_keeps_sharp_corners(self):
        ((outer,),) = offset_face([rect(0, 0, 40, 30)], 5)
        self.assertEqual(len(outer.chain.curves), 4)
        self.assertAlmostEqual(signed_area(outer.chain), 50 * 40)
        ((inner,),) = offset_face([rect(0, 0, 40, 30)], -5)
        self.assertAlmostEqual(signed_area(inner.chain), 30 * 20)
        self.assertEqual(offset_face([rect(0, 0, 40, 30)], -15), ())

    def test_circle(self):
        for d, r in ((5, 15), (-4, 6)):
            ((loop,),) = offset_face([circle(3, 4, 10)], d)
            (arc,) = loop.chain.curves
            self.assertTrue(arc.full)
            self.assertAlmostEqual(arc.radius, r)
            self.assertAlmostEqual(dist(arc.center, (3, 4)), 0)
        for d in (-10, -12):
            self.assertEqual(offset_face([circle(3, 4, 10)], d), ())

    def test_slot_stays_smooth(self):
        for d in (3, -3):
            ((loop,),) = offset_face([slot(0, 20, 0, 5)], d)
            self.assertEqual((len(loop.chain.curves), corners(loop.chain)), (4, []))
            self.assertAlmostEqual(signed_area(loop.chain), math.pi * (5 + d) ** 2 + 20 * 2 * (5 + d))

    def test_hole_moves_opposite(self):
        ((outer, hole),) = offset_face([rect(0, 0, 40, 40), circle(20, 20, 8)], 3)
        self.assertAlmostEqual(signed_area(outer.chain), 46**2)
        self.assertAlmostEqual(signed_area(hole.chain), -25 * math.pi)
        self.assertEqual(len(offset_face([rect(0, 0, 40, 40), circle(20, 20, 8)], 9)[0]), 1)

    def test_narrow_part_splits(self):
        dumbbell = polygon(
            (0, 0), (20, 0), (20, 8), (30, 8), (30, 0), (50, 0),
            (50, 20), (30, 20), (30, 12), (20, 12), (20, 20), (0, 20),
        )  # fmt: skip
        self.assertEqual(len(offset_face([dumbbell], -1)), 1)
        split = offset_face([dumbbell], -3)
        self.assertEqual(len(split), 2)
        self.assertAlmostEqual(area(split), 2 * 14 * 14)

    def test_self_crossing_outline(self):
        bow = polygon((0, 0), (20, 20), (20, 0), (0, 20))
        self.assertEqual(len(offset_face([bow], -1)), 2)

    def test_acute_corner_is_rounded(self):
        spike = polygon((0, 0), (60, 0), (0, 8))
        ((loop,),) = offset_face([spike], 2)
        arcs = [c for c in loop.chain.curves if isinstance(c, Arc)]
        self.assertEqual([c.center for c in arcs], [(60, 0)])

    def test_line_and_arc_corner_stays_sharp(self):
        half = Chain((Line((-10, 0), (10, 0)), Arc((0, 0), 10, 0, math.pi)), True)
        ((loop,),) = offset_face([half], 2)
        self.assertEqual(len(loop.chain.curves), 2)
        self.assertAlmostEqual(min(c.p0[1] for c in loop.chain.curves), -2)

    def test_almost_straight_arc(self):
        """ほぼ重なる線が浅い角度で交わり、交点が誤差で大きくずれる例。"""
        values = (
            ((6.582678774482213, 5.082421436211922), 3.4925939650735645,
             -0.12941638746538947, 0.4243689151184808),
            ((-29.19042442735101, -5.7859611933144794), 40.88024772841174,
             0.2949525276478886, 0.7398394810451323),
            ((-10.096371479045033, 26.358304172914416), 3.4925939650735645,
             1.0347920086930216, 1.77152620152169),
            ((21.683077120725315, 15.285427539901802), 37.1458545832568,
             2.806318210214711, 0.840671391060191),
            ((-14.878505799245008, -22.26940319344997), 19.987106731091117,
             1.366261494102763, -0.9118722515065987),
            ((5.320163155651244, -12.402756557442444), 2.4925939650735645,
             -2.6872034109936287, 2.5583126271749306),
            ((33027.75920908828, -4292.418161881621), 33296.15621363895,
             3.012701869771095, -0.0005256036518939133),
        )  # fmt: skip
        shape = Chain(tuple(Arc(*v) for v in values), True)
        d = 2.4925939650735645
        ((loop,),) = offset_face([shape], -d)
        self.check_connected(loop.chain)
        for c in loop.chain.curves:
            self.assertAlmostEqual(distance([shape], c.point(0.5)), d, places=4)

    def test_random(self):
        """任意の点について、元の面と縁からの距離から決まる内外と一致すること。"""
        for _ in range(250):
            loops = [self.star()]
            if self.rng.random() < 0.4:
                loops.append(circle(0, 0, self.rng.uniform(1, 5)))
            points = [c.p0 for loop in loops for c in loop.curves]
            d = self.rng.uniform(0.3, 6) * self.rng.choice((-1, 1))
            regions = offset_face(loops, d)
            result = [loop.chain for region in regions for loop in region]
            for chain in result:
                self.check_connected(chain)
            for _ in range(60):
                q = self.rng.uniform(-38, 38), self.rng.uniform(-38, 38)
                gap = distance(loops, q)
                if abs(gap - abs(d)) < 1e-3 or result and distance(result, q) < 1e-3:
                    continue
                inside, moved = contains(loops, q), contains(result, q)
                if inside == (d > 0):
                    self.assertEqual(moved, inside)
                elif gap < abs(d):
                    self.assertEqual(moved, d > 0)
                elif moved == (d > 0):  # とがった角の先端だけは、距離がdを超える
                    self.assertLess(min(dist(q, p) for p in points), MITER_LIMIT * abs(d))

    @unittest.skipUnless(shapely, "Shapelyがないため省略")
    def test_area_matches_shapely(self):
        done = 0
        while done < 150:
            n = self.rng.randint(4, 9)
            angles = [(i + self.rng.uniform(0, 0.4)) * math.tau / n for i in range(n)]
            points = [
                (r * math.cos(a), r * math.sin(a))
                for a in angles
                for r in (self.rng.uniform(12, 30),)
            ]
            d = self.rng.uniform(0.3, 5) * self.rng.choice((-1, 1))
            shape = polygon(*points)
            bends = [
                (a.direction(0), b.direction(0))
                for a, b in zip(shape.curves, (*shape.curves[1:], shape.curves[0]))
            ]
            if min(ax * bx + ay * by for (ax, ay), (bx, by) in bends) < -0.8:
                continue  # 丸めるかどうかの境目が違うため、鋭い角は比べない
            theirs = shapely.Polygon(points).buffer(d, join_style="mitre", mitre_limit=MITER_LIMIT)
            self.assertAlmostEqual(area(offset_face([shape], d)), theirs.area, places=4)
            done += 1


class OffsetLineTest(FinishCase):
    def test_line_and_arc(self):
        for h, y in ((5, 5), (-5, -5)):
            (r,) = offset_line(path((0, 0), (20, 0)), h)
            self.assertEqual(len(r.curves), 1)
            self.assertAlmostEqual(dist(r.p0, (0, y)) + dist(r.p1, (20, y)), 0)
        arc = Chain((Arc((0, 0), 10, 0, math.pi / 2),))
        for h, radius in ((3, 7), (-3, 13)):
            (r,) = offset_line(arc, h)
            self.assertAlmostEqual(r.curves[0].radius, radius)
            self.assertAlmostEqual(r.curves[0].sweep, math.pi / 2)
        self.assertEqual(offset_line(arc, 12), [])

    def test_bent_path(self):
        p = path((0, 0), (30, 0), (30, 20))
        (inner,) = offset_line(p, 5)
        self.assertAlmostEqual(inner.length, 25 + 15)
        (outer,) = offset_line(p, -5)
        self.assertEqual(len(outer.curves), 2)
        self.assertAlmostEqual(outer.length, 35 + 25)

    def test_distance_from_end_point(self):
        """短い折れ曲がりの先端から5以内になる部分は除く。"""
        (r,) = offset_line(path((0, 2), (0, 0), (30, 0)), 5)
        self.assertAlmostEqual(dist(r.p0, (4, 5)) + dist(r.p1, (30, 5)), 0)

    def test_narrow_channel(self):
        """幅10の溝の内側へは、5を超えるとずらせない。"""
        u = path((0, 30), (0, 0), (10, 0), (10, 30))
        (r,) = offset_line(u, 4)
        self.assertAlmostEqual(r.length, 26 + 2 + 26)
        self.assertEqual(offset_line(u, 6), [])

    def test_side(self):
        p = path((0, 0), (30, 0), (30, 20))
        for q, side in (((15, 1), 1), ((15, -1), -1), ((29, 10), 1), ((31, 10), -1),
                        ((32, -5), -1), ((40, -1), -1), ((29, 1), 1)):  # fmt: skip
            self.assertEqual(side_of(p, q), side, q)
            self.assertEqual(side_of(p.reversed(), q), -side, q)

    def test_random(self):
        for _ in range(300):
            loop = self.star()
            chain = Chain(loop.curves[: self.rng.randint(1, len(loop.curves))])
            h = self.rng.uniform(0.3, 6) * self.rng.choice((-1, 1))
            total = 0
            for r in offset_line(chain, h):
                self.check_connected(r)
                self.assertFalse(r.closed and len(chain.curves) == 1)
                total += r.length
                for c in r.curves:
                    for t in (0.1, 0.5, 0.9):
                        q = c.point(t)
                        gap = distance([chain], q)
                        self.assertGreater(gap, abs(h) - 1e-4)
                        self.assertLess(gap, MITER_LIMIT * abs(h))
                        self.assertEqual(side_of(chain, q), 1 if h > 0 else -1)
            if len(chain.curves) == 1 and abs(h) < 5:
                c = chain.curves[0]
                bend = c.sweep if isinstance(c, Arc) else 0
                self.assertAlmostEqual(total, max(0, c.length - h * bend), places=4)


if __name__ == "__main__":
    unittest.main()
