import json
import math
import random
import unittest

from trimdraft.geometry import (
    Arc,
    Bezier,
    Line,
    Motion,
    Span,
    beziers_through,
    dist,
    pieces,
    segments_of,
    smooth_through,
    through_directions,
)
from trimdraft.model import (
    CircleShape,
    CurveShape,
    Document,
    DocumentError,
    LineShape,
    PathShape,
    RectShape,
    ShapeError,
)

from .test_editor import EditorCase

WAVE = (0, 0), (20, 20), (40, 0), (60, 20), (80, 0)
CUT = LineShape((43, -200), (43, 200))


def bend(shape):
    """線のつなぎ目の、いちばん大きい折れ [°]。"""
    result = 0.0
    for chain in shape.chains:
        joints = list(zip(chain.curves, chain.curves[1:]))
        joints += [(chain.curves[-1], chain.curves[0])] if chain.closed else []
        for a, b in joints:
            (ax, ay), (bx, by) = a.direction(1), b.direction(0)
            result = max(result, abs(math.degrees(math.atan2(ax * by - ay * bx, ax * bx + ay * by))))
    return result


def apart(a, b):
    """aの線が、bの線から最も離れている距離。"""
    return max(min(d.distance(c.point(t / 4)) for d in b.curves) for c in a.curves for t in range(5))


class BezierTest(unittest.TestCase):
    def setUp(self):
        rng = random.Random(1)
        self.samples = [
            Bezier(*((rng.uniform(-50, 50), rng.uniform(-50, 50)) for _ in range(4))) for _ in range(40)
        ]

    def test_part_is_the_same_curve(self):
        rng = random.Random(2)
        for b in self.samples:
            low, high = sorted(rng.uniform(0, b.chain.length) for _ in range(2))
            ranges = (low, high), (high, low), (0, high), (low, b.chain.length)
            for span in (Span(b, *ends) for ends in ranges):
                cubic = span.cubic
                self.assertEqual((cubic.p0, cubic.p1), (span.p0, span.p1))
                far = max(min(c.distance(cubic.point(i / 20)) for c in span.curves) for i in range(21))
                self.assertLess(far, 0.01)

    def test_cut_curve_is_found_again(self):
        for b in self.samples:
            whole = Span.whole(b)
            self.assertEqual(segments_of(b.chain), (whole,))
            length = b.chain.length
            part = b.chain.sub(0.2 * length, 0.7 * length)
            (span,) = segments_of(part.reversed())
            self.assertAlmostEqual(span.s0, 0.7 * length)
            self.assertAlmostEqual(span.s1, 0.2 * length)
            for c, d in zip(span.curves, part.reversed().curves, strict=True):
                self.assertLess(dist(c.p0, d.p0) + dist(c.p1, d.p1), 1e-9)

    def test_missing_handles(self):
        straight = Bezier((0, 0), (0, 0), (10, 0), (10, 0))
        self.assertAlmostEqual(straight.chain.length, 10)
        half = Bezier((0, 0), (0, 0), (10, 10), (20, 0))
        self.assertAlmostEqual(math.degrees(math.atan2(*reversed(half.chain.curves[0].direction(0)))), 45, 3)
        moved = half.with_ends((1, 1), (20, 5))
        self.assertEqual((moved.c0, moved.c1), ((1, 1), (10, 15)))

    def test_nearly_straight_curve_stays_in_range(self):
        for size in (50, 5000):
            for k in (1e-3, 1e-5, 1e-7):
                b = Bezier((0, 0), (size / 3, size * k), (size / 2, size * k), (size, 0))
                PathShape(b.chain.curves)
                far = max(min(c.distance(b.point(i / 20)) for c in b.chain.curves) for i in range(21))
                self.assertLess(far, 0.2)

    def test_loop(self):
        loop = Bezier((0, 0), (30, 30), (-30, 30), (0, 0))
        self.assertGreater(loop.chain.length, 40)
        self.assertEqual(len(Bezier((1, 1), (1, 1), (1, 1), (1, 1)).chain.curves), 0)

    def test_moved_and_turned_part(self):
        for b in self.samples[:10]:
            span = Span(b, 3.0, b.chain.length)
            for m in (Motion.about((5, 5), 1.0, True), Motion(shift=7 + 3j), Motion(turn=2 + 0j)):
                new = span.transformed(m)
                self.assertLess(dist(new.p0, m(span.p0)) + dist(new.p1, m(span.p1)), 1e-6)

    def test_curve_through_circle_points_is_round(self):
        points = [(20 * math.cos(a), 20 * math.sin(a)) for a in (0, 1, 2.2, 3.5, 5)]
        for b in beziers_through(points, through_directions(points, True), True):
            for i in range(11):
                self.assertAlmostEqual(math.hypot(*b.point(i / 10)), 20, 1)


