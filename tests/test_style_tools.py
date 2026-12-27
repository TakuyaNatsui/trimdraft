"""一覧の図形・矢印・折れ線・曲線・塗りのツールと、書式・向き・重なり順の操作。"""

import math
import unittest
from dataclasses import replace

from tests.test_editor import EditorCase
from trimdraft.editor import EventError
from trimdraft.geometry import Arc, dist, signed_area, smooth_through
from trimdraft.model import (
    CircleShape,
    CurveShape,
    LineShape,
    PathShape,
    PresetShape,
    RectShape,
    RegionShape,
    Style,
)

RED = Style("#ff0000", 0.7, "dash", fill="#ffff00")


def net_area(shape):
    outer, *holes = (abs(signed_area(c)) for c in shape.faces)
    return outer - sum(holes)


class ShapeToolTest(EditorCase):
    def test_draw_and_select(self):
        self.send("style", stroke="#ff0000", fill="#ffff00")
        self.tool("shape", "heart")
        self.assertEqual(self.ed.state()["item"], "heart")
        self.drag((0, 0), (30, 20))
        (heart,) = self.shapes
        self.assertEqual((heart.name, heart.center, heart.width, heart.height), ("heart", (15, 10), 30, 20))
        self.assertEqual(heart.style, Style("#ff0000", fill="#ffff00"))
        self.assertEqual((self.ed.tool.name, self.ed.selection), ("select", {1}))

    def test_draw_by_clicks_and_square(self):
        self.tool("shape", "ellipse")
        self.click(0, 0)
        self.click(30, 20, shift=True)
        (shape,) = self.shapes
        self.assertEqual((shape.width, shape.height), (30, 30))

    def test_flowchart_rect_is_plain_rect(self):
        self.tool("shape", "process")
        self.drag((0, 0), (30, 20))
        self.assertEqual(self.shapes, (RectShape((0, 0), 30, 20, id=1),))

    def test_flat_drag_draws_nothing(self):
        self.tool("shape", "heart")
        self.drag((0, 0), (30, 0))
        self.assertEqual(self.shapes, ())

    def test_unknown_item(self):
        for item in (None, "nothing", ["heart"]):
            with self.subTest(item), self.assertRaises(EventError):
                self.tool("shape", item)

    def test_arrows(self):
        self.tool("arrow")
        self.drag((0, 0), (30, 0))
        self.send("style", end="dot")
        self.drag((0, 10), (30, 10))
        self.tool("double_arrow")
        self.drag((0, 20), (30, 20))
        got = [(s.style.start, s.style.end) for s in self.shapes]
        self.assertEqual(got, [("none", "arrow"), ("none", "dot"), ("arrow", "dot")])
        self.assertEqual(self.ed.style.start, "none")  # ほかの線の書式には影響しない


