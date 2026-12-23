"""寸法・中心線・用紙のデータ。"""

import json
import math
import unittest
from dataclasses import replace

from trimdraft.geometry import Arc, Motion, dist
from trimdraft.model import (
    SCALES,
    AngularDim,
    CenterLine,
    CenterMark,
    CircleShape,
    Document,
    DocumentError,
    LinearDim,
    LineShape,
    PresetShape,
    RadialDim,
    RectShape,
    ShapeError,
    Sheet,
    Style,
)

SAMPLES = (
    LinearDim((0, 0), (30, 20), (10, 40), 0.0),
    LinearDim((0, 0), (30, 20), (10, 40), text="<>±0.1"),
    RadialDim((0, 0), (10, 0), (20, 20)),
    RadialDim((0, 0), (10, 0), (3, 3), False),
    AngularDim((0, 0), (30, 0), (0, 0), (20, 20), (20, 5)),
    CenterMark((5, 5), (15, 5)),
    CenterLine((0, 0), (0, 40), (20, 0), (20, 40)),
)


def document(*shapes, sheet=None):
    doc = Document(sheet=sheet or Sheet())
    for s in shapes:
        doc = doc.add(s)
    return doc


def tips(note):
    """矢印の先端と、矢印の向き。"""
    result = []
    for head in note.marks.heads:
        a, b, _ = head.outline.curves
        back = (a.p0[0] + b.p1[0]) / 2, (a.p0[1] + b.p1[1]) / 2
        n = dist(back, a.p1)
        result.append((a.p1, ((a.p1[0] - back[0]) / n, (a.p1[1] - back[1]) / n)))
    return result


class NoteCase(unittest.TestCase):
    def near(self, a, b, places=9):
        self.assertEqual(len(a), len(b))
        for x, y in zip(a, b):
            self.assertAlmostEqual(x, y, places)