class CurveFileTest(unittest.TestCase):
    def read(self, **changes):
        shape = {"id": 1, "type": "path", "closed": False, **changes}
        text = json.dumps({"format": "trimdraft", "version": 1, "shapes": [shape]})
        return Document.from_json(text).shapes[0]

    def test_curve_of_older_drawing_looks_the_same(self):
        old = self.read(type="curve", points=[list(p) for p in WAVE])
        self.assertFalse(old.cubic)
        drawn = PathShape(tuple(smooth_through(WAVE)))
        self.assertLess(max(apart(old, drawn), apart(drawn, old)), 1e-3)
        self.assertNotIn("cubic", old.to_dict())
        self.assertGreater(apart(CurveShape(WAVE), drawn), 0.1)

    def test_segments(self):
        points = [0, 0, 0, 20, 30, 20, 30, 0]
        whole = self.read(segments=[["B", *points], ["L", 30, 0, 50, 0]])
        self.assertEqual(whole.to_dict()["segments"], [["B", *points], ["L", 30, 0, 50, 0]])
        length = whole.segments[0].length
        part = self.read(segments=[["B", *points, 5, length]])
        self.assertEqual(PathShape.from_dict(part.to_dict(), 1), part)
        self.assertAlmostEqual(part.chains[0].length, length - 5, 4)
        for bad in (
            [], ["B"], ["B", *points, 1], ["B", *points[:-1]], ["B", *points, 5, 5], ["B", *points, -1, 5],
            ["B", *points, 0, 1e5], ["B", *points, None, 5], ["B", *points[:-1], 1e9], ["B", *[1] * 8],
            [["B"], *points], {"B": 1}, ["C", *points],
        ):  # fmt: skip
            with self.subTest(bad), self.assertRaises(DocumentError):
                self.read(segments=[bad])