class PolylineTest(EditorCase):
    def draw(self, *points, tool="polyline"):
        self.tool(tool)
        for p in points:
            self.click(*p)

    def test_enter_ends_line(self):
        self.draw((0, 0), (20, 0), (20, 10))
        self.assertEqual(self.shapes, ())
        self.send("enter")
        (path,) = self.shapes
        self.assertEqual((len(path.segments), path.closed), (2, False))
        self.assertEqual(self.ed.tool.points, [])

    def test_double_click_ends_line(self):
        self.draw((0, 0), (20, 0), (20, 10), (20, 10))
        self.assertEqual(len(self.shapes[0].segments), 2)

    def test_first_point_closes(self):
        self.send("style", fill="#ffff00")
        self.draw((0, 0), (20, 0), (20, 10), (0.5, 0.5))
        (path,) = self.shapes
        self.assertTrue(path.closed)
        self.assertEqual(net_area(path), 100)
        self.assertEqual(path.style.fill, "#ffff00")

    def test_undo_removes_last_point(self):
        self.draw((0, 0), (20, 0), (20, 10))
        self.send("undo")
        self.click(30, 0)
        self.send("escape")  # 途中でやめても、描いた分は残る
        self.assertEqual(self.shapes, (LineShape((0, 0), (30, 0), id=1),))

    def test_switching_tool_keeps_line(self):
        self.draw((0, 0), (20, 0))
        self.tool("select")
        self.assertEqual(len(self.shapes), 1)

    def test_flat_outline_is_left_open(self):
        self.draw((0, 0), (20, 0), (10, 0))
        self.at("down", 0, 0)
        self.assertIn("一直線", self.ed.message)
        self.assertEqual([s.closed for s in self.shapes], [False])

    def test_single_click_draws_nothing(self):
        self.draw((0, 0))
        self.send("enter")
        self.assertEqual(self.shapes, ())

    def test_curve(self):
        self.draw((0, 0), (10, 10), (20, 0), tool="curve")
        self.send("enter")
        self.draw((30, 0), (40, 10), (50, 0), (40, -10), (30, 0), tool="curve")
        a, b = self.shapes
        self.assertIsInstance(b, CurveShape)
        self.assertEqual(b.closed, True)
        self.assertFalse(a.closed)
        self.assertLess(dist(a.chains[0].p0, (0, 0)) + dist(a.chains[0].p1, (20, 0)), 1e-9)

    def test_double_click_after_returning_to_the_start(self):
        for tool in ("curve", "polyline"):
            self.draw((0, 0), (20, 0), (0, 0), (0, 0), tool=tool)
            self.assertEqual((self.shapes[-1].closed, self.ed.tool.points), (False, []))
            self.assertLess(dist(self.shapes[-1].curves[-1].p1, (0, 0)), 1e-9)

    def test_straight_curve_can_be_bent_later(self):
        self.draw((0, 0), (10, 0), (20, 0), tool="curve")
        self.send("enter")
        self.tool("select")
        self.click(5, 0)
        self.drag((10, 0), (10, 10))
        self.assertEqual(self.shapes[0].points, ((0, 0), (10, 10), (20, 0)))
        self.assertEqual(self.shapes[0].bbox[3], 10)

    def test_preview_follows_pointer(self):
        self.draw((0, 0), (20, 0), tool="curve")
        self.at("move", 30, 10)
        (preview,) = self.ed.state()["overlay"]["preview"]
        self.assertFalse(preview["closed"])
        self.click(30, 10)
        self.at("move", 0.5, 0)
        (preview,) = self.ed.state()["overlay"]["preview"]
        self.assertTrue(preview["closed"])