class LinearDimTest(NoteCase):
    def test_direction(self):
        for axis, label in ((None, "50"), (0.0, "30"), (math.pi / 2, "40")):
            self.assertEqual(LinearDim((0, 0), (30, 40), (0, 60), axis).label, label)

    def test_marks(self):
        dim = LinearDim((0, 0), (50, 10), (20, 30), 0.0)
        left, right, line = dim.marks.lines
        # 補助線は図形から1mm離れ、寸法線を2mm越える
        self.near((*left.p0, *left.p1), (0, 1, 0, 32))
        self.near((*right.p0, *right.p1), (50, 11, 50, 32))
        self.near((*line.p0, *line.p1), (0, 30, 50, 30))
        (a, u), (b, v) = tips(dim)
        self.near((*a, *u, *b, *v), (0, 30, -1, 0, 50, 30, 1, 0))
        (text,) = dim.marks.texts
        self.near((*text.at, text.height, text.angle), (25, 31, 3.5, 0))

    def test_no_extension_line_when_dimension_is_on_the_shape(self):
        self.assertEqual(len(LinearDim((0, 0), (50, 0), (20, 0.5)).marks.lines), 1)

    def test_text_reads_from_below_or_right(self):
        for p, angle in (
            ((40, 0), 0), ((-40, 0), 0), ((0, 40), 90), ((0, -40), 90),
            ((30, 30), 45), ((-30, -30), 45), ((-30, 30), -45), ((30, -30), -45),
        ):  # fmt: skip
            with self.subTest(p):
                (text,) = LinearDim((0, 0), p, (0, 0)).marks.texts
                self.assertAlmostEqual(math.degrees(text.angle), angle)
                # 文字は線の上側（垂直なら左側）にある
                mx, my = p[0] / 2, p[1] / 2
                up = -math.sin(text.angle), math.cos(text.angle)
                self.near(text.at, (mx + up[0], my + up[1]))

    def test_narrow(self):
        """矢印が入らなければ外側から指し、文字も外に出す。"""
        dim = LinearDim((0, 0), (5, 0), (2, 10))
        (a, u), (b, v) = tips(dim)
        self.near((*a, *u, *b, *v), (0, 10, 1, 0, 5, 10, -1, 0))
        (text,) = dim.marks.texts
        self.assertGreater(text.at[0] - text.width / 2, 5 + 3)
        line = dim.marks.lines[-1]
        self.assertLess(line.p0[0], -3)
        self.assertGreaterEqual(line.p1[0], text.at[0] + text.width / 2 - 1e-9)

    def test_text_is_pulled_out(self):
        """寸法線を測る範囲の外へ動かすと、文字もそちらに付いていく。"""
        for x, side in ((90, 1), (-40, -1)):
            dim = LinearDim((0, 0), (50, 0), (x, 10))
            (text,) = dim.marks.texts
            self.near(text.at, (x, 11))
            line = dim.marks.lines[-1]
            end = line.p1 if side > 0 else line.p0
            self.assertAlmostEqual(end[0], x + side * text.width / 2)

    def test_text_override(self):
        dim = LinearDim((0, 0), (12.3456, 0), (0, 5), text="2×<>±0.1")
        self.assertEqual(dim.label, "2×12.35±0.1")
        self.assertEqual(dim.with_measure(0, " <> ").text, "")
        self.assertEqual(dim.with_measure(0, "").label, "12.35")
        self.assertEqual(dim.with_measure(0, "M10").label, "M10")
        for bad in ("a\nb", "x" * 101):
            with self.assertRaises(ShapeError):
                dim.with_measure(0, bad)

    def test_unit(self):
        """尺度1:2では、紙の上で同じ大きさになるように2倍で描く。"""
        dim = LinearDim((0, 0), (100, 0), (50, 20), unit=2.0)
        (text,) = dim.marks.texts
        self.near((text.height, *text.at), (7, 50, 22))
        self.near(dim.marks.lines[0].p0, (0, 2))
        self.assertEqual(dim.label, "100")

    def test_distance_includes_text(self):
        dim = LinearDim((0, 0), (50, 0), (25, 20))
        (text,) = dim.marks.texts
        self.assertEqual(dim.distance((text.at[0], text.at[1] + 1.7)), 0)
        self.assertAlmostEqual(dim.distance((25, 21 + 3.5 + 2)), 2)
        self.assertGreaterEqual(dim.bbox[3], 24.5 - 1e-9)

    def test_invalid(self):
        for args in (
            ((0, 0), (0, 0), (5, 5)),
            ((0, 0), (0, 10), (5, 5), 0.0),
            ((0, 0), (math.nan, 10), (5, 5)),
            ((0, 0), (1e9, 10), (5, 5)),
        ):
            with self.subTest(args), self.assertRaises(ShapeError):
                LinearDim(*args)


class RadialDimTest(NoteCase):
    def test_inside(self):
        dim = RadialDim((10, 10), (40, 10), (20, 10))
        self.assertEqual(dim.label, "φ60")
        (line,) = dim.marks.lines
        self.near((*line.p0, *line.p1), (-20, 10, 40, 10))
        self.near([v for tip, u in tips(dim) for v in (*tip, *u)], (40, 10, 1, 0, -20, 10, -1, 0))

    def test_outside(self):
        dim = RadialDim((0, 0), (10, 0), (0, 30))
        (line,), (text,) = dim.marks.lines, dim.marks.texts
        self.near((*line.p0, *line.p1), (0, -10, 0, 30 + text.width / 2))
        self.assertAlmostEqual(math.degrees(text.angle), 90)

    def test_small_circle_is_pointed_from_outside(self):
        dim = RadialDim((0, 0), (2, 0), (20, 0))
        (line,) = dim.marks.lines
        self.near(line.p0, (2, 0))
        ((tip, u),) = tips(dim)
        self.near((*tip, *u), (2, 0, -1, 0))

    def test_radius(self):
        dim = RadialDim((0, 0), (30, 0), (0, 15), False)
        self.assertEqual(dim.label, "R30")
        (line,) = dim.marks.lines
        self.near((*line.p0, *line.p1), (0, 0, 0, 30))
        self.assertEqual(len(dim.marks.heads), 1)

    def test_text_does_not_overlap_center_or_edge(self):
        for x in (1, 10, 29, 31, 60):
            dim = RadialDim((0, 0), (30, 0), (x, 0), False)
            (text,) = dim.marks.texts
            left, right = text.at[0] - text.width / 2, text.at[0] + text.width / 2
            self.assertTrue(0 <= left and right <= 30 - 3 or left >= 30 + 3, (x, left, right))

    def test_at_center(self):
        self.assertEqual(RadialDim((0, 0), (30, 0), (0, 0)).label, "φ60")