class SplitCurveTest(EditorCase):
    def curves(self):
        return [s for s in self.shapes if isinstance(s, PathShape)]

    def cut(self, *shapes, op="split"):
        self.load(*shapes)
        self.send("select_all")
        self.send(op)
        return self.curves()

    def check_grips(self, shape, limit=0.01):
        for i, (x, y) in enumerate(shape.grips):
            new = shape.with_grip(i, (x + 3, y + 4))
            self.assertLess(dist(new.grips[i], (x + 3, y + 4)), 1e-6)
            self.assertLess(bend(new), limit, i)

    def test_moving_points_after_split_keeps_curve_smooth(self):
        for curve in (CurveShape(WAVE), CurveShape(WAVE, True), CurveShape(WAVE, cubic=False)):
            parts = self.cut(curve, CUT)
            self.assertEqual(len(parts), 2)
            for part in parts:
                self.assertLess(apart(part, curve), 1e-6)  # 切っただけでは、形は変わらない
                self.check_grips(part)

    def test_points_stay_where_they_were(self):
        left, right = self.cut(CurveShape(WAVE), CUT)
        for part, points in ((left, WAVE[:3]), (right, WAVE[3:])):
            for p in points:
                self.assertLess(min(dist(p, q) for q in part.grips), 1e-6)
        self.assertEqual([p.describe().split()[1] for p in (left, right)], ["4点", "3点"])

    def test_join_restores_curve(self):
        for closed in (False, True):
            curve = CurveShape(WAVE, closed)
            parts = self.cut(curve, CUT)
            self.ed.selection = frozenset(s.id for s in parts)
            self.send("join")
            (whole,) = self.curves()
            self.assertEqual((whole.closed, len(whole.segments)), (closed, 5 if closed else 4))
            self.assertLess(max(apart(whole, curve), apart(curve, whole)), 1e-6)
            self.check_grips(whole)

    def test_trim_twice(self):
        curve = CurveShape(WAVE)
        self.load(curve, CUT, LineShape((25, -30), (25, 50)))
        self.tool("trim")
        self.click(*curve.chains[0].curves[0].point(0.5))
        self.click(*curve.chains[0].curves[-1].point(0.5))
        (left,) = self.curves()
        self.assertEqual([round(x, 5) for x in (left.chains[0].p0[0], left.chains[0].p1[0])], [25, 43])
        self.assertLess(apart(left, curve), 1e-6)
        self.check_grips(left)

    def test_trim_by_dragging_across(self):
        self.load(CurveShape(WAVE), CUT, LineShape((25, -30), (25, 50)))
        self.tool("trim")
        self.drag((10, 40), (10, -20))
        self.drag((70, 40), (70, -20))
        self.assertEqual(len(self.curves()[0].segments), 2)

    def test_explode_at_points(self):
        parts = self.cut(CurveShape(WAVE), op="explode")
        self.assertEqual([len(s.segments) for s in parts], [1] * 4)
        for part in parts:
            self.check_grips(part)

    def test_combine_keeps_curves(self):
        blob = CurveShape(((0, 0), (30, 30), (60, 0), (30, -20)), True)
        for op in ("union", "subtract", "intersect"):
            self.load(blob, RectShape((30, -40), 60, 80))
            self.send("select_all")
            self.send("combine", operation=op)
            (shape,) = self.shapes
            spans = [c for c in shape.segments if isinstance(c, Span)]
            self.assertTrue(spans)
            self.assertFalse([c for c in shape.segments if not isinstance(c, (Span, Line))])
            for i, (x, y) in enumerate(shape.grips):
                shape.with_grip(i, (x + 1, y + 1))

    def test_hole(self):
        self.load(RectShape((-50, -50), 200, 200), CurveShape(((0, 0), (30, 30), (60, 0), (30, -20)), True))
        blob = self.cut(CurveShape(((0, 0), (30, 30), (60, 0), (30, -20)), True), LineShape((-5, 0), (70, 0)))
        self.ed.selection = frozenset(s.id for s in blob)
        self.send("join")
        (blob,) = self.curves()
        self.load(RectShape((-50, -50), 200, 200), blob)
        self.send("select_all")
        self.send("combine", operation="subtract")
        (region,) = self.shapes
        self.assertEqual(region.kind, "region")
        i = next(i for i in range(len(region.grips)) if region.grip_kind(i) == "handle")
        x, y = region.grips[i]
        self.assertLess(bend(replace_outer(region.with_grip(i, (x + 2, y)))), 0.01)
        self.assertGreater(bend(replace_outer(region.with_grip_shifted(i, (x + 9, y + 9)))), 1)
        self.assertEqual(len(region.stems), 8)

    def test_corner_and_fillet_with_line(self):
        curve = CurveShape(WAVE)
        end = curve.chains[0].curves[-1]
        x, y = end.point(0.7)
        self.load(curve, LineShape((x + 30, y), (x + 5, y)))
        self.tool("corner")
        self.click(*end.point(0.2))
        self.click(x + 20, y)
        (shape,) = self.shapes
        self.assertEqual([type(c) for c in shape.segments], [Span] * 4 + [Line])
        self.assertLess(dist(shape.segments[-1].p0, (x, y)), 1e-6)
        self.tool("fillet")
        self.send("field", index=0, value=0.2)
        self.click(x, y)
        self.assertEqual([type(c) for c in self.shapes[0].segments], [Span] * 4 + [Arc, Line])

    def test_save_and_undo(self):
        self.cut(CurveShape(WAVE), CUT)
        again = Document.from_json(self.ed.export())
        self.assertEqual(again.shapes, self.shapes)
        for s, t in zip(again.shapes, self.shapes):
            self.assertEqual(s.curves, t.curves)
        self.send("undo")
        self.assertIsInstance(self.shapes[0], CurveShape)

    def test_radius_is_not_offered_for_curves(self):
        self.cut(CurveShape(WAVE), CUT)
        self.tool("dimension")
        self.click(20, 20)
        self.at("move", 20, 40)
        self.assertEqual([s.kind for s in self.shapes if s.is_note], [])


