"""製図のツール: 寸法、中心線、ハッチング、用紙、数値入力。"""

import json
import math
import unittest

from tests.test_editor import EditorCase
from trimdraft.editor import EventError
from trimdraft.geometry import Arc, Line
from trimdraft.model import (
    AngularDim,
    ArcShape,
    CenterLine,
    CenterMark,
    CircleShape,
    CurveShape,
    LinearDim,
    LineShape,
    PathShape,
    PresetShape,
    RadialDim,
    RectShape,
    RegionShape,
    Style,
)

THIN = Style(width=0.18)
CHAIN = Style(width=0.18, dash="chain")


class DraftCase(EditorCase):
    @property
    def last(self):
        return self.shapes[-1]

    @property
    def state(self):
        return self.ed.state()

    def fields(self):
        return {f["label"]: f["value"] for f in self.state["fields"]}

    def enter(self, *values):
        """入力欄に順に値を入れて、Enterで確定する。"""
        for i, value in enumerate(values):
            if value is not None:
                self.send("field", index=i, value=value)
        self.send("confirm")

    def preview(self):
        return self.ed.tool.overlay().preview

    def problem(self):
        return self.state["overlay"]["label"]


class DimensionToolTest(DraftCase):
    def setUp(self):
        super().setUp()
        self.load(
            RectShape((0, 0), 60, 40),
            CircleShape((20, 20), 8),
            LineShape((80, 0), (110, 30)),
            ArcShape((130, 0), 20, 0, math.pi / 2),
        )
        self.tool("dimension")

    def test_edge(self):
        self.click(30, 40)
        self.assertEqual(len(self.shapes), 4)
        self.click(31, 52)
        self.assertEqual(self.last, LinearDim((60, 40), (0, 40), (30, 50), id=5, style=THIN))
        self.assertEqual(self.ed.tool.picks, [])
        self.assertEqual(self.ed.tool.name, "dimension")  # 続けて付けられる

    def test_preview_before_placing(self):
        self.at("move", 30, 40)
        self.assertEqual([s.kind for s in self.preview()], ["line", "dim_linear"])
        self.click(30, 40)
        self.at("move", 30, 55)
        self.assertEqual(self.preview()[-1].at, (30, 55))
        self.assertTrue(self.send("escape") is None and not self.ed.tool.picks)
        self.assertEqual((self.ed.tool.name, len(self.shapes)), ("dimension", 4))

    def test_circle_and_arc(self):
        self.click(20 + 8 * math.cos(1), 20 + 8 * math.sin(1))
        self.click(70, 60)
        self.assertEqual(self.last, RadialDim((20, 20), (28, 20), (70, 60), id=5, style=THIN))
        self.click(130 + 20 * math.cos(0.5), 20 * math.sin(0.5))
        self.click(160, 20)
        self.assertEqual((self.last.label, self.last.diameter), ("R20", False))

    def test_large_arc_is_diameter(self):
        self.load(ArcShape((0, 0), 20, 0, 4))
        self.tool("dimension")
        self.click(20 * math.cos(1), 20 * math.sin(1))
        self.click(40, 40)
        self.assertEqual(self.last.label, "φ40")

    def test_two_points_follow_the_side(self):
        for at, label in (((30, 60), "60"), ((-20, 20), "40"), ((80, 60), "72.11"), ((90, 20), "40")):
            self.click(0, 0)
            self.click(60, 40)
            self.click(*at)
            self.assertEqual(self.last.label, label, at)
        self.click(0, 0)
        self.click(60, 40)
        self.click(30, 60, shift=True)
        self.assertEqual(self.last.label, "72.11")

    def test_oblique_edge(self):
        self.click(95, 15)
        self.click(95, 50)
        self.assertEqual((self.last.label, self.last.axis), ("30", 0.0))
        self.click(95, 15)
        self.click(70, 40)
        self.assertEqual(self.last.label, "42.43")

    def test_edge_to_center(self):
        """縁から穴の中心までの距離。円は、線をクリックしても中心を選んでもよい。"""
        for p in ((20, 20), (20 + 8 * math.cos(1), 20 + 8 * math.sin(1))):
            self.click(0, 10)
            self.click(*p)
            self.click(10, -20)
            self.assertEqual((self.last.label, self.last.p0), ("20", (20, 20)))
        self.click(20, 20)
        self.click(30, 0)
        self.click(-20, 10)
        self.assertEqual(self.last.label, "20")

    def test_edge_to_center_uses_the_nearer_end(self):
        self.click(30, 40)
        self.click(20, 20)
        self.click(-10, 30)
        self.assertEqual((self.last.label, self.last.p1), ("20", (0, 40)))

    def test_own_end_is_not_a_partner(self):
        """円弧の端の近くにも、半径の寸法を置ける。"""
        self.click(130 + 20 * math.cos(0.7), 20 * math.sin(0.7))
        self.click(130, 20.5)
        self.assertEqual(self.last.label, "R20")

    def test_parallel_edges(self):
        self.click(30, 0)
        self.click(30, 40)
        self.click(80, 20)
        self.assertEqual(self.last.label, "40")
        self.assertEqual(self.last.marks.texts[0].angle, math.pi / 2)

    def test_angle(self):
        self.click(30, 0)
        self.click(95, 15)
        self.click(120, 20)
        self.assertIsInstance(self.last, AngularDim)
        self.assertEqual(self.last.label, "45°")

    def test_shift_picks_midpoints(self):
        self.click(30, 0, shift=True)
        self.click(30, 40, shift=True)
        self.click(70, 20)
        self.assertEqual((self.last.p0, self.last.p1), ((30, 0), (30, 40)))

    def test_pairs_without_distance(self):
        self.load(LineShape((0, 0), (20, 0)), LineShape((30, 0), (50, 0)), CircleShape((90, 0), 5))
        self.tool("dimension")
        self.click(10, 0)
        self.at("move", 40, 0)
        self.assertEqual(self.preview()[-1].label, "20")  # 1本目の線の寸法のまま
        self.assertEqual(self.problem(), "")
        self.click(20, 0)  # 自分の端点は相手にならないので、ここに置く
        self.assertEqual((len(self.shapes), self.last.label), (4, "20"))
        self.click(50, 0)
        self.click(40, 0)
        self.assertEqual(len(self.ed.tool.picks), 1)
        self.at("down", 40, 0)
        self.assertIn("0", self.ed.message)
        self.send("escape")
        self.click(95, 0)
        self.click(90, 0)  # 自分の中心も相手にならない
        self.assertEqual(self.last.label, "φ10")

    def test_nothing_there(self):
        self.at("down", 200, 200)
        self.assertIn("クリックしてください", self.ed.message)
        self.assertEqual(self.ed.tool.picks, [])

    def test_same_dimension_twice(self):
        for _ in range(2):
            self.click(30, 40)
            self.at("down", 30, 50)
        self.assertEqual(len(self.shapes), 5)
        self.assertIn("すでに", self.ed.message)

    def test_freeform_has_no_radius(self):
        ellipse = PresetShape("ellipse", (0, 0), 40, 20)
        self.load(ellipse, CurveShape(((60, 0), (70, 10), (80, 0), (90, 10))))
        self.tool("dimension")
        for s in self.shapes:
            for c in s.curves:
                self.at("move", *c.point(0.4))
                self.assertNotIn("dim_radial", [n.kind for n in self.preview()])
        self.load(PresetShape("round_rect", (0, 0), 60, 60))
        self.tool("dimension")
        arc = next(c for c in self.shapes[0].curves if isinstance(c, Arc))
        self.at("move", *arc.point(0.5))
        self.assertEqual(self.preview()[-1].label, "R10")

    def test_scale(self):
        self.send("sheet", size="A3", scale="1:2")
        self.click(30, 40)
        self.click(30, 60)
        self.assertEqual((self.last.unit, self.last.label), (2.0, "60"))
        texts = self.state["scene"]["shapes"][-1]["texts"]
        self.assertEqual((texts[0]["content"], texts[0]["height"]), ("60", 7))

    def test_filled_shape_hides_edges(self):
        self.load(CircleShape((0, 0), 5), RectShape((-20, -20), 40, 40, style=Style(fill="#ffffff")))
        self.tool("dimension")
        self.at("move", *(5 * math.cos(1), 5 * math.sin(1)))
        self.assertEqual(self.preview(), [])