class AngularDimTest(NoteCase):
    def test_four_sectors(self):
        """交わる2本の線では、置いた側の角を測る。"""
        a, b = ((-10, 0), (30, 0)), ((-5, -5), (20, 20))
        for at, label in (((20, 5), "45°"), ((0, 20), "135°"), ((-20, -5), "45°"), ((0, -20), "135°")):
            dim = AngularDim(*a, *b, at)
            self.assertEqual(dim.label, label)
            (arc,) = dim.marks.lines[-1].curves
            self.assertIsInstance(arc, Arc)
            angle = math.atan2(at[1], at[0])
            self.assertLessEqual(arc.param(angle), 1)

    def test_arrows_touch_both_lines(self):
        dim = AngularDim((0, 0), (30, 0), (0, 0), (0, 30), (15, 15))
        r = math.hypot(15, 15)
        (a, u), (b, v) = tips(dim)
        self.near((*a, *b), (r, 0, 0, r))
        self.assertLess(u[1], -0.9)
        self.assertLess(v[0], -0.9)

    def test_extension_lines_start_where_the_line_ends(self):
        dim = AngularDim((10, 0), (30, 0), (0, 10), (0, 60), (40, 10))
        self.near(dim.center, (0, 0))
        *extensions, _ = dim.marks.lines
        (line,) = extensions  # 縦の線は寸法線より長いので、補助線がいらない
        r = math.hypot(40, 10)
        self.near((*line.p0, *line.p1), (31, 0, r + 2, 0))

    def test_narrow_angle_and_text_position(self):
        for p, r in (((30, 2), 25), ((30, 15), 25), ((-30, 1), 40)):
            dim = AngularDim((0, 0), (30, 0), (0, 0), p, (r * 0.9998, 0.5))
            (arc,), (text,) = dim.marks.lines[-1].curves, dim.marks.texts
            # 文字は円弧に重ならない
            for k in range(21):
                q = arc.point(k / 20)
                self.assertGreater(text.distance(q), 0.3, (p, k))

    def test_text_below_the_arc(self):
        """円弧の内側に文字が来るときも、円弧に重ならない。"""
        dim = AngularDim((-30, 0), (30, 0), (-30, -30), (30, 30), (0, -14))
        (arc,), (text,) = dim.marks.lines[-1].curves, dim.marks.texts
        self.assertGreater(text.at[1], -14)
        self.assertLess(min(text.distance(arc.point(k / 40)) for k in range(41)), 2)
        self.assertGreater(min(text.distance(arc.point(k / 40)) for k in range(41)), 0.9)

    def test_narrow_angle(self):
        """矢印が入らなければ外側から指し、文字は横書きで外に置く。"""
        dim = AngularDim((0, 0), (30, 0), (0, 0), (30, 5), (30, 2))
        (_, u), (_, v) = tips(dim)
        self.assertGreater(u[1], 0.9)
        self.assertLess(v[1], -0.9)
        (arc,), (text,) = dim.marks.lines[-1].curves, dim.marks.texts
        self.assertGreater(abs(arc.sweep) * arc.radius, 5 + 6)
        self.assertEqual(text.angle, 0)
        self.assertGreater(text.at[0] - text.width / 2, arc.radius)

    def test_parallel(self):
        with self.assertRaises(ShapeError):
            AngularDim((0, 0), (30, 0), (0, 10), (30, 10), (5, 5))


