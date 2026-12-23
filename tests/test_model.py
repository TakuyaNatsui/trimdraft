import json
import math
import unittest

from trimdraft.geometry import Arc, Chain, Line, combine, offset_face
from trimdraft.model import (
    ArcShape,
    CircleShape,
    Document,
    DocumentError,
    LineShape,
    PathShape,
    RectShape,
    RegionShape,
    ShapeError,
    shape_from_chain,
    shapes_from_regions,
)

# 直線と円弧が交互に並ぶ長円と、折れ線
SLOT = PathShape(
    (
        Line((0, 0), (20, 0)),
        Arc((20, 5), 5, -math.pi / 2, math.pi),
        Line((20, 10), (0, 10)),
        Arc((0, 5), 5, math.pi / 2, math.pi),
    ),
    True,
)
OPEN_PATH = PathShape((Line((0, 0), (20, 0)), Arc((20, 5), 5, -math.pi / 2, math.pi)))

SAMPLES = (
    LineShape((0, 0), (30, 40)),
    RectShape((10, 20), 30, 15),
    CircleShape((5, 5), 12.5),
    ArcShape.through((0, 0), (20, 0), (10, 5)),
    SLOT,
    OPEN_PATH,
    RegionShape((RectShape((0, 0), 60, 40), CircleShape((15, 20), 8), SLOT.moved(30, 15))),
)


def sample_document():
    doc = Document()
    for s in SAMPLES:
        doc = doc.add(s)
    return doc


class ShapeTest(unittest.TestCase):
    def test_invalid_shapes(self):
        for make in (
            lambda: LineShape((1, 1), (1, 1)),
            lambda: RectShape.from_corners((0, 0), (10, 0)),
            lambda: CircleShape((0, 0), 0),
            lambda: CircleShape((0, 0), -5),
            lambda: CircleShape((math.nan, 0), 5),
            lambda: CircleShape((0, 0), math.inf),
            lambda: ArcShape((0, 0), -1, 0, -1),
            lambda: ArcShape((0, 0), 1, 0, 7),
            lambda: ArcShape.through((0, 0), (10, 0), (5, 0)),
        ):
            with self.assertRaises(ShapeError):
                make()

    def test_moved_shifts_bbox(self):
        for s in SAMPLES:
            with self.subTest(s.kind):
                for a, b, d in zip(s.bbox, s.moved(3, -4).bbox, (3, -4, 3, -4)):
                    self.assertAlmostEqual(a + d, b)

    def test_grip_follows_pointer(self):
        """変形後の図形が、つまみを動かした先の位置を通ること。"""
        for s in SAMPLES:
            for i, (x, y) in enumerate(s.grips):
                with self.subTest(s.kind, grip=i):
                    p = (x + 1.5, y + 2.5)
                    new = s.with_grip(i, p)
                    self.assertAlmostEqual(new.distance(p), 0)
                    self.assertEqual(new.id, s.id)

    def test_rect_edge_grips_keep_opposite_edge(self):
        r = RectShape((10, 20), 30, 15)
        self.assertEqual(r.with_grip(4, (0, 15)), RectShape((10, 15), 30, 20))
        self.assertEqual(r.with_grip(5, (50, 0)), RectShape((10, 20), 40, 15))
        self.assertEqual(r.with_grip(6, (0, 40)), RectShape((10, 20), 30, 20))
        self.assertEqual(r.with_grip(7, (0, 0)), RectShape((0, 20), 40, 15))

    def test_rect_grip_can_cross_over(self):
        self.assertEqual(
            RectShape((0, 0), 10, 10).with_grip(2, (-5, -5)), RectShape((-5, -5), 5, 5)
        )