class CenterToolTest(DraftCase):
    def test_circle(self):
        self.load(CircleShape((20, 20), 8))
        self.tool("center")
        self.at("move", 28, 20)
        self.assertEqual([s.kind for s in self.preview()], ["center_mark"])
        self.click(28, 20)
        self.assertEqual(self.last, CenterMark((20, 20), (28, 20), id=2, style=CHAIN))
        self.at("down", 28, 20)
        self.assertEqual((len(self.shapes), "すでに" in self.ed.message), (2, True))

    def test_two_sides(self):
        self.load(RectShape((0, 0), 60, 40))
        self.tool("center")
        self.click(0, 20)
        self.click(30, 0)  # 隣の辺は向かい合っていない
        self.assertEqual(len(self.shapes), 1)
        self.at("move", 30, 0)
        self.assertIn("向かい合う線", self.problem())
        self.click(60, 20)
        self.assertIsInstance(self.last, CenterLine)
        self.assertEqual(self.last.bbox, (30, -3, 30, 43))
        self.assertEqual(self.last.style, CHAIN)

    def test_same_line_twice(self):
        self.load(LineShape((0, 0), (20, 0)), LineShape((30, 0), (50, 0)))
        self.tool("center")
        self.click(10, 0)
        self.click(10, 0)
        self.click(40, 0)
        self.assertEqual((len(self.shapes), len(self.ed.tool.picks)), (2, 1))
        self.send("escape")
        self.assertEqual((self.ed.tool.picks, self.ed.tool.name), ([], "center"))

    def test_nothing_there(self):
        self.tool("center")
        self.at("down", 0, 0)
        self.assertIn("円か直線", self.ed.message)