class CenterTest(NoteCase):
    def test_mark(self):
        mark = CenterMark((5, 5), (15, 5))
        self.near(mark.bbox, (-8, -8, 18, 18))
        for line in mark.marks.lines:
            self.assertEqual(line.p0, (5, 5))

    def test_line_between_sides(self):
        line = CenterLine((0, 0), (0, 40), (20, 0), (20, 40))
        self.near(line.bbox, (10, -3, 10, 43))
        # 長さが違っても、2本の線の真ん中を通り、長い方に合わせる
        self.near(CenterLine((0, 0), (0, 40), (20, 10), (20, 20)).bbox, (10, -3, 10, 43))
        self.near(CenterLine((0, 10), (0, 20), (20, 0), (20, 40)).bbox, (10, -3, 10, 43))

    def test_invalid(self):
        with self.assertRaises(ShapeError):
            CenterMark((5, 5), (5, 5))
        with self.assertRaises(ShapeError):
            CenterLine((0, 0), (0, 40), (20, 40), (20, 0))


class CommonTest(NoteCase):
    def test_saved_and_loaded(self):
        doc = document(*SAMPLES, sheet=Sheet("A4", scale="1:2")).with_sheet(Sheet("A4", scale="1:2"))
        loaded = Document.from_json(doc.to_json())
        self.assertEqual(loaded, doc)
        self.assertEqual({s.unit for s in loaded.shapes}, {2.0})

    def test_broken_files(self):
        for i, note in enumerate(SAMPLES):
            data = json.loads(document(note).to_json())
            for key in data["shapes"][0]:
                if key in ("id", "type", "axis"):
                    continue
                for bad in (None, 3 if key == "text" else "x", [1], {}):
                    broken = json.loads(json.dumps(data))
                    broken["shapes"][0][key] = bad
                    with self.subTest((i, key, bad)), self.assertRaises(DocumentError):
                        Document.from_json(json.dumps(broken))
        data = json.loads(document(SAMPLES[0]).to_json())
        data["shapes"][0]["axis"] = "x"
        with self.assertRaises(DocumentError):
            Document.from_json(json.dumps(data))

    def test_transformed_marks(self):
        """回転と移動では、描かれる線も同じように動き、値は変わらない。"""
        for motion in (Motion.about((3, 4), 0.7), Motion(shift=5 + 6j), Motion.about((1, 1), 0, True)):
            for note in SAMPLES:
                new = note.placed(motion)
                self.assertEqual(getattr(new, "label", ""), getattr(note, "label", ""))
                if isinstance(note, CenterMark):
                    continue  # 十字は、回しても縦と横のまま
                for a, b in zip(note.marks.lines[:1], new.marks.lines[:1]):
                    ends = {tuple(round(v, 6) for v in q) for q in (motion(a.p0), motion(a.p1))}
                    self.assertEqual(ends, {tuple(round(v, 6) for v in q) for q in (b.p0, b.p1)})

    def test_notes_have_no_arrows_or_fill(self):
        style = Style(stroke=None, fill="#ff0000", hatch="right", start="dot", end="arrow", width=0.5)
        for note in SAMPLES:
            new = note.with_style(style).style
            self.assertEqual(new, Style(width=0.5))