class PaintTest(EditorCase):
    def setUp(self):
        super().setUp()
        self.send("settings", gridSnap=False)

    def paint(self, x, y, color="#ff0000", **keys):
        self.tool("paint")
        self.send("style", fill=color)
        self.click(x, y, **keys)

    def fills(self):
        return [s.style.fill for s in self.shapes]

    def test_innermost_shape(self):
        self.load(CircleShape((20, 20), 5), RectShape((0, 0), 40, 40))
        self.paint(20, 20)
        self.assertEqual(self.fills(), ["#ff0000", None])
        self.paint(3, 3, "#00ff00")
        self.assertEqual(self.fills(), ["#ff0000", "#00ff00"])
        self.paint(20, 20, "#0000ff")  # 円は塗った矩形の奥に隠れたので、見えている矩形を塗る
        self.assertEqual(self.fills(), ["#ff0000", "#0000ff"])
        self.assertEqual(self.ed.state()["style"]["fill"], "#0000ff")

    def test_hole_is_not_inside(self):
        self.load(RegionShape((RectShape((0, 0), 40, 40), CircleShape((20, 20), 5))))
        self.paint(20, 20)
        self.assertEqual(len(self.shapes), 2)  # 穴の中は、穴の形の図形で塗る
        self.assertAlmostEqual(net_area(self.shapes[0]), math.pi * 25, 6)

    def test_remove_fill(self):
        self.load(RectShape((0, 0), 40, 40, style=RED))
        self.paint(20, 20, "none")
        self.assertEqual(self.shapes[0].style, replace(RED, fill=None))
        self.paint(20, 20, "none")
        self.assertEqual(len(self.ed._undo), 1)

    def test_area_between_lines(self):
        self.load(
            LineShape((-5, 0), (30, 0)), LineShape((20, -5), (20, 30)), LineShape((-5, -5), (30, 30))
        )
        self.paint(15, 5)
        new = self.shapes[0]  # 線を隠さないように、奥に入る
        self.assertEqual((len(self.shapes), new.style.stroke, new.style.fill), (4, None, "#ff0000"))
        self.assertAlmostEqual(net_area(new), 200)
        self.paint(15, 5, "#00ff00")  # 同じ場所は、色だけが変わる
        self.assertEqual((len(self.shapes), self.shapes[0].style.fill), (4, "#00ff00"))
        self.paint(15, 5, "none")
        self.assertEqual(len(self.shapes), 3)
        self.at("down", 5, 25)
        self.assertEqual(len(self.shapes), 3)
        self.assertIn("ありません", self.ed.message)

    def test_shift_fills_partition_only(self):
        self.load(RectShape((0, 0), 40, 40, style=RED), LineShape((-5, 10), (45, 10)))
        self.paint(20, 5, "#00ff00", shift=True)
        base, part, line = self.shapes
        self.assertEqual((base.style, line.kind), (RED, "line"))
        self.assertAlmostEqual(net_area(part), 400)
        self.paint(20, 5, "#123456", shift=True)  # 同じ部分をもう一度塗ると、色だけが変わる
        self.assertEqual(self.fills(), ["#ffff00", "#123456", None])
        self.send("undo")
        self.paint(20, 20, "#0000ff")  # 塗った部分は、ほかの場所の塗りの境にはならない
        self.assertEqual(self.fills(), ["#0000ff", "#00ff00", None])

    def test_area_follows_undo(self):
        self.tool("line")
        for p in ((0, 0), (20, 0), (20, 20), (0, 0)):
            self.click(*p)
        self.drag((10, -5), (10, 25))
        self.tool("paint")
        self.at("move", 15, 5)
        self.assertAlmostEqual(net_area(self.ed.tool.result), 150)
        self.send("undo")
        self.at("move", 15, 5)
        self.assertAlmostEqual(net_area(self.ed.tool.result), 200)

    def test_preview(self):
        self.load(RectShape((0, 0), 40, 40))
        self.tool("paint")
        self.at("move", 20, 20)
        state = self.ed.state()
        self.assertEqual(state["overlay"]["preview"][0]["fill"], self.ed.paint.fill)
        self.assertEqual(state["hover"], 1)
        self.assertEqual([state[k] for k in ("canStroke", "canArrow", "canFill")], [False, False, True])
        self.at("move", 80, 20)
        self.assertEqual(self.ed.state()["overlay"]["preview"], [])

    def test_paint_color_is_separate(self):
        self.tool("paint")
        self.send("style", fill="#123456")
        self.assertIsNone(self.ed.style.fill)
        self.tool("select")
        self.assertEqual(self.ed.state()["style"]["fill"], "none")