class NotesAreNotOutlinesTest(DraftCase):
    """寸法と中心線は、作図や編集の対象にならない。"""

    def setUp(self):
        super().setUp()
        self.load(
            LineShape((0, 0), (40, 0)),
            LinearDim((0, 0), (40, 0), (20, 10), style=THIN),
            CenterMark((20, 0), (30, 0), style=CHAIN),
        )

    def test_snap(self):
        self.tool("line")
        self.send("settings", gridSnap=False)
        for p in ((0, 10), (20, 0.9), (20, 13)):
            self.at("move", *p)
            self.assertNotIn((self.state["overlay"]["snap"] or [0, 0, None])[2], ("int", "end", "center"))

    def test_trim_and_paint(self):
        self.tool("trim")
        self.click(20, 10)
        self.assertEqual(len(self.shapes), 3)
        self.click(10, 0)  # 中心線では切れず、全体が消える
        self.assertEqual([s.kind for s in self.shapes], ["dim_linear", "center_mark"])
        self.send("undo")
        self.at("down", 10, 15)
        self.at("move", 10, 5)
        self.assertEqual((len(self.shapes), self.ed.message), (3, ""))
        before = self.shapes
        for name in ("extend", "corner", "fillet", "chamfer", "offset"):
            self.tool(name)
            self.at("move", 10, 10)
            self.assertIsNone(self.state["hover"], name)
            for c in self.shapes[1].curves + self.shapes[2].curves:
                if c.p1[1] > 1:
                    self.click(*c.p1)
                    self.click(*c.p1)
            self.assertEqual(self.shapes, before, name)

    def test_grabbing_where_a_note_crosses(self):
        """中心線との交点は、つかむ位置として吸着しない。"""
        self.load(RectShape((0, 0), 60, 40), CenterMark((13, 0), (23, 0)))
        self.ed.selection = self.ed.doc.ids
        self.drag((13.4, 0), (20, 5))
        self.assertEqual(self.shapes[0].corner, (5, 5))

    def test_offset_drops_hatch(self):
        self.load(RectShape((0, 0), 60, 40, style=Style(hatch="right", fill="#ff0000")))
        self.tool("offset")
        self.click(0, 20)
        self.click(-5, 20)
        self.assertEqual(self.last.style, Style())

    def test_commands(self):
        before = self.shapes
        for selection in ({2, 3}, {1, 2, 3}):
            self.ed.selection = frozenset(selection)
            for event in ("split", "join", "explode"):
                self.send(event)
                self.assertEqual(self.shapes, before)
            self.send("combine", operation="union")
            self.assertEqual(self.shapes, before)
        self.ed.selection = frozenset({2})
        self.send("transform", turn="left")
        self.assertEqual(self.shapes, before)
        self.assertIn("寸法", self.ed.message)

    def test_combine_ignores_notes(self):
        self.load(RectShape((0, 0), 20, 20), LinearDim((0, 0), (20, 0), (10, -10)), CircleShape((20, 10), 5))
        self.ed.selection = self.ed.doc.ids
        self.assertEqual(self.ed.base, 1)
        self.send("combine", operation="union")
        self.assertEqual([s.kind for s in self.shapes], ["path", "dim_linear"])

    def test_note_is_never_the_base(self):
        self.tool("select")
        self.click(5, 10)
        self.click(3, 0, shift=True)
        self.assertEqual(self.ed.selection, {1, 2})
        self.assertEqual(self.ed.base, 1)

    def test_style(self):
        self.ed.selection = frozenset({2})
        state = self.state
        self.assertEqual((state["canStroke"], state["canArrow"], state["canFill"]), (True, False, False))
        self.assertEqual(state["style"]["width"], 0.18)
        self.send("style", stroke="#ff0000", end="arrow")
        self.assertEqual(self.shapes[1].style, Style(stroke="#ff0000", width=0.18))
        self.send("style", stroke="none")
        self.assertEqual(self.shapes[1].style.stroke, "#ff0000")