class FollowTest(NoteCase):
    """図形を変えると、付けた寸法も一緒に変わる。"""

    def setUp(self):
        self.rect = RectShape((0, 0), 50, 30)
        self.doc = document(
            self.rect,
            CircleShape((25, 15), 5),
            LineShape((80, 0), (80, 30)),
            LinearDim((0, 30), (50, 30), (20, 40)),  # 4: 矩形の幅
            LinearDim((50, 0), (80, 0), (60, -10)),  # 5: 矩形と線の間
            RadialDim((25, 15), (30, 15), (40, 15)),  # 6
            CenterMark((25, 15), (30, 15)),  # 7
            LinearDim((0, 0), (25, 15), (10, -5), 0.0),  # 8: 矩形の角と円の中心の間
            LinearDim((200, 0), (250, 0), (220, 10)),  # 9: どこにも付いていない
        )

    def carried(self, ids, motion):
        return {s.id: s for s in self.doc.carried(ids, motion)}

    def test_resize(self):
        new = self.doc.get(1).with_grip(5, (70, 0))
        notes = {n.id: n for n in self.doc.followers([new])}
        self.assertEqual(set(notes), {4, 5})
        self.assertEqual(notes[4].label, "70")
        self.assertEqual(notes[4].at, (30, 40))  # 図形からの距離は変わらない
        self.assertEqual((notes[5].p0, notes[5].p1, notes[5].label), ((70, 0), (80, 0), "10"))

    def test_radius(self):
        new = replace(self.doc.get(2), radius=8)
        notes = {n.id: n for n in self.doc.followers([new])}
        self.assertEqual(set(notes), {6, 7})
        self.assertEqual(notes[6].label, "φ16")
        self.assertEqual(notes[6].at, (43, 15))  # 円周から文字までの距離は変わらない
        self.assertEqual(notes[7].edge, (33, 15))

    def test_text_inside_circle_stays_inside(self):
        dim = RadialDim((0, 0), (10, 0), (5, 0))
        doc = document(CircleShape((0, 0), 10), dim)
        (new,) = doc.followers([CircleShape((0, 0), 20, id=1)])
        self.assertEqual(new.at, (10, 0))

    def test_move_one_shape(self):
        moved = self.carried({1}, Motion(shift=10 + 0j))
        self.assertEqual(set(moved), {1, 4, 5, 8})
        self.assertEqual(moved[1], replace(self.doc.get(1), corner=(10, 0)))
        self.assertEqual((moved[4].p0, moved[4].at), ((10, 30), (30, 40)))
        self.assertEqual((moved[5].p0, moved[5].p1), ((60, 0), (80, 0)))
        self.assertEqual((moved[8].p0, moved[8].p1), ((10, 0), (25, 15)))

    def test_hole_in_the_middle(self):
        """板の中心と穴の中心が重なっていても、寸法は穴に付いている。"""
        moved = self.carried({2}, Motion(shift=4 + 0j))
        self.assertEqual(set(moved), {2, 6, 7, 8})
        self.assertEqual((moved[8].p0, moved[8].p1), ((0, 0), (29, 15)))
        moved = self.carried({2}, Motion.about((25, 15), 1.0))
        self.assertEqual(moved[6].label, "φ10")

    def test_move_two_shapes_together(self):
        moved = self.carried({1, 2}, Motion(shift=0 + 5j))
        self.assertEqual((moved[8].p0, moved[8].p1, moved[8].at), ((0, 5), (25, 20), (10, 0)))
        self.assertEqual(moved[7].center, (25, 20))

    def test_move_everything(self):
        moved = self.carried(self.doc.ids, Motion(shift=1 + 2j))
        for s in self.doc.shapes:
            self.assertEqual(moved[s.id], s.moved(1, 2))

    def test_rotate(self):
        moved = self.carried({1}, Motion.about((25, 15), math.pi / 2))
        self.assertEqual(set(moved), {1, 4, 5, 8})
        self.assertEqual(moved[4].label, "50")
        self.near((*moved[4].p0, *moved[4].p1), (10, -10, 10, 40))

    def test_axis_turns_with_the_shape(self):
        doc = document(RectShape((0, 0), 40, 30), LinearDim((0, 0), (40, 30), (20, 50), 0.0))
        _, dim = doc.carried({1}, Motion.about((0, 0), math.pi / 2))
        self.assertEqual(dim.label, "40")

    def test_dimension_alone_slides(self):
        """寸法だけを動かすと、寸法線の位置だけが変わる。"""
        moved = self.carried({4}, Motion(shift=3 + 4j))
        self.assertEqual(moved, {4: replace(self.doc.get(4), at=(23, 44))})

    def test_dimension_of_another_shape_is_not_detached(self):
        moved = self.carried({2, 4}, Motion(shift=3 + 4j))
        self.assertEqual((moved[4].p0, moved[4].at), ((0, 30), (23, 44)))

    def test_free_dimension_moves_with_selected_shapes(self):
        moved = self.carried({2, 9}, Motion(shift=3 + 4j))
        self.assertEqual(moved[9], self.doc.get(9).moved(3, 4))

    def test_notes_alone_do_not_turn(self):
        self.assertEqual(self.carried({4, 7}, Motion.about((0, 0), 1.0)), {})
        self.assertEqual(self.carried({7}, Motion(shift=1 + 0j))[7].center, (26, 15))

    def test_note_on_unmoved_shape_stays(self):
        """重なった図形のうち、動かない方にも付いているとみなせる寸法は動かさない。"""
        doc = document(self.rect, self.rect, LinearDim((0, 0), (50, 0), (20, -10)))
        self.assertEqual([s.id for s in doc.carried({2}, Motion(shift=5 + 0j))], [2])

    def test_midpoint_only(self):
        """中点だけに付いた寸法も、その図形と一緒に動く。"""
        doc = document(LineShape((0, 0), (20, 0)), LinearDim((10, 0), (10, 30), (5, 15)))
        _, dim = doc.carried({1}, Motion(shift=0 + 4j))
        self.assertEqual((dim.p0, dim.p1), ((10, 4), (10, 34)))

    def test_changed_number_of_points(self):
        """角丸を最大にして図形の点の数が変わっても、寸法は別の点に付かない。"""
        shape = PresetShape("round_rect", (0, 0), 60, 40)
        points = [p for p, _ in shape.snap_points]
        for p in points[:-1]:
            doc = document(shape, LinearDim(p, (p[0] + 100, p[1]), (p[0] + 50, p[1] + 5)))
            new = doc.get(1).with_grip(8, (0, 0))
            self.assertLess(len(new.snap_points), len(points))
            self.assertEqual(doc.followers([new]), [])

    def test_selected_with_its_shape(self):
        """隣の図形にも触れている寸法を、図形と一緒に選んで動かす。"""
        doc = document(
            RectShape((0, 0), 60, 40), RectShape((60, 0), 20, 20), LinearDim((0, 0), (60, 0), (30, -10))
        )
        moved = doc.carried({1, 3}, Motion(shift=0 - 5j))
        self.assertEqual([s.id for s in moved], [1, 3])
        self.assertEqual((moved[1].p0, moved[1].p1), ((0, -5), (60, -5)))

    def test_shared_corner(self):
        """両端とも動く図形の点なら、片方が隣の図形と重なっていても、一緒に動く。"""
        doc = document(self.rect, RectShape((50, 0), 20, 20), LinearDim((0, 0), (50, 0), (20, -10)))
        _, dim = doc.carried({1}, Motion(shift=0 - 5j))
        self.assertEqual((dim.p0, dim.p1), ((0, -5), (50, -5)))

    def test_shared_point_of_unmoved_shapes(self):
        """動く図形が触れているだけの点は、動かさない。"""
        doc = document(
            LineShape((0, 0), (0, 10)), LineShape((20, 0), (20, 10)), LineShape((20, 0), (40, 0)),
            LinearDim((0, 0), (20, 0), (5, -5)),
        )  # fmt: skip
        self.assertEqual([s.id for s in doc.carried({3}, Motion(shift=5 + 0j))], [3])

    def test_lost_point_moves_along(self):
        """角を丸めて図形の点ではなくなった位置も、もう一方の端と一緒に動く。"""
        doc = document(LineShape((0, 0), (0, 10)), LinearDim((0, 0), (50, 0), (20, -10)))
        _, dim = doc.carried({1}, Motion(shift=5 + 5j))
        self.assertEqual((dim.p0, dim.p1, dim.at), ((5, 5), (55, 5), (25, -5)))

    def test_center_mark_of_unmoved_circle_stays(self):
        self.assertNotIn(7, self.carried({1, 7}, Motion(shift=5 + 0j)))

    def test_dimension_stays_when_it_would_collapse(self):
        doc = document(
            LineShape((0, 0), (0, 10)), LineShape((20, 0), (20, 10)), LinearDim((0, 0), (20, 0), (5, -5))
        )
        self.assertEqual([s.id for s in doc.carried({2}, Motion(shift=-20 + 0j))], [2])

    def test_angle_follows_one_line(self):
        """離れた2本の線でも、片方を動かした後の本当の角度を示す。"""
        a, b = LineShape((10, 0), (40, 0)), LineShape((10, 10), (30, 30))
        doc = document(a, b, AngularDim(a.p0, a.p1, b.p0, b.p1, (25, 10)))
        self.assertEqual(doc.get(3).label, "45°")
        (dim,) = doc.followers([replace(doc.get(2), p1=(10, 30))])
        self.assertEqual(dim.label, "90°")
        self.assertAlmostEqual(dist(dim.center, dim.at), dist(doc.get(3).center, doc.get(3).at))

    def test_partial_contact_moves_free_point(self):
        """円弧の中心のように、図形の点ではない点も一緒に動く。"""
        box = PresetShape("round_rect", (0, 0), 60, 40)
        arc = next(c for c in box.curves if isinstance(c, Arc))
        doc = document(box, RadialDim(arc.center, arc.p0, (50, 50), False))
        _, dim = doc.carried({1}, Motion(shift=7 + 0j))
        self.assertEqual(dim.label, doc.get(2).label)
        self.assertAlmostEqual(dim.center[0], arc.center[0] + 7)