class StyleEventTest(EditorCase):
    def setUp(self):
        super().setUp()
        self.load(RectShape((0, 0), 40, 20), LineShape((60, 0), (100, 0)), CircleShape((70, 30), 5))

    def select(self, *ids):
        self.tool("select")
        self.ed.selection = frozenset(ids)

    def test_changes_selected_shapes(self):
        self.select(1, 2)
        self.send("style", stroke="#ff0000")
        self.send("style", fill="#00ff00")
        self.send("style", end="arrow")
        rect, line, circle = (s.style for s in self.shapes)
        self.assertEqual(rect, Style("#ff0000", fill="#00ff00"))
        self.assertEqual(line, Style("#ff0000", end="arrow"))
        self.assertEqual((circle, self.ed.style), (Style(), Style()))
        self.send("undo")
        self.assertEqual(self.shapes[1].style.end, "none")

    def test_state_of_mixed_selection(self):
        self.select(1, 2)
        state = self.ed.state()
        default = {"stroke": "#000000", "width": 0.35, "dash": "solid"}
        absent = dict.fromkeys(("start", "end", "fill", "hatch"), "none")
        self.assertEqual(state["style"], default | absent)
        self.assertEqual([state[k] for k in ("canStroke", "canArrow", "canFill")], [True] * 3)
        self.select(2)
        self.send("style", width=2, dash="chain")
        self.select(1, 2)
        self.send("style", end="arrow")
        state = self.ed.state()
        self.assertEqual((state["style"]["width"], state["style"]["dash"]), (None, None))
        self.assertEqual(state["style"]["end"], "arrow")  # 矢印を付けられない図形は数えない
        self.select(1)
        self.assertFalse(self.ed.state()["canArrow"])
        self.select(2)
        self.assertFalse(self.ed.state()["canFill"])

    def test_no_stroke_needs_fill(self):
        self.select(1, 2)
        self.send("style", stroke="none")
        self.assertIn("塗りやハッチングのある", self.ed.message)
        self.assertEqual(self.ed._undo, [])
        self.send("style", fill="#00ff00")
        self.send("style", stroke="none")
        self.assertEqual(self.shapes[0].style, Style(None, fill="#00ff00"))
        self.assertIsNone(self.ed.state()["scene"]["shapes"][0]["stroke"])
        self.assertEqual(self.shapes[1].style, Style())
        self.send("style", fill="none")  # 塗りも消すと見えなくなるので、線を出す
        self.assertEqual(self.shapes[0].style, Style())

    def test_same_style_is_not_recorded(self):
        self.select(1)
        self.send("style", width=0.35)
        self.assertEqual(self.ed._undo, [])

    def test_bad_events(self):
        self.select(1)
        for changes in (
            {"stroke": "red"}, {"stroke": None}, {"fill": 5}, {"width": 0}, {"width": None},
            {"dash": "x"}, {"end": []},
        ):  # fmt: skip
            with self.subTest(changes), self.assertRaises(EventError):
                self.send("style", **changes)
        for type, changes in (("transform", {"turn": "x"}), ("transform", {}), ("order", {"to": 1})):
            with self.subTest(type), self.assertRaises(EventError):
                self.send(type, **changes)