class PathTest(unittest.TestCase):
    def test_grips_keep_path_connected(self):
        for path in (SLOT, OPEN_PATH):
            for i, (x, y) in enumerate(path.grips):
                with self.subTest(closed=path.closed, grip=i):
                    new = path.with_grip(i, (x + 1.5, y + 2.5))
                    self.assertEqual(len(new.segments), len(path.segments))
                    others = [g for k, g in enumerate(path.grips[: len(path._vertices)]) if k != i]
                    for q in others:  # ほかの頂点は動かない
                        self.assertAlmostEqual(new.distance(q), 0)

    def test_invalid(self):
        for make in (
            lambda: PathShape(()),
            lambda: PathShape((Line((0, 0), (0, 0)),)),
            lambda: PathShape((Line((0, 0), (5, 0)), Line((6, 0), (9, 0)))),
            lambda: PathShape((Line((0, 0), (5, 0)), Line((5, 0), (9, 0))), True),
            lambda: PathShape((Arc((0, 0), -5, 0, 1),)),
            lambda: PathShape((Line((0, 0), (math.nan, 0)),)),
        ):
            with self.assertRaises(ShapeError):
                make()

    def test_simplest_shape(self):
        full = Arc((1, 2), 5, 0.3, -math.tau)
        for chain, expected in (
            (Chain((Line((0, 0), (5, 0)),)), LineShape((0, 0), (5, 0))),
            (Chain((full,), True), CircleShape((1, 2), 5)),
            (Chain((Arc((1, 2), 5, 0.3, 1),)), ArcShape((1, 2), 5, 0.3, 1)),
            (Chain(SLOT.segments, True), SLOT),
        ):
            self.assertEqual(shape_from_chain(chain), expected)


class RegionShapeTest(unittest.TestCase):
    def test_invalid(self):
        plate, hole = RectShape((0, 0), 40, 30), CircleShape((20, 15), 5)
        region = RegionShape((plate, hole))
        for loops in ((), (plate,), (plate, OPEN_PATH), (region, hole)):
            with self.assertRaises(ShapeError):
                RegionShape(loops)

    def test_grips_reach_every_loop(self):
        region = RegionShape((RectShape((0, 0), 40, 30), CircleShape((20, 15), 5)))
        self.assertEqual(len(region.grips), 8 + 4)
        self.assertEqual(region.with_grip(8, (27, 15)).loops, (region.loops[0], CircleShape((20, 15), 7)))

    def test_describe(self):
        region = RegionShape((RectShape((0, 0), 40, 30), CircleShape((20, 15), 5)))
        self.assertIn(f"面積 {1200 - 25 * math.pi:.2f}", region.describe())

    def combine(self, operation, *shapes):
        return shapes_from_regions(combine([s.chains for s in shapes], operation).regions, shapes)

    def test_results_keep_simple_shapes(self):
        a, b = RectShape((0, 0), 40, 30, id=3), RectShape((10, 10), 10, 10, id=4)
        self.assertEqual(
            self.combine("subtract", a, b),
            [RegionShape((RectShape((0, 0), 40, 30), RectShape((10, 10), 10, 10)))],
        )
        wide = RectShape((40, 0), 20.1, 30)
        self.assertEqual(self.combine("union", a, wide), [RectShape((0, 0), 60.1, 30)])
        thin = RectShape((0.1, 0), 0.1, 1), RectShape((0.2, 0), 0.1, 1)
        self.assertEqual(self.combine("union", *thin), [RectShape((0.1, 0), 0.2, 1)])  # 端数が出ない
        inner = offset_face(RectShape((0.1, 0.1), 1, 1).chains, -0.2)
        self.assertEqual(shapes_from_regions(inner, ()), [RectShape((0.3, 0.3), 0.6, 0.6)])
        (corner,) = self.combine("subtract", b, RectShape((15, 15), 10, 10))
        self.assertIsInstance(corner, PathShape)

    def test_slanted_square_is_not_rect(self):
        def diamond(x, r):
            points = (x, -r), (x + r, 0), (x, r), (x - r, 0)
            return PathShape(tuple(Line(a, b) for a, b in zip(points, (*points[1:], points[0]))), True)

        (result,) = self.combine("intersect", diamond(0, 10), diamond(6, 10))
        self.assertEqual((result.kind, len(result.curves)), ("path", 4))


