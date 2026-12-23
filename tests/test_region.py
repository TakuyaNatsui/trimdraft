"""面の合成。Shapelyがあれば、面積を独立した実装と照合する。"""

import math
import random
import unittest

from trimdraft.geometry import Arc, Chain, EditError, Line, dist
from trimdraft.geometry.region import OPERATIONS, combine, contains, signed_area, subtended

try:
    import shapely
except ImportError:
    shapely = None


def polygon(*points):
    return Chain(tuple(Line(a, b) for a, b in zip(points, (*points[1:], points[0]))), True)


def rect(x0, y0, x1, y1):
    return polygon((x0, y0), (x1, y0), (x1, y1), (x0, y1))


def circle(x, y, r):
    return Chain((Arc((x, y), r, 0.0, math.tau),), True)


def slot(x0, x1, y, r):
    """両端が半円の長円。"""
    return Chain(
        (
            Line((x0, y - r), (x1, y - r)),
            Arc((x1, y), r, -math.pi / 2, math.pi),
            Line((x1, y + r), (x0, y + r)),
            Arc((x0, y), r, math.pi / 2, math.pi),
        ),
        True,
    )


def area(regions):
    return sum(signed_area(loop.chain) for region in regions for loop in region)


EXPECTED = {
    "union": any,
    "subtract": lambda flags: flags[0] and not any(flags[1:]),
    "intersect": all,
    "exclude": lambda flags: sum(flags) % 2 == 1,
    "fragment": any,
}


class RegionCase(unittest.TestCase):
    def combine(self, operation, *shapes):
        """1つの輪郭だけの図形を合成し、結果の形が正しいことも確かめる。"""
        operands = [s if isinstance(s, list) else [s] for s in shapes]
        regions = combine(operands, operation).regions
        self.check(regions)
        return regions

    def check(self, regions):
        for region in regions:
            for n, loop in enumerate(region):
                chain = loop.chain
                self.assertTrue(chain.closed)
                self.assertEqual(signed_area(chain) > 0, n == 0)
                for a, b in zip(chain.curves, (*chain.curves[1:], chain.curves[0])):
                    self.assertLess(dist(a.p1, b.p0), 1e-4)

    def kinds(self, regions):
        """面ごとの、輪郭の線の本数。"""
        return sorted([len(loop.chain.curves) for loop in region] for region in regions)


class SubtendedTest(unittest.TestCase):
    def test_matches_sum_of_small_steps(self):
        rng = random.Random(3)
        for _ in range(500):
            arc = Arc((0, 0), 10, rng.uniform(-9, 9), rng.uniform(-math.tau, math.tau))
            r, a = 10 * math.sqrt(rng.random()) * 1.3, rng.uniform(0, math.tau)
            q = r * math.cos(a), r * math.sin(a)
            if abs(r - 10) < 0.05:
                continue
            points = [arc.point(i / 4000) for i in range(4001)]
            steps = sum(subtended(Line(a, b), q) for a, b in zip(points, points[1:]))
            self.assertAlmostEqual(subtended(arc, q), steps, places=6)

    def test_almost_no_length(self):
        """誤差で角度の符号が逆になっても、1周分ずれないこと。逆になるのは約0.1%。"""
        rng = random.Random(4)
        x, y, r = 0.8389306292712515, -38.84605242209793, 25.114190854665146
        for _ in range(20000):
            sweep = rng.choice((-1, 1)) * 10 ** rng.uniform(-16, -14)
            a, d = rng.uniform(0, math.tau), r * rng.random()
            q = x + d * math.cos(a), y + d * math.sin(a)
            self.assertLess(abs(subtended(Arc((x, y), r, rng.uniform(-9, 9), sweep), q)), 1e-6)