def replace_outer(region):
    """穴の輪郭だけ。"""
    return region.loops[1]


class HandleTest(EditorCase):
    def setUp(self):
        super().setUp()
        a = Span.whole(Bezier((0, 0), (0, 10), (10, 20), (20, 20)))
        b = Span.whole(Bezier((20, 20), (30, 20), (40, 10), (40, 0)))
        self.path = PathShape((a, b, Line((40, 0), (40, -20))))

    def grip(self, p):
        return min(range(len(self.path.grips)), key=lambda i: dist(self.path.grips[i], p))

    def test_opposite_handle_turns_together(self):
        new = self.path.with_grip(self.grip((30, 20)), (20, 25))
        self.assertLess(bend(new), 0.01)
        x, y = new.segments[0].cubic.c1  # 長さは変わらない
        self.assertAlmostEqual(x, 20)
        self.assertAlmostEqual(y, 10)

    def test_shift_makes_corner_and_smooths_it_again(self):
        i = self.grip((30, 20))
        corner = self.path.with_grip_shifted(i, (20, 30))
        self.assertAlmostEqual(bend(corner), 90, 1)
        self.assertEqual(corner.segments[0].cubic.c1, (10, 20))
        free = corner.with_grip(i, (25, 25))  # 角のままなら、片方だけが動く
        self.assertEqual(free.segments[0].cubic.c1, (10, 20))
        self.assertLess(bend(corner.with_grip_shifted(i, (25, 25))), 0.01)

    def test_handle_follows_straight_line(self):
        new = self.path.with_grip(self.grip((40, 10)), (47, 15))
        self.assertLess(bend(new), 0.01)
        self.assertEqual(new.segments[2], self.path.segments[2])
        self.assertAlmostEqual(new.segments[1].cubic.c1[1], 15)
        with self.assertRaises(ShapeError):
            self.path.with_grip(self.grip((40, 10)), (45, -5))

    def test_moving_line_turns_handle(self):
        new = self.path.with_grip(self.grip((40, -20)), (55, -20))
        self.assertLess(bend(new), 0.01)
        self.assertAlmostEqual(dist(new.segments[1].cubic.c1, (40, 0)), 10)

    def test_shift_pulls_handles_out_of_point(self):
        flat = PathShape((Line((0, 0), (20, 0)), Span.whole(Bezier((20, 0), (20, 0), (40, 10), (40, 0)))))
        new = flat.with_grip_shifted(1, (25, 5))
        self.assertEqual([c.cubic.points for c in new.segments][0], ((0, 0), (0, 0), (15, -5), (20, 0)))
        self.assertEqual(new.segments[1].cubic.c0, (25, 5))
        end = new.with_grip_shifted(2, (45, 5))
        self.assertEqual(end.segments[1].cubic.c1, (45, 5))
        lines = PathShape((Line((0, 0), (20, 0)), Line((20, 0), (20, 20))))
        self.assertEqual(lines.with_grip_shifted(1, (25, 5)), lines.with_grip(1, (25, 5)))

    def test_closed_loop(self):
        loop = PathShape((Span.whole(Bezier((0, 0), (30, 30), (-30, 30), (0, 0))),), True)
        self.assertEqual(len(loop.grips), 3)
        moved = loop.with_grip(0, (5, 5))
        self.assertEqual(moved.segments[0].cubic.points, ((5, 5), (35, 35), (-25, 35), (5, 5)))

    def test_drag_on_screen(self):
        self.load(self.path)
        self.send("select_all")
        overlay = self.ed.state()["overlay"]
        self.assertEqual(len(overlay["stems"]), 4)
        self.assertEqual([k for *_, k in overlay["grips"]].count("handle"), 4)
        self.at("down", 30, 20)
        self.at("move", 30, 30)
        self.assertEqual(len(self.ed.state()["overlay"]["stems"]), 4)
        self.at("up", 30, 30)
        self.assertLess(bend(self.shapes[0]), 0.01)
        self.drag((30, 30), (35, 15), shift=True)
        self.assertGreater(bend(self.shapes[0]), 10)