class InheritTest(EditorCase):
    """編集しても、元の図形の書式が残ること。"""

    LINE = Style("#ff0000", 0.7, "dash", "dot", "arrow")

    def styles(self):
        return {(s.style.start, s.style.end) for s in self.shapes}

    def test_trim_drops_arrow_of_cut_end(self):
        self.load(
            LineShape((0, 0), (60, 0), style=self.LINE),
            LineShape((20, -10), (20, 10)),
            LineShape((40, -10), (40, 10)),
        )
        self.tool("trim")
        self.click(30, 0)
        parts = [s for s in self.shapes if s.style.stroke == "#ff0000"]
        self.assertEqual([(s.p0, s.p1) for s in parts], [((0, 0), (20, 0)), ((40, 0), (60, 0))])
        self.assertEqual([(s.style.start, s.style.end) for s in parts], [("dot", "none"), ("none", "arrow")])
        self.assertEqual({(s.style.width, s.style.dash) for s in parts}, {(0.7, "dash")})

    def test_extend_keeps_arrow(self):
        self.load(LineShape((0, 0), (30, 0), style=self.LINE), LineShape((50, -10), (50, 10)))
        self.tool("extend")
        self.click(28, 0)
        self.assertEqual(self.shapes[0], LineShape((0, 0), (50, 0), id=1, style=self.LINE))

    def test_extend_into_circle_drops_arrows(self):
        """1周延びて円になった図形に、使えない書式を残さない。"""
        points = (10, 0), (0, 10), (-10, 0)
        curve = PathShape(tuple(smooth_through(points)), style=Style(end="open", dash="dash"))
        self.load(curve)
        self.tool("extend")
        self.click(*curve.curves[-1].point(0.95))  # 延ばした先で、自分の始点に当たる
        self.assertEqual(self.shapes[0].kind, "circle")
        self.assertEqual(self.shapes[0].style, Style(dash="dash"))

    def test_join_keeps_outer_arrows(self):
        self.load(
            LineShape((0, 0), (30, 0), style=Style(start="dot", end="open")),
            LineShape((30, 20), (30, 0), style=Style(start="arrow")),
        )
        self.send("select_all")
        self.send("join")
        (path,) = self.shapes
        ends = {path.chains[0].p0: path.style.start, path.chains[0].p1: path.style.end}
        self.assertEqual(ends, {(0, 0): "dot", (30, 20): "arrow"})

    def test_explode_gives_arrows_to_end_pieces(self):
        self.tool("polyline")
        self.send("style", start="dot", end="arrow", stroke="#ff0000")
        for p in ((0, 0), (20, 0), (20, 20), (40, 20)):
            self.click(*p)
        self.send("enter")
        self.send("select_all")
        self.send("explode")
        self.assertEqual(self.styles(), {("dot", "none"), ("none", "none"), ("none", "arrow")})
        self.assertEqual({s.style.stroke for s in self.shapes}, {"#ff0000"})

    def test_combine_uses_base_style(self):
        self.load(RectShape((0, 0), 40, 20, style=RED), CircleShape((40, 10), 5))
        for operation in ("union", "subtract", "intersect", "exclude"):
            self.send("select_all")
            self.send("combine", operation=operation)
            self.assertEqual({s.style for s in self.shapes}, {RED})
            self.send("undo")

    def test_fragment_keeps_style_of_each_part(self):
        self.load(RectShape((0, 0), 40, 20, style=RED), CircleShape((40, 10), 5))
        self.send("select_all")
        self.send("combine", operation="fragment")
        self.assertEqual(len(self.shapes), 3)
        self.assertIn(RED, {s.style for s in self.shapes})

    def test_cylinder_keeps_front_line(self):
        self.load(PresetShape("cylinder", (20, 20), 40, 40, style=RED), RectShape((30, 10), 30, 10))
        self.send("select_all")
        self.send("combine", operation="union")
        self.assertEqual(sorted(s.closed for s in self.shapes), [False, True])
        self.assertEqual({s.style.stroke for s in self.shapes}, {"#ff0000"})

    def test_fillet_and_offset(self):
        self.load(RectShape((0, 0), 40, 20, style=RED))
        self.tool("fillet")
        self.click(0, 0)
        self.assertEqual((self.shapes[0].kind, self.shapes[0].style), ("path", RED))
        self.tool("offset")
        self.click(20, 20)
        self.click(20, 25)
        # 塗りを残すと、元の図形を隠したり二重に塗ったりするため、線の書式だけを引き継ぐ
        self.assertEqual(self.shapes[1].style, replace(RED, fill=None))

    def test_trimming_ellipse(self):
        self.load(PresetShape("ellipse", (0, 0), 60, 40, style=RED), LineShape((0, -30), (0, 30)))
        self.tool("trim")
        self.click(30, 0)
        half = self.shapes[0]
        self.assertFalse(half.closed)
        self.assertEqual(half.style, replace(RED, fill=None))
        self.assertEqual(len(half.grips), 2)