class CombineTest(RegionCase):
    def test_overlapping_rects(self):
        a, b = rect(0, 0, 10, 10), rect(5, 5, 15, 15)
        for operation, kinds, size in (
            ("union", [[8]], 175),
            ("subtract", [[6]], 75),
            ("intersect", [[4]], 25),
            ("exclude", [[6], [6]], 150),
            ("fragment", [[4], [6], [6]], 175),
        ):
            with self.subTest(operation):
                result = self.combine(operation, a, b)
                self.assertEqual(self.kinds(result), kinds)
                self.assertAlmostEqual(area(result), size)

    def test_circle_keeps_exact_arcs(self):
        a, b = circle(0, 0, 5), circle(6, 0, 5)
        lens = 2 * 25 * math.acos(0.6) - 6 * 4
        for operation, size in (
            ("union", 50 * math.pi - lens),
            ("subtract", 25 * math.pi - lens),
            ("intersect", lens),
        ):
            result = self.combine(operation, a, b)
            self.assertEqual(self.kinds(result), [[2]])
            self.assertAlmostEqual(area(result), size, places=9)
            self.assertTrue(all(c.radius == 5 for c in result[0][0].chain.curves))

    def test_hole(self):
        plate, hole = rect(0, 0, 40, 30), circle(20, 15, 5)
        (region,) = self.combine("subtract", plate, hole)
        self.assertEqual([loop.origin for loop in region], [(0, 0), (1, 0)])
        self.assertEqual(self.combine("union", plate, hole)[0][0].origin, (0, 0))
        self.assertEqual(self.combine("intersect", plate, hole)[0][0].origin, (1, 0))
        self.assertEqual(self.combine("subtract", hole, plate), ())

    def test_flange_by_combination_only(self):
        """完了条件: 穴あきフランジを合成だけで作る。"""
        outer, boss = circle(0, 0, 50), circle(0, 0, 20)
        bolts = [
            circle(35 * math.cos(math.radians(a)), 35 * math.sin(math.radians(a)), 4)
            for a in range(0, 360, 60)
        ]
        (region,) = self.combine("subtract", outer, boss, *bolts)
        self.assertEqual(len(region), 8)
        self.assertAlmostEqual(area([region]), math.pi * (2500 - 400 - 6 * 16))
        self.assertTrue(all(loop.origin for loop in region))
        # 穴あきの図形を、さらに切り欠き・追加できる
        plate = [loop.chain for loop in region]
        cut = self.combine("subtract", plate, rect(-60, -3, 0, 3))
        self.assertEqual(self.kinds(cut)[0][1:], [1, 1, 1, 1, 1])
        tab = self.combine("union", plate, rect(45, -5, 70, 5))
        self.assertEqual(len(tab[0]), 8)

    def test_island_inside_hole(self):
        ring = [circle(0, 0, 15), circle(0, 0, 10)]
        result = self.combine("subtract", circle(0, 0, 20), ring)
        self.assertEqual(sorted(len(region) for region in result), [1, 2])
        self.assertAlmostEqual(area(result), math.pi * (400 - 225 + 100))
        # 島にあけた穴は、外側の面ではなく島に属する
        result = self.combine("subtract", circle(0, 0, 20), ring, circle(0, 0, 3))
        self.assertEqual([len(region) for region in result], [2, 2])
        for region in result:
            radii = [loop.chain.curves[0].radius for loop in region]
            self.assertIn(radii, ([20, 15], [10, 3]))

    def test_shared_edge(self):
        a, b = rect(0, 0, 10, 10), rect(10, 0, 20, 10)
        self.assertEqual(self.kinds(self.combine("union", a, b)), [[4]])
        self.assertEqual(self.combine("intersect", a, b), ())
        for operation in ("subtract", "fragment"):
            with self.assertRaises(EditError):
                combine([[a], [b]], operation)
        partly = self.combine("union", a, rect(10, 3, 20, 7))
        self.assertEqual(self.kinds(partly), [[8]])
        self.assertAlmostEqual(area(partly), 140)

    def test_identical_shapes(self):
        for s in (rect(0, 0, 10, 10), circle(3, 4, 5), slot(0, 20, 0, 5)):
            self.assertEqual(self.combine("union", s, s.reversed())[0][0].origin, (0, 0))
            self.assertEqual(self.combine("intersect", s, s)[0][0].origin, (0, 0))
            self.assertEqual(self.combine("subtract", s, s), ())
            self.assertEqual(self.combine("exclude", s, s), ())

    def test_touching_only_at_point(self):
        for b in (rect(10, 10, 20, 20), rect(30, 0, 40, 10), circle(15, 5, 5)):
            with self.assertRaises(EditError):
                combine([[rect(0, 0, 10, 10)], [b]], "union")

    def test_separate_shapes_are_left_out(self):
        a, b = rect(0, 0, 10, 10), rect(5, 5, 15, 15)
        far, beside = rect(50, 0, 60, 10), rect(12, 12, 20, 20)
        for operation, used in (
            ("union", {0, 1, 3}),
            ("subtract", {0, 1}),
            ("exclude", {0, 1, 3}),
            ("fragment", {0, 1, 3}),
        ):
            result = combine([[a], [b], [far], [beside]], operation)
            self.assertEqual(result.used, used, operation)
            self.assertTrue(all(loop.chain.p0[0] < 40 for region in result.regions for loop in region))
        self.assertAlmostEqual(area(combine([[a], [b], [far]], "subtract").regions), 75)
        with self.assertRaises(EditError):
            combine([[far], [a], [b]], "subtract")
        self.assertEqual(combine([[a], [b], [far]], "intersect").regions, ())

    def test_hole_touching_outline(self):
        (region,) = self.combine("subtract", circle(0, 0, 10), circle(5, 0, 5))
        self.assertEqual([loop.origin for loop in region], [(0, 0), (1, 0)])
        (region,) = self.combine("subtract", rect(0, 0, 20, 10), polygon((10, 0), (13, 5), (7, 5)))
        self.assertEqual(self.kinds([region]), [[4, 3]])

    def test_hole_touching_outline_at_middle_of_arc(self):
        """穴が外周に接する点が、穴の円弧のちょうど中央にくる。"""
        (region,) = self.combine("subtract", circle(8, 6, 3), slot(6, 9, 6, 1))
        self.assertEqual(self.kinds([region]), [[1, 4]])
        for angle in range(0, 360, 45):  # 円1つだけの穴
            x, y = 5 * math.cos(math.radians(angle)), 5 * math.sin(math.radians(angle))
            (region,) = self.combine("subtract", circle(0, 0, 10), circle(x, y, 5))
            self.assertEqual(self.kinds([region]), [[1, 1]])

    def test_hole_touching_both_sides_splits_face(self):
        result = self.combine("subtract", slot(-20, 20, 0, 5), circle(0, 0, 5))
        self.assertEqual([len(region) for region in result], [1, 1])
        self.assertAlmostEqual(area(result), 400)

    def test_tiny_misalignment(self):
        """描画の誤差程度のずれは、すき間や切れ端として残さない。"""
        ((loop,),) = self.combine("union", rect(0, 0, 10, 10), rect(10 + 1.5e-5, 0, 20, 10))
        self.assertEqual(len(loop.chain.curves), 4)
        flat = rect(0, 0, 1, 1)
        top = Arc.through((1, 1), (0, 1), (0.5, 1 + 2.5e-5))
        swollen = Chain((*flat.curves[:2], top, flat.curves[3]), True)
        self.assertEqual(self.combine("subtract", swollen, flat), ())

    def test_tangent_circle_in_corner(self):
        """角に内接する円。接点が2つあり、角の部分が切り離される。"""
        result = self.combine("subtract", rect(0, 0, 10, 10), circle(5, 5, 5))
        self.assertEqual(len(result), 4)
        self.assertAlmostEqual(area(result), 100 - 25 * math.pi)

    def test_arc_on_same_circle(self):
        half = Chain((Arc((0, 0), 10, 0, math.pi), Line((-10, 0), (10, 0))), True)
        self.assertEqual(self.combine("union", half, circle(0, 0, 10))[0][0].origin, (1, 0))
        (region,) = self.combine("subtract", circle(0, 0, 10), half)
        self.assertEqual(self.kinds([region]), [[2]])
        self.assertAlmostEqual(area([region]), 50 * math.pi)

    def test_slot_through_smooth_joints(self):
        """直線と円弧の継ぎ目（接線）を通る線で切っても正しいこと。"""
        result = self.combine("subtract", slot(0, 20, 0, 5), rect(0, -10, 20, 10))
        self.assertEqual(self.kinds(result), [[2], [2]])
        self.assertAlmostEqual(area(result), 25 * math.pi)

    def test_self_crossing_outline(self):
        """蝶ネクタイ形（25の三角形2つ）に、6の矩形を2だけ重ねる。"""
        bow = polygon((0, 0), (10, 10), (10, 0), (0, 10))
        result = self.combine("union", bow, rect(-2, 4, 1, 6))
        self.assertAlmostEqual(area(result), 25 + 25 + 6 - 2)
        self.assertEqual([loop.origin for region in result for loop in region], [None, None])

    def test_many_circles(self):
        """隣どうしだけが重なる円の格子。4つの円の間に穴が残る。"""
        shapes = [circle(4 * i, 4 * j, 2.5) for i in range(8) for j in range(8)]
        (region,) = self.combine("union", *shapes)
        self.assertEqual(len(region), 1 + 49)