class SelectNoteTest(DraftCase):
    def setUp(self):
        super().setUp()
        self.load(
            RectShape((0, 0), 60, 40),
            LinearDim((0, 40), (60, 40), (30, 55), style=THIN),
            CircleShape((30, 20), 10),
            CenterMark((30, 20), (40, 20), style=CHAIN),
        )

    def test_drag_dimension_line(self):
        self.drag((20, 55), (31, 71))
        self.assertEqual(self.shapes[1].at, (40, 70))
        self.assertEqual(self.shapes[1].p0, (0, 40))
        self.assertEqual(self.ed.selection, {2})
        self.send("undo")
        self.assertEqual(self.shapes[1].at, (30, 55))

    def test_grips(self):
        self.click(20, 55)
        grips = self.ed.tool.overlay().grips
        self.assertEqual(grips, [((0, 40), "size"), ((60, 40), "size")])
        self.drag((60, 40), (60, 0))
        self.assertEqual(self.shapes[1].p1, (60, 0))

    def test_drag_shape_carries_notes(self):
        self.at("down", 60, 10)
        self.at("move", 75, 10)
        state = self.state
        self.assertEqual(state["overlay"]["dimmed"], [1, 2])
        self.assertEqual([s["id"] for s in state["overlay"]["preview"]], [1, 2])
        self.at("up", 75, 10)
        self.assertEqual((self.shapes[1].p0, self.shapes[1].at), ((15, 40), (45, 55)))
        self.assertEqual(self.shapes[3].center, (30, 20))
        self.send("undo")
        self.assertEqual(self.shapes[1].p0, (0, 40))

    def test_resize_by_grip(self):
        self.click(60, 10)
        self.drag((60, 20), (80, 20))
        self.assertEqual(self.shapes[1].label, "80")
        self.click(40, 20)
        self.drag((40, 20), (45, 20), shift=False)
        self.assertEqual(self.shapes[3].edge, (45, 20))

    def test_turn_by_button(self):
        self.ed.selection = frozenset({1})
        self.send("transform", turn="left")
        self.assertEqual((self.shapes[0].width, self.shapes[1].label), (40, "60"))
        self.assertEqual({p[0] for p in self.shapes[1].anchors}, {10})

    def test_turn_by_grip_with_notes_selected(self):
        self.ed.selection = self.ed.doc.ids
        *_, (grip, kind) = self.ed.tool.overlay().grips
        self.assertEqual((kind, grip[0]), ("rotate", 30))
        self.drag(grip, (100, 20), shift=True)
        self.assertEqual(self.shapes[0].width, 40)
        self.assertEqual(self.shapes[1].label, "60")

    def test_select_all_and_move(self):
        self.send("select_all")
        self.drag((60, 10), (65, 15))
        self.assertEqual([s.bbox[0] for s in self.shapes[:3]], [5, 5, 25])
        self.assertEqual(self.shapes[3].center, (35, 25))