class TransformTest(EditorCase):
    def setUp(self):
        super().setUp()
        self.load(RectShape((0, 0), 40, 20), CircleShape((50, 10), 10))

    def test_turn_selection_together(self):
        self.send("select_all")
        self.send("transform", turn="left")
        rect, circle = self.shapes
        self.assertEqual((rect.corner, rect.width, rect.height), ((20, -20), 20, 40))
        self.assertEqual(circle.center, (30, 30))
        self.send("transform", turn="right")
        self.assertEqual(self.shapes[0].corner, (0, 0))

    def test_flip(self):
        self.send("select_all")
        self.send("transform", turn="flip_x")
        self.assertEqual((self.shapes[0].corner, self.shapes[1].center), ((20, 0), (10, 10)))
        self.load(PresetShape("right_triangle", (20, 10), 40, 20))
        self.send("select_all")
        before = {(round(c.p0[0], 6), round(c.p0[1], 6)) for c in self.shapes[0].curves}
        self.send("transform", turn="flip_y")
        after = {(round(c.p0[0], 6), round(c.p0[1], 6)) for c in self.shapes[0].curves}
        self.assertEqual(after, {(x, 20 - y) for x, y in before})

    def test_flip_twice_restores(self):
        for name in ("arrow", "pie", "note"):
            shape = PresetShape(name, (20, 10), 40, 20, 0.3)
            for turn in ("flip_x", "flip_y"):
                self.load(shape)
                self.send("select_all")
                self.send("transform", turn=turn)
                self.assertGreater(self.difference(shape), 1)
                self.send("transform", turn=turn)
                self.assertLess(self.difference(shape), 1e-9)

    def test_callout_turns_about_its_frame(self):
        self.load(PresetShape("callout", (20, 10), 40, 20))
        for turn in ("flip_x", "flip_y", "left"):
            self.send("select_all")
            self.send("transform", turn=turn)
            self.assertLess(dist(self.shapes[0].center, (20, 10)), 1e-9)

    def difference(self, shape):
        return max(dist(a.p0, b.p0) for a, b in zip(self.shapes[0].curves, shape.curves))

    def rotate_grip(self):
        ((p, _),) = [g for g in self.ed.tool.overlay().grips if g[1] == "rotate"]
        return p

    def test_rotate_grip(self):
        self.tool("select")
        self.click(0, 10)
        p = self.rotate_grip()
        self.assertAlmostEqual(p[0], 20)
        self.assertGreater(p[1], 20)
        self.drag(p, (20 + 50, 10))  # 真上から真右へ動かすと、右へ90°回る
        self.assertEqual((self.shapes[0].corner, self.shapes[0].width), ((10, -10), 20))
        self.assertEqual(len(self.ed._undo), 1)
        self.send("undo")
        self.click(0, 10)
        self.drag(self.rotate_grip(), (20 + 30 * math.sin(0.5), 10 + 30 * math.cos(0.5)), shift=True)
        self.assertAlmostEqual(math.degrees(self.shapes[0].angle), -30)

    def test_rotate_grip_is_hidden_for_circle_and_line(self):
        for shape in (CircleShape((0, 0), 10), LineShape((0, 0), (10, 0))):
            self.load(shape)
            self.send("select_all")
            self.assertNotIn("rotate", {kind for _, kind in self.ed.tool.overlay().grips})

    def test_tilted_rect_becomes_rect_again(self):
        self.send("select_all")
        self.ed.selection = frozenset({1})
        self.drag(self.rotate_grip(), (20 + 30, 10 + 30))
        self.assertEqual(self.shapes[0].kind, "preset")
        self.assertIn("角度 -45.00°", self.ed.state()["info"])
        self.drag(self.rotate_grip(), (20, 10 + 30))
        self.assertEqual(self.shapes[0], RectShape((0, 0), 40, 20, id=1))

    def test_shift_keeps_ratio(self):
        self.tool("select")
        self.click(0, 10)
        self.drag((40, 20), (60, 25), shift=True)
        rect = self.shapes[0]
        self.assertAlmostEqual(rect.width / rect.height, 2)
        self.assertEqual(rect.corner, (0, 0))

    def test_adjust_grip(self):
        self.load(PresetShape("round_rect", (20, 10), 40, 20))
        self.send("select_all")
        grips = self.ed.state()["overlay"]["grips"]
        ((x, y, _),) = [g for g in grips if g[2] == "adjust"]
        self.drag((x, y), (8, y))
        radii = {round(c.radius, 6) for c in self.shapes[0].curves if isinstance(c, Arc)}
        self.assertEqual(radii, {8})

    def test_order(self):
        self.ed.selection = frozenset({1})
        self.send("order", to="front")
        self.assertEqual([s.id for s in self.shapes], [2, 1])
        self.send("order", to="front")
        self.assertEqual(len(self.ed._undo), 1)
        self.send("order", to="back")
        self.assertEqual([s.id for s in self.shapes], [1, 2])