class SheetTest(NoteCase):
    def test_bounds(self):
        for sheet, bounds in (
            (Sheet(), None),
            (Sheet("A4"), (0, 0, 297, 210)),
            (Sheet("A4", False), (0, 0, 210, 297)),
            (Sheet("A3", scale="1:2"), (0, 0, 840, 594)),
            (Sheet("A4", scale="2:1", x=10, y=20), (10, 20, 158.5, 125)),
        ):
            self.assertEqual(sheet.bounds, bounds)
            self.assertEqual(Document(sheet=sheet).bounds, bounds)

    def test_marks_stay_on_the_paper(self):
        long = "図" * 60
        for sheet in (Sheet("A4", title=long), Sheet("A4", False, "1:5", 3, 4), Sheet("A3", scale="5:1")):
            x0, y0, x1, y1 = sheet.bounds
            texts = [t for _, marks in sheet.marks for t in marks.texts]
            self.assertEqual(len(texts), 7 + 1 + bool(sheet.title))  # 見出しと、尺度の値
            for _, marks in sheet.marks:
                for box in [c.bbox for chain in marks.lines for c in chain.curves]:
                    self.assertTrue(x0 <= box[0] and y0 <= box[1] and box[2] <= x1 and box[3] <= y1)
            fx0, fy0, fx1, fy1 = sheet.frame
            for x, y in (p for t in texts for p in t.corners):
                self.assertTrue(fx0 <= x <= fx1 and fy0 <= y <= fy1)

    def test_around(self):
        box = (100, 100, 200, 160)
        for sheet in (Sheet("A4"), Sheet("A3", scale="1:2"), Sheet("A4", False)):
            sheet = sheet.around(box)
            x0, y0, x1, y1 = sheet.frame
            step = 5 * sheet.unit
            self.assertLessEqual(abs((x0 + x1) / 2 - 150), step / 2 + 1e-9)
            self.assertGreaterEqual(box[1], y0 + 24 * sheet.unit)  # 表題欄にかからない
            self.assertTrue(sheet.holds(box))
            self.assertEqual((sheet.x % step, sheet.y % step), (0, 0))
        tall = Sheet("A4").around((0, 0, 50, 160))  # 中央に置くと、表題欄にかかる高さ
        self.assertGreaterEqual(0, tall.frame[1] + 24)
        self.assertFalse(Sheet("A4").holds((0, 0, 280, 100)))
        self.assertFalse(Sheet("A4").holds((0, 0, 100, 195)))
        self.assertEqual((Sheet("A4", x=5).around(None).x, Sheet(x=5).around(box).x), (0, 0))

    def test_center_mark_avoids_the_title_block(self):
        for sheet, top in ((Sheet("A4"), 10), (Sheet("A3"), 15), (Sheet("A4", False), 10)):
            x = sheet.bounds[2] / 2
            lines = [c for chain in sheet.marks[0][1].lines for c in chain.curves]
            (mark,) = [c for c in lines if c.p0 == (x, 0)]
            self.assertEqual(mark.p1, (x, top))

    def test_scale_changes_notes(self):
        doc = document(self.shape(), LinearDim((0, 0), (50, 0), (20, 10)))
        doc = doc.with_sheet(Sheet("A4", scale="1:10"))
        self.assertEqual(doc.get(2).unit, 10)
        self.assertEqual(doc.add(self.shape()).remove([1]).sheet, doc.sheet)
        self.assertEqual(doc.substitute({1: [self.shape()]}).sheet, doc.sheet)

    @staticmethod
    def shape():
        return RectShape((0, 0), 50, 30)

    def test_invalid(self):
        for bad in (
            {"size": "B4"}, {"size": ["A4"]}, {"landscape": 1}, {"scale": "1:3"}, {"scale": None},
            {"x": "0"}, {"y": math.nan}, {"title": 5}, {"title": "a\nb"}, {"number": "x" * 101},
        ):  # fmt: skip
            with self.subTest(bad), self.assertRaises(ValueError):
                Sheet(**bad)
            data = json.loads(Document().to_json()) | {"sheet": bad}
            with self.assertRaises(DocumentError):
                Document.from_json(json.dumps(data))
        data = json.loads(Document().to_json()) | {"sheet": []}
        with self.assertRaises(DocumentError):
            Document.from_json(json.dumps(data))

    def test_scales_get_smaller(self):
        units = [Sheet(scale=s).unit for s in SCALES]
        self.assertEqual(units, sorted(units))
        self.assertIn(1, units)

    def test_old_file(self):
        data = json.loads(document(self.shape()).to_json())
        self.assertNotIn("sheet", data)
        self.assertEqual(Document.from_json(json.dumps(data)).sheet, Sheet())