class HatchToolTest(DraftCase):
    def test_plate_with_hole(self):
        """穴を除いた部分にだけ入る。"""
        self.load(RectShape((0, 0), 60, 40), CircleShape((30, 20), 10))
        self.tool("hatch")
        self.at("move", 5, 5)
        (preview,) = self.state["overlay"]["preview"]
        self.assertEqual(preview["hatch"]["angles"], [math.radians(45)])
        self.click(5, 5)
        self.assertEqual(len(self.shapes), 3)
        hatched = self.shapes[0]
        self.assertIsInstance(hatched, RegionShape)
        self.assertEqual(hatched.style, Style(stroke=None, hatch="right"))
        self.send("style", hatch="cross")
        self.click(5, 5)
        self.assertEqual([s.style.hatch for s in self.shapes], ["cross", "none", "none"])
        self.send("style", hatch="none")
        self.click(5, 5)
        self.assertEqual(len(self.shapes), 2)
        self.at("down", 5, 5)
        self.assertIn("種類", self.ed.message)

    def test_whole_shape(self):
        self.load(RectShape((0, 0), 60, 40), CircleShape((30, 20), 10))
        self.tool("hatch")
        self.click(5, 5, shift=True)
        self.assertEqual([s.style.hatch for s in self.shapes], ["right", "none"])

    def test_plain_shape_is_changed_in_place(self):
        self.load(RectShape((0, 0), 60, 40, style=Style(fill="#ff0000")))
        self.tool("hatch")
        self.click(5, 5)
        self.assertEqual(self.shapes[0].style, Style(fill="#ff0000", hatch="right"))
        self.assertEqual(len(self.shapes), 1)

    def test_center_line_does_not_split_the_area(self):
        self.load(RectShape((0, 0), 60, 40), CenterLine((0, 0), (60, 0), (0, 40), (60, 40)))
        self.tool("hatch")
        self.click(5, 5)
        self.assertEqual([s.kind for s in self.shapes], ["rect", "center_line"])
        self.assertEqual(self.shapes[0].style.hatch, "right")

    def test_tools_keep_their_own_setting(self):
        self.tool("hatch")
        self.send("style", hatch="left", fill="#123456")
        state = self.state
        self.assertEqual(state["style"]["hatch"], "left")
        self.assertEqual((state["canHatch"], state["canFill"]), (True, False))
        self.tool("paint")
        state = self.state
        self.assertEqual(state["style"]["fill"], "#b5cff1")
        self.assertEqual((state["canHatch"], state["canFill"]), (False, True))
        self.tool("select")
        self.assertEqual(self.state["style"]["hatch"], "none")
        self.assertTrue(self.state["canHatch"])

    def test_style_of_selection(self):
        self.load(RectShape((0, 0), 20, 20), LineShape((40, 0), (60, 0)))
        self.ed.selection = self.ed.doc.ids
        self.send("style", hatch="cross")
        self.assertEqual([s.style.hatch for s in self.shapes], ["cross", "none"])
        self.send("style", stroke="none")
        self.assertEqual([s.style.stroke for s in self.shapes], [None, "#000000"])
        self.send("style", hatch="none")  # 見えなくなるので、線が戻る
        self.assertEqual(self.shapes[0].style, Style())
        with self.assertRaises(EventError):
            self.send("style", hatch="dots")

    def test_hatch_survives_edits(self):
        self.load(RectShape((0, 0), 20, 20, style=Style(hatch="left")), CircleShape((20, 10), 5))
        self.ed.selection = self.ed.doc.ids
        self.send("combine", operation="subtract")
        self.assertEqual(self.shapes[0].style.hatch, "left")

    def test_pick_inside(self):
        """ハッチングの内側でも選べるが、奥にある線は隠さない。"""
        self.load(CircleShape((30, 20), 10), RectShape((0, 0), 60, 40, style=Style(hatch="left")))
        self.click(5, 5)
        self.assertEqual(self.ed.selection, {2})
        self.click(40, 20)
        self.assertEqual(self.ed.selection, {1})
        self.load(RectShape((0, 0), 60, 40, style=Style(fill="#ff0000")), CircleShape((90, 0), 5))
        self.click(5, 5)
        self.assertEqual(self.ed.selection, {1})