class BezierToolTest(EditorCase):
    def setUp(self):
        super().setUp()
        self.tool("bezier")

    def test_corner_and_smooth_points(self):
        self.click(0, 0)
        self.drag((40, 20), (60, 20))
        self.click(80, 0)
        self.click(80, -20)
        self.send("enter")
        (shape,) = self.shapes
        a, b, c = shape.segments
        self.assertEqual(a.cubic.points, ((0, 0), (0, 0), (20, 20), (40, 20)))
        self.assertEqual(b.cubic.points, ((40, 20), (60, 20), (80, 0), (80, 0)))
        self.assertEqual(c, Line((80, 0), (80, -20)))  # クリックだけの点どうしは直線
        self.assertEqual(len(pieces(shape.chains[0])), 3)

    def test_only_clicks_make_lines(self):
        for p in ((0, 0), (20, 0), (20, 20), (20, 20)):
            self.click(*p)
        self.assertEqual(self.shapes[0].segments, (Line((0, 0), (20, 0)), Line((20, 0), (20, 20))))

    def test_closing(self):
        self.drag((0, 0), (0, 20))
        self.drag((40, 0), (40, -20))
        self.click(0, 0)
        (shape,) = self.shapes
        self.assertTrue(shape.closed)
        self.assertLess(bend(shape), 0.01)
        self.click(0, 60)
        self.click(20, 60)
        self.click(0, 60)  # 面積がないので、閉じずに線のまま残す
        self.assertEqual([s.closed for s in self.shapes], [True, False])

    def test_drag_first_point_only_sets_handle(self):
        self.drag((0, 0), (10, 10))
        self.assertEqual((self.ed.tool.points, self.ed.tool.handles), ([(0, 0)], {0: (10, 10)}))
        self.assertEqual(self.ed.state()["overlay"]["stems"], [[0, 0, 10, 10], [0, 0, -10, -10]])
        self.at("move", 40, 0)
        (preview,) = self.ed.state()["overlay"]["preview"]
        self.assertFalse(preview["closed"])

    def test_undo_and_escape(self):
        self.drag((0, 0), (10, 10))
        self.drag((40, 0), (50, 10))
        self.send("undo")
        self.assertEqual((len(self.ed.tool.points), list(self.ed.tool.handles)), (1, [0]))
        self.click(40, 0)
        self.send("escape")
        self.assertEqual(self.shapes[0].segments[0].cubic.c1, (40, 0))
        self.assertEqual(self.ed.tool.points, [])
        self.click(0, 40)
        self.click(20, 40)
        self.send("enter")
        self.assertIsInstance(self.shapes[1], LineShape)  # 前の曲線のハンドルは残らない

    def test_shift_keeps_handle_straight(self):
        self.at("down", 0, 0)
        self.at("move", 20, 3, shift=True)
        self.at("up", 20, 3, shift=True)
        self.assertEqual(self.ed.tool.handles, {0: (20, 0)})

    def test_number_input(self):
        self.click(0, 0)
        self.at("move", 10, 0)
        self.send("field", index=0, value=30)
        self.send("confirm")
        self.at("move", 60, 30)
        self.assertEqual((self.ed.tool.points, self.ed.tool.handles), ([(0, 0), (30, 0)], {}))

    def test_circle_can_cut_curve(self):
        self.drag((0, 0), (20, 30))
        self.drag((60, 0), (80, 30))
        self.send("enter")
        self.ed.commit(self.ed.doc.add(CircleShape((0, 0), 20)))
        self.tool("trim")
        chain = self.shapes[0].chains[0]
        self.click(*chain.curves[0].point(0.5))
        self.assertAlmostEqual(math.hypot(*self.shapes[0].chains[0].p0), 20, 5)


if __name__ == "__main__":
    unittest.main()