class MeasureTest(NoteCase):
    """選んだ図形の寸法を、数値で変える。"""

    def test_measures(self):
        line = LineShape((10, 10), (13, 14))
        self.assertEqual([round(v, 6) for _, _, v in line.measures], [5, 53.130102])
        self.near(line.with_measure(0, 10).p1, (16, 18))
        self.near(line.with_measure(1, 90).p1, (10, 15))
        self.assertEqual(line.with_measure(1, 90).p1[0], 10)
        rect = RectShape((5, 5), 20, 10, style=Style(width=1))
        self.assertEqual(rect.with_measure(0, 30), replace(rect, width=30))
        self.assertEqual(rect.with_measure(1, 30), replace(rect, height=30))
        self.assertEqual(CircleShape((0, 0), 5).with_measure(0, 30), CircleShape((0, 0), 15))

    def test_arc(self):
        from trimdraft.model import ArcShape

        for sweep in (1.0, -1.0):
            arc = ArcShape((0, 0), 10, 0.5, sweep)
            self.assertEqual(arc.with_measure(0, 20).radius, 20)
            self.assertAlmostEqual(arc.with_measure(1, 90).sweep, math.copysign(math.pi / 2, sweep))
            with self.assertRaises(ShapeError):
                arc.with_measure(1, 361)

    def test_preset(self):
        box = PresetShape("round_rect", (0, 0), 40, 20, math.radians(30))
        corner = box.grips[0]
        for index in (0, 1):
            new = box.with_measure(index, 60)
            self.near(new.grips[0], corner)  # 左下の角は動かない
            self.assertEqual(new.measures[index][2], 60)
        turned = box.with_measure(2, 75)
        self.assertEqual((turned.center, round(math.degrees(turned.angle), 9)), ((0, 0), 75))

    def test_positive(self):
        for shape in (
            LineShape((0, 0), (5, 0)), RectShape((0, 0), 5, 5), CircleShape((0, 0), 5),
            PresetShape("round_rect", (0, 0), 40, 20),
        ):  # fmt: skip
            for value in (0, -5):
                with self.subTest((shape, value)), self.assertRaises(ShapeError):
                    shape.with_measure(0, value)
        self.assertEqual(LineShape((0, 0), (5, 0)).with_measure(1, 180).p1, (-5, 0))


if __name__ == "__main__":
    unittest.main()