class InputTest(DraftCase):
    """作図中の数値入力。"""

    def test_rect(self):
        self.tool("rect")
        self.assertEqual(self.state["fields"], [])
        self.click(10, 10)
        self.at("move", 4, 30)
        self.assertEqual((self.fields(), self.state["fieldsLive"]), ({"幅": 5, "高さ": 20}, True))
        self.enter(30, 12.5)
        self.assertEqual(self.last, RectShape((-20, 10), 30, 12.5, id=1))
        self.assertEqual(self.state["fields"], [])

    def test_one_value_and_click(self):
        """片方だけ入力して、もう片方はマウスで決められる。"""
        self.tool("rect")
        self.click(0, 0)
        self.send("field", index=0, value=33)
        self.at("move", 12, 21)
        self.assertEqual(self.fields(), {"幅": 33, "高さ": 20})
        self.assertEqual([f["locked"] for f in self.state["fields"]], [True, False])
        self.click(12, 21)
        self.assertEqual((self.last.width, self.last.height), (33, 20))

    def test_line_chain(self):
        self.tool("line")
        self.click(0, 0)
        self.at("move", 10, 0)
        self.enter(40, 30)
        self.assertAlmostEqual(self.last.p1[0], 40 * math.cos(math.pi / 6))
        self.assertAlmostEqual(self.last.p1[1], 20)
        self.assertEqual([f["locked"] for f in self.state["fields"]], [False, False])
        self.enter(10, 90)
        self.assertEqual((len(self.shapes), self.last.p0), (2, self.shapes[0].p1))
        self.assertAlmostEqual(self.last.p1[1], 30)

    def test_length_with_shift(self):
        self.tool("line")
        self.click(0, 0)
        self.send("field", index=0, value=25)
        self.click(30, 4, shift=True)
        self.assertEqual(self.last.p1, (25, 0))

    def test_circle(self):
        self.tool("circle")
        self.click(5, 5)
        self.enter(23)
        self.assertEqual(self.last, CircleShape((5, 5), 11.5, id=1))

    def test_drag_then_type(self):
        """押したまま動かしていても、途中で入力した値が使われる。"""
        self.tool("circle")
        self.at("down", 0, 0)
        self.at("move", 20, 0)
        self.send("field", index=0, value=14)
        self.at("up", 30, 0)
        self.assertEqual(self.last.radius, 7)

    def test_arc(self):
        self.tool("arc")
        self.click(0, 0)
        self.enter(20, 0)
        self.at("move", 10, 4)
        self.assertEqual(list(self.fields()), ["半径"])
        self.send("field", index=0, value=9)
        self.assertIn("10 mm以上", self.problem())
        self.send("confirm")
        self.assertIn("10 mm以上", self.ed.message)
        self.assertEqual(self.shapes, ())
        for cursor, bulge in (((10, 4), 5), ((10, -4), -5), ((10, 30), 20), ((10, -30), -20)):
            self.tool("arc")
            self.click(0, 0)
            self.click(20, 0)
            self.at("move", *cursor)
            self.enter(12.5)
            self.assertAlmostEqual(self.last.radius, 12.5)
            self.assertLess(self.last.distance((10, bulge)), 1e-9)

    def test_arc_on_the_chord(self):
        """半径がまだ決まらない位置でも、画面へ送れる値になる。"""
        self.tool("arc")
        self.click(0, 0)
        self.click(20, 0)
        self.at("move", 10, 0)
        self.assertEqual(self.fields(), {"半径": None})
        json.dumps(self.state, allow_nan=False)

    def test_polyline(self):
        self.tool("polyline")
        self.click(0, 0)
        for value in ((30, 0), (20, 90), (30, 180)):
            self.enter(*value)
        self.click(0, 0)
        self.assertTrue(self.last.closed)
        self.assertEqual([c.length for c in self.last.curves], [30, 20, 30, 20])
        self.assertEqual([type(c) for c in self.last.curves], [Line] * 4)

    def test_polyline_value_wins_over_closing(self):
        """最初の点の近くにカーソルがあっても、入力した位置に点を置く。"""
        self.tool("polyline")
        for p in ((0, 0), (30, 0), (30, 20)):
            self.click(*p)
        self.at("move", 1, 1)
        self.assertEqual(self.problem(), "閉じる")
        self.enter(30, 180)
        self.assertEqual(self.ed.tool.points[-1], (0, 20))

    def test_shape_from_gallery(self):
        self.tool("shape", "round_rect")
        self.click(0, 0)
        self.at("move", 10, 10)
        self.enter(50, 30)
        self.assertEqual((self.last.width, self.last.height), (50, 30))
        self.assertEqual(self.fields(), {"幅": 50, "高さ": 30, "角度": 0})

    def test_arrow(self):
        self.tool("arrow")
        self.click(0, 0)
        self.enter(15, 90)
        self.assertEqual(self.last.style.end, "arrow")
        self.assertAlmostEqual(self.last.p1[1], 15)

    def test_unusable_value(self):
        self.tool("circle")
        self.click(0, 0)
        for value in (0, -3):
            self.send("field", index=0, value=value)
            self.assertIn("0より大きい", self.problem())
            self.assertEqual(self.state["overlay"]["preview"], [])
            self.send("confirm")
            self.assertEqual(self.shapes, ())
            self.send("escape")
            self.assertEqual(self.problem(), "")
            self.click(0, 0)
        self.at("move", 10, 0)
        self.send("field", index=0, value=None)
        self.assertEqual(self.problem(), "半径 10.00  直径 20.00")
        self.click(10, 0)
        self.assertEqual(self.last.radius, 10)

    def test_double_click_does_not_end_chain_on_problem(self):
        self.tool("line")
        self.click(0, 0)
        self.click(20, 0)
        self.send("field", index=0, value=0)
        self.send("confirm")
        self.assertEqual(len(self.ed.tool.points), 1)
        self.enter(5, 90)
        self.assertEqual(len(self.shapes), 2)

    def test_escape_forgets_values(self):
        self.tool("circle")
        self.click(0, 0)
        self.send("field", index=0, value=50)
        self.send("escape")
        self.click(0, 0)
        self.click(10, 0)
        self.assertEqual(self.last.radius, 10)

    def test_too_large(self):
        self.tool("circle")
        self.click(0, 0)
        self.send("field", index=0, value=1e9)
        self.assertEqual(self.state["overlay"]["preview"], [])
        self.send("confirm")
        self.assertIn("範囲", self.ed.message)

    def test_bad_events(self):
        self.tool("circle")
        for index in (0, "0", None, True):
            with self.assertRaises(EventError):
                self.send("field", index=index, value=3)
        self.click(0, 0)
        for event in ({"index": 1, "value": 3}, {"index": -1, "value": 3}, {"index": 0, "value": "3"}):
            with self.assertRaises(EventError):
                self.send("field", **event)
        with self.assertRaises(EventError):
            self.send("field", index=0, value=math.nan)
        self.tool("select")
        self.send("confirm")  # 何も起きない