class DocumentTest(unittest.TestCase):
    def test_substitute(self):
        doc = sample_document()
        new = doc.substitute({2: [SAMPLES[0], SAMPLES[2]], 3: []})
        n = len(SAMPLES)
        self.assertEqual([s.id for s in new.shapes], [1, 2, n + 1, *range(4, n + 1)])
        self.assertEqual([s.kind for s in new.shapes][:3], ["line", "line", "circle"])
        self.assertEqual(new.next_id, n + 2)

    def test_round_trip(self):
        doc = sample_document()
        self.assertEqual(Document.from_json(doc.to_json()), doc)

    def test_empty_round_trip(self):
        self.assertEqual(Document.from_json(Document().to_json()), Document())

    def test_add_after_load_does_not_reuse_id(self):
        doc = Document.from_json(sample_document().remove([1]).to_json())
        new = doc.add(SAMPLES[0])
        self.assertEqual([s.id for s in new.shapes], list(range(2, len(SAMPLES) + 2)))

    def test_update_keeps_order(self):
        doc = sample_document()
        new = doc.update([doc.get(2).moved(1, 1)])
        self.assertEqual([s.id for s in new.shapes], [s.id for s in doc.shapes])
        self.assertEqual(new.get(2).corner, (11, 21))
        self.assertEqual(doc.get(2).corner, (10, 20))

    def test_rejects_broken_files(self):
        good = json.loads(sample_document().to_json())

        def edited(**changes):
            return json.dumps({**good, **changes})

        def shape(**changes):
            return edited(shapes=[{"id": 1, "type": "circle", "center": [0, 0], "radius": 5, **changes}])

        def path(segments, closed=False):
            return edited(shapes=[{"id": 1, "type": "path", "closed": closed, "segments": segments}])

        def region(*loops):
            return edited(shapes=[{"id": 1, "type": "region", "loops": list(loops)}])

        disc = {"type": "circle", "center": [0, 0], "radius": 5}
        nested = {"type": "region", "loops": [disc, disc]}
        Document.from_json(shape())  # 変更前のデータは読める
        # 改名する前の図面も開ける
        old = Document.from_json(json.dumps({**json.loads(shape()), "format": "drawtool"}))
        self.assertEqual(old.shapes, Document.from_json(shape()).shapes)
        self.assertEqual(json.loads(old.to_json())["format"], "trimdraft")
        Document.from_json(region(disc, disc))
        Document.from_json(path([["L", 0, 0, 5, 0], ["L", 5, 0, 5, 5]]))
        for text in (
            "",
            "[]",
            "[" * 100000,
            '{"format": "other"}',
            '{"format": ["trimdraft"], "version": 1, "shapes": []}',
            edited(version=2),
            edited(shapes=None),
            edited(shapes=[1]),
            edited(shapes=good["shapes"][:1] * 2),
            shape(type="star"),
            shape(type=["circle"]),
            shape(id=0),
            shape(id=True),
            shape(id="1"),
            shape(center=[0]),
            shape(center="00"),
            shape(radius="5"),
            shape(radius=None),
            shape(radius=0),
            shape(radius=math.nan),
            shape(radius=math.inf),
            shape(radius=10**400),
            region(),
            region(disc),
            region(disc, None),
            region(disc, nested),
            region(disc, {**disc, "radius": 0}),
            region(disc, {"type": "line", "p0": [0, 0], "p1": [5, 0]}),
            edited(shapes=[{"id": 1, "type": "region", "loops": disc}]),
            path(None),
            path([]),
            path([["L", 0, 0, 5, 0]], closed=1),
            path([["L", 0, 0, 5, 0]], closed=True),
            path([["L", 0, 0, 5]]),
            path([["A", 0, 0, 5, 0]]),
            path([["Q", 0, 0, 5, 0]]),
            path([[["L"], 0, 0, 5, 0]]),
            path(["L0000"]),
            path([["L", 0, 0, 5, "0"]]),
            path([["A", 0, 0, 5, 0, 7]]),
            path([["L", 0, 0, 5, 0], ["L", 6, 0, 5, 5]]),
        ):
            with self.subTest(text[:80]), self.assertRaises(DocumentError):
                Document.from_json(text)


if __name__ == "__main__":
    unittest.main()