class RandomCombineTest(RegionCase):
    def setUp(self):
        self.rng = random.Random(5)

    def shape(self):
        rng = self.rng
        x, y = rng.uniform(0, 30), rng.uniform(0, 30)
        kind = rng.randrange(4)
        if kind == 0:
            return rect(x, y, x + rng.uniform(2, 20), y + rng.uniform(2, 20))
        if kind == 1:
            return circle(x, y, rng.uniform(2, 12))
        if kind == 2:
            return slot(x, x + rng.uniform(2, 15), y, rng.uniform(1, 8))
        # 隣り合う頂点の角度の差が180度未満なら、自己交差しない
        n = rng.randint(3, 8)
        angles = [(i + rng.uniform(0, 0.4)) * math.tau / n for i in range(n)]
        radii = [rng.uniform(3, 15) for _ in range(n)]
        return polygon(*((x + r * math.cos(a), y + r * math.sin(a)) for a, r in zip(angles, radii)))

    def tangled_shape(self):
        """自己交差していることが多い図形。"""
        points = [(self.rng.uniform(0, 30), self.rng.uniform(0, 30)) for _ in range(5)]
        return polygon(*points)

    def grid_shape(self):
        """整数座標だけを使い、辺の重なり・接触・頂点の一致が多発する図形。"""
        rng = self.rng
        x, y = rng.randint(0, 8), rng.randint(0, 8)
        kind = rng.randrange(4)
        if kind == 0:
            return rect(x, y, x + rng.randint(1, 5), y + rng.randint(1, 5))
        if kind == 1:
            return circle(x, y, rng.randint(1, 4))
        if kind == 2:
            return slot(x, x + rng.randint(1, 5), y, rng.randint(1, 3))
        w, h = rng.randint(2, 5), rng.randint(2, 5)
        return polygon((x, y), (x + w, y), (x, y + h))

    def check_random(self, make, count, simple=True):
        done = 0
        for _ in range(count):
            shapes = [make() for _ in range(self.rng.randint(2, 5))]
            total = {}
            try:
                for operation in OPERATIONS:
                    result = combine([[s] for s in shapes], operation)
                    regions = result.regions
                    self.check(regions)
                    total[operation] = area(regions)
                    rule = EXPECTED[operation]
                    loops = [loop.chain for region in regions for loop in region]
                    for _ in range(25):
                        q = self.rng.uniform(-12, 45), self.rng.uniform(-12, 45)
                        flags = [contains([s], q) for k, s in enumerate(shapes) if k in result.used]
                        if min(c.distance(q) for s in shapes for c in s.curves) < 1e-4:
                            continue
                        self.assertEqual(contains(loops, q), bool(rule(flags)))
            except EditError as e:
                self.assertEqual(str(e), "重なる部分がありません")
                continue
            done += 1
            if simple and len(shapes) == 2:
                a, b = (abs(signed_area(s)) for s in shapes)
                self.assertAlmostEqual(total["union"], a + b - total["intersect"], places=3)
                self.assertAlmostEqual(total["exclude"], total["union"] - total["intersect"], places=3)
                self.assertAlmostEqual(total["subtract"], a - total["intersect"], places=3)
        self.assertGreater(done, count // 2)

    def test_random_shapes(self):
        self.check_random(self.shape, 150)

    def test_random_shapes_on_grid(self):
        self.check_random(self.grid_shape, 300)

    def test_random_tangled_shapes(self):
        self.check_random(self.tangled_shape, 100, simple=False)

    def test_result_can_be_combined_again(self):
        """穴あきの結果を次の合成に使っても、内外が正しいこと。"""
        for _ in range(60):
            shapes = [self.grid_shape() for _ in range(6)]
            current = [[shapes[0]]]
            expected = lambda q: contains([shapes[0]], q)  # noqa: E731
            for s in shapes[1:]:
                operation = self.rng.choice(("union", "subtract", "exclude"))
                flat = [loop for region in current for loop in region]
                try:
                    regions = self.combine(operation, flat, s)
                except EditError:
                    continue
                current = [[loop.chain for loop in region] for region in regions]
                expected = lambda q, f=expected, s=s, op=operation: bool(  # noqa: E731
                    EXPECTED[op]([f(q), contains([s], q)])
                )
                if not current:
                    break
            loops = [loop for region in current for loop in region]
            for _ in range(60):
                q = self.rng.uniform(-3, 16), self.rng.uniform(-3, 16)
                self.assertEqual(contains(loops, q), expected(q))

    @unittest.skipUnless(shapely, "Shapelyがないため省略")
    def test_area_matches_shapely(self):
        def convert(chain, steps=2000):
            points = []
            for c in chain.curves:
                n = 1 if isinstance(c, Line) else steps
                points += [c.point(i / n) for i in range(n)]
            return shapely.Polygon(points)

        functions = {
            "union": shapely.union,
            "subtract": shapely.difference,
            "intersect": shapely.intersection,
            "exclude": shapely.symmetric_difference,
        }
        for _ in range(40):
            a, b = self.shape(), self.shape()
            for operation, function in functions.items():
                try:
                    ours = area(self.combine(operation, a, b))
                except EditError:
                    continue
                self.assertAlmostEqual(ours, function(convert(a), convert(b)).area, places=2)


if __name__ == "__main__":
    unittest.main()