class MeasureFieldTest(DraftCase):
    """選んだ図形の数値を変える。"""

    def setUp(self):
        super().setUp()
        self.load(RectShape((0, 0), 60, 40), LinearDim((0, 40), (60, 40), (30, 55)))

    def test_change_width(self):
        self.click(60, 10)
        self.assertEqual((self.fields(), self.state["fieldsLive"]), ({"幅": 60, "高さ": 40}, False))
        self.send("field", index=0, value=75)
        self.assertEqual((self.shapes[0].width, self.shapes[1].label), (75, "75"))
        self.send("undo")
        self.assertEqual((self.shapes[0].width, self.shapes[1].label), (60, "60"))
        self.send("field", index=0, value=60)
        self.send("field", index=0, value=None)
        self.assertEqual(self.ed._undo, [])
        self.send("field", index=0, value=0)
        self.assertIn("0より大きい", self.ed.message)
        self.assertEqual(self.ed.selection, {1})

    def test_dimension_text(self):
        self.click(20, 55)
        self.assertEqual(self.fields(), {"文字": "<>"})
        self.send("field", index=0, value="<> H7")
        self.assertEqual(self.shapes[1].label, "60 H7")
        with self.assertRaises(EventError):
            self.send("field", index=0, value=5)
        self.send("field", index=0, value="")
        self.assertEqual((self.shapes[1].text, self.fields()), ("", {"文字": "<>"}))

    def test_only_for_one_shape(self):
        self.send("select_all")
        self.assertEqual(self.fields(), {})
        self.ed.selection = frozenset()
        self.assertEqual(self.fields(), {})
        self.load(PathShape((Line((0, 0), (5, 0)), Line((5, 0), (5, 5)))))
        self.click(3, 0)
        self.assertEqual(self.fields(), {})