class PickTest(EditorCase):
    def test_line_behind_fill_is_not_picked(self):
        self.load(LineShape((0, 10), (40, 10)), RectShape((10, 0), 20, 20, style=RED))
        self.tool("select")
        self.click(20, 10)
        self.assertEqual(self.ed.selection, {2})
        self.click(5, 10)
        self.assertEqual(self.ed.selection, {1})

    def test_drag_filled_shape_by_inside(self):
        self.load(RectShape((0, 0), 20, 20, style=RED), RectShape((50, 0), 20, 20))
        self.tool("select")
        self.drag((10, 10), (20, 10))
        self.assertEqual(self.shapes[0].corner, (10, 0))
        self.drag((60, 10), (65, 10))  # 塗っていない図形の内側は、何もない場所として扱う
        self.assertEqual(self.shapes[1].corner, (50, 0))

    def test_thick_line_is_picked_across_its_width(self):
        self.load(LineShape((0, 0), (40, 0), style=Style(width=10)))
        self.tool("select")
        self.click(20, 4.5)
        self.assertEqual(self.ed.selection, {1})

    def test_fill_only_shape_does_not_cut_lines(self):
        self.load(RectShape((10, -5), 20, 10, style=Style(None, fill="#ff0000")), LineShape((0, 0), (40, 0)))
        self.tool("trim")
        self.click(20, 0)
        self.assertEqual([s.id for s in self.shapes], [1])


class DrawingTest(EditorCase):
    def drawing(self, shape):
        self.load(shape)
        return self.ed.state()["scene"]["shapes"][0]

    def test_plain(self):
        got = self.drawing(RectShape((0, 0), 4, 2))
        self.assertEqual((got["stroke"], got["width"], got["closed"]), ("#000000", 0.35, True))
        self.assertFalse({"lines", "heads", "fill", "dash"} & set(got))

    def test_arrow_and_dash(self):
        got = self.drawing(LineShape((0, 0), (40, 0), style=Style(width=0.5, dash="dash", end="arrow")))
        ((_, *end),) = [got["loops"][0][-1]]
        self.assertLess(end[-2], 40)
        self.assertEqual([h["filled"] for h in got["heads"]], [True])
        self.assertTrue(all(v > 0 for v in got["dash"]))

    def test_decoration_is_separate_from_faces(self):
        got = self.drawing(PresetShape("cylinder", (0, 0), 20, 30, style=RED))
        self.assertEqual((len(got["loops"]), len(got["lines"]), got["fill"]), (1, 1, "#ffff00"))
        self.assertEqual(len(self.drawing(PresetShape("donut", (0, 0), 20, 30))["loops"]), 2)


class ExplodePresetTest(EditorCase):
    def test_ellipse_stays_one_curve(self):
        self.load(PresetShape("ellipse", (0, 0), 60, 40))
        self.send("select_all")
        self.send("explode")
        self.assertIn("これ以上", self.ed.message)

    def test_cube_into_faces_and_lines(self):
        self.load(PresetShape("cube", (0, 0), 60, 40))
        self.send("select_all")
        self.send("explode")
        self.assertEqual(sum(s.closed for s in self.shapes), 1)
        self.assertTrue(all(isinstance(s, (PathShape, LineShape)) for s in self.shapes))


if __name__ == "__main__":
    unittest.main()