class SheetEventTest(DraftCase):
    def test_change(self):
        self.load(RectShape((100, 100), 100, 60))
        self.send("sheet", size="A4", title="部品")
        scene = self.state["scene"]
        self.assertEqual((scene["sheet"]["size"], scene["sheet"]["title"]), ("A4", "部品"))
        x0, y0, x1, y1 = scene["sheet"]["bounds"]
        self.assertTrue(x0 <= 100 and y0 <= 100 and 200 <= x1 and 160 <= y1)
        self.assertEqual(scene["bounds"], (x0, y0, x1, y1))
        self.assertEqual(self.ed.message, "")
        self.send("undo")
        self.assertEqual(self.state["scene"]["sheet"]["size"], "none")
        self.assertEqual(self.state["scene"]["sheet"]["drawn"], [])

    def test_title_does_not_move_the_paper(self):
        self.send("sheet", size="A4")
        self.tool("rect")
        self.drag((200, 100), (250, 150))
        before = self.ed.doc.sheet
        self.send("sheet", number="1")
        self.assertEqual((self.ed.doc.sheet.x, self.ed.doc.sheet.y), (before.x, before.y))
        self.send("sheet", center=True)
        self.assertNotEqual(self.ed.doc.sheet.x, before.x)
        count = len(self.ed._undo)
        self.send("sheet", number="1")
        self.assertEqual(len(self.ed._undo), count)

    def test_does_not_fit(self):
        self.load(RectShape((0, 0), 500, 300))
        self.send("sheet", size="A4")
        self.assertIn("1:2にすると収まり", self.ed.message)
        self.send("sheet", scale="1:2")
        self.assertEqual(self.ed.message, "")
        self.load(RectShape((0, 0), 1e6, 300))
        self.send("sheet", size="A4")
        self.assertIn("はみ出して", self.ed.message)
        self.assertNotIn("尺度", self.ed.message)

    def test_line_widths_follow_the_scale(self):
        self.load(
            LineShape((0, 0), (90, 0), style=Style(end="arrow", dash="dash")),
            RectShape((0, 0), 60, 40, style=Style(hatch="right")),
        )
        a, c = self.state["scene"]["shapes"]
        self.send("sheet", scale="1:2")
        b, d = self.state["scene"]["shapes"]
        self.assertEqual((b["width"], b["dash"]), (2 * a["width"], [2 * v for v in a["dash"]]))

        def size(s):
            return math.dist(s["heads"][0]["loop"][0][1:3], s["heads"][0]["loop"][0][3:5])

        self.assertAlmostEqual(size(b), 2 * size(a))
        self.assertEqual(d["hatch"]["pitch"], 2 * c["hatch"]["pitch"])

    def test_wide_line_is_picked_by_its_drawn_width(self):
        self.load(LineShape((0, 0), (90, 0), style=Style(width=5)))
        self.at("move", 40, 8)
        self.assertIsNone(self.state["hover"])
        self.send("sheet", scale="1:5")
        self.at("move", 40, 8)
        self.assertEqual(self.state["hover"], 1)

    def test_bad_values(self):
        for bad in ({"size": "B5"}, {"scale": "7:1"}, {"landscape": "x"}, {"title": 3}, {"size": []}):
            with self.subTest(bad), self.assertRaises(EventError):
                self.send("sheet", **bad)
        self.assertFalse(self.ed.dirty)
        self.send("sheet", x=50)  # 位置は画面から直接は変えられない
        self.assertEqual(self.ed.doc.sheet.x, 0)


if __name__ == "__main__":
    unittest.main()
