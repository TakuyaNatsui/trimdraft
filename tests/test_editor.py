import math
import random
import unittest
from dataclasses import replace
from unittest.mock import patch

from trimdraft.editor import Editor, EventError
from trimdraft.editor.editor import UNDO_LIMIT
from trimdraft.editor.gallery import ITEMS
from trimdraft.files import from_dxf, to_dxf, to_emf, to_eps, to_print_page
from trimdraft.geometry import OPERATIONS, Arc, Line, bbox_of
from trimdraft.model import (
    ARROWS,
    DASHES,
    HATCHES,
    SCALES,
    SYMBOLS,
    ArcShape,
    CircleShape,
    Document,
    LineShape,
    PathShape,
    RectShape,
    RegionShape,
)
from trimdraft.model.picture import dot_pictures

PX = 0.2  # 1pxに相当する長さ。吸着の範囲は2mm、選択の範囲は1.2mmになる


class EditorCase(unittest.TestCase):
    def setUp(self):
        self.ed = Editor()

    def send(self, type, **values):
        self.ed.handle({"type": type, **values})

    def at(self, type, x, y, **keys):
        self.send(type, x=x, y=y, px=PX, **keys)

    def click(self, x, y, **keys):
        for type in ("move", "down", "up"):
            self.at(type, x, y, **keys)

    def drag(self, *points, **keys):
        self.at("move", *points[0], **keys)
        self.at("down", *points[0], **keys)
        for p in points[1:]:
            self.at("move", *p, **keys)
        self.at("up", *points[-1], **keys)

    def tool(self, name, item=None):
        self.send("tool", name=name, item=item)

    def load(self, *shapes):
        doc = Document()
        for s in shapes:
            doc = doc.add(s)
        self.ed.reset(doc)

    @property
    def shapes(self):
        return self.ed.doc.shapes


class DrawTest(EditorCase):
    def test_line_by_drag(self):
        self.tool("line")
        self.drag((0, 0), (20, 10))
        self.assertEqual(self.shapes, (LineShape((0, 0), (20, 10), id=1),))
        self.assertEqual(self.ed.tool.points, [])

    def test_line_chain_by_clicks(self):
        self.tool("line")
        for p in ((0, 0), (20, 0), (20, 10)):
            self.click(*p)
        self.send("escape")
        self.click(50, 50)
        self.assertEqual(
            self.shapes,
            (LineShape((0, 0), (20, 0), id=1), LineShape((20, 0), (20, 10), id=2)),
        )

    def test_line_chain_ends_when_closed(self):
        self.tool("line")
        for p in ((0, 0), (20, 0), (20, 10), (0, 0)):
            self.click(*p)
        self.assertEqual(len(self.shapes), 3)
        self.assertEqual(self.ed.tool.points, [])

    def test_line_chain_ends_by_double_click(self):
        self.tool("line")
        for p in ((0, 0), (20, 0), (20, 0)):
            self.click(*p)
        self.assertEqual(len(self.shapes), 1)
        self.assertEqual(self.ed.tool.points, [])

    def test_undo_in_chain_goes_back_one_segment(self):
        self.tool("line")
        for p in ((0, 0), (20, 0), (20, 10)):
            self.click(*p)
        self.send("undo")
        self.click(40, 0)
        self.assertEqual(
            self.shapes,
            (LineShape((0, 0), (20, 0), id=1), LineShape((20, 0), (40, 0), id=2)),
        )

    def test_undo_with_pending_point_keeps_earlier_shape(self):
        self.tool("rect")
        self.drag((0, 0), (20, 10))
        self.click(50, 50)
        self.send("undo")
        self.assertEqual(len(self.shapes), 1)
        self.assertEqual(self.ed.tool.points, [])

    def test_shift_constrains(self):
        self.tool("line")
        self.drag((0, 0), (30, 5), shift=True)
        self.drag((50, 0), (70, 15), shift=True)
        self.tool("rect")
        self.drag((100, 100), (80, 110), shift=True)
        self.assertEqual(
            self.shapes,
            (
                LineShape((0, 0), (30, 0), id=1),
                LineShape((50, 0), (70, 20), id=2),
                RectShape((80, 100), 20, 20, id=3),
            ),
        )

    def test_rect_and_circle(self):
        self.tool("rect")
        self.click(30, 20)
        self.click(10, 5)
        self.tool("circle")
        self.drag((50, 50), (50, 60))
        self.assertEqual(
            self.shapes,
            (RectShape((10, 5), 20, 15, id=1), CircleShape((50, 50), 10, id=2)),
        )

    def test_arc(self):
        self.tool("arc")
        self.click(-10, 0)
        self.click(10, 0)
        self.click(0, 10)
        (arc,) = self.shapes
        self.assertIsInstance(arc, ArcShape)
        self.assertAlmostEqual(arc.radius, 10)
        self.assertAlmostEqual(arc.sweep, -math.pi)

    def test_flat_arc_is_rejected_and_can_be_retried(self):
        self.tool("arc")
        for p in ((-10, 0), (10, 0), (0, 0)):
            self.click(*p)
        self.assertEqual(self.shapes, ())
        self.at("down", 0, 0)
        self.assertTrue(self.ed.message)
        self.click(0, 10)
        self.assertEqual(len(self.shapes), 1)

    def test_switching_tool_discards_pending_points(self):
        self.tool("rect")
        self.click(0, 0)
        self.tool("circle")
        self.click(10, 10)
        self.assertEqual(self.shapes, ())


class SnapTest(EditorCase):
    def snap_at(self, x, y):
        self.at("move", x, y)
        s = self.ed.tool.overlay().snap
        return s.kind, tuple(round(v, 6) for v in s.point)

    def test_kinds(self):
        self.load(LineShape((1, 1), (31, 31)), LineShape((1, 21), (21, 1)), CircleShape((77, 77), 9))
        self.tool("line")
        self.assertEqual(self.snap_at(1.5, 1), ("end", (1, 1)))
        self.assertEqual(self.snap_at(16.5, 16), ("mid", (16, 16)))
        self.assertEqual(self.snap_at(77.5, 77), ("center", (77, 77)))
        self.assertEqual(self.snap_at(86, 77.5), ("quad", (86, 77)))
        self.assertEqual(self.snap_at(42, 58), ("grid", (40, 60)))

    def test_intersection(self):
        self.load(LineShape((0, 3), (40, 3)), CircleShape((13, 0), 5))
        self.tool("line")
        self.assertEqual(self.snap_at(17.2, 3.3), ("int", (17, 3)))

    def test_arc_center_away_from_curve(self):
        self.load(ArcShape((3, 3), 50, 0.1, 0.2))
        self.tool("line")
        self.assertEqual(self.snap_at(3.5, 3), ("center", (3, 3)))

    def test_settings(self):
        self.load(LineShape((1, 1), (31, 31)))
        self.tool("line")
        self.send("settings", objectSnap=False)
        self.assertEqual(self.snap_at(1.2, 1), ("grid", (0, 0)))
        self.send("settings", gridSize=0.1)
        self.assertEqual(self.snap_at(0.31, 0.69), ("grid", (0.3, 0.7)))
        self.send("settings", gridSnap=False)
        self.assertEqual(self.snap_at(1.234, 1), (None, (1.234, 1)))
        with self.assertRaises(EventError):
            self.send("settings", gridSize=0)


class SelectTest(EditorCase):
    def setUp(self):
        super().setUp()
        self.load(
            RectShape((0, 0), 20, 10), CircleShape((50, 50), 10), LineShape((100, 0), (120, 0))
        )

    def test_click_selects_edge_only(self):
        self.click(10, 0.5)
        self.assertEqual(self.ed.selection, {1})
        self.click(10, 5)
        self.assertEqual(self.ed.selection, frozenset())

    def test_shift_click_toggles(self):
        self.click(10, 0)
        self.click(110, 0, shift=True)
        self.assertEqual(self.ed.selection, {1, 3})
        self.click(10, 0, shift=True)
        self.assertEqual(self.ed.selection, {3})

    def test_click_in_multiple_selection_narrows_to_one(self):
        self.send("select_all")
        self.click(110, 0)
        self.assertEqual(self.ed.selection, {3})

    def test_front_shape_wins(self):
        self.load(LineShape((0, 0), (20, 0)), LineShape((0, 0), (20, 0)))
        self.click(7, 0)
        self.assertEqual(self.ed.selection, {2})

    def test_marquee_right_needs_containment(self):
        self.drag((-5, -5), (55, 70))
        self.assertEqual(self.ed.selection, {1})

    def test_marquee_left_takes_touching(self):
        self.drag((55, 70), (-5, -5))
        self.assertEqual(self.ed.selection, {1, 2})

    def test_marquee_left_inside_circle_does_not_touch(self):
        self.drag((53, 53), (47, 47))
        self.assertEqual(self.ed.selection, frozenset())

    def test_marquee_cancel_restores_selection(self):
        self.click(110, 0)
        self.at("down", 60, 70, shift=True)
        self.at("move", -5, -5, shift=True)
        self.assertEqual(self.ed.selection, {1, 2, 3})
        self.send("escape")
        self.assertEqual(self.ed.selection, {3})

    def test_move_is_one_undo_step(self):
        self.drag((7, 0), (12, 0), (17, 21))
        self.assertEqual(self.ed.doc.get(1).corner, (10, 20))
        self.send("undo")
        self.assertEqual(self.ed.doc.get(1).corner, (0, 0))
        self.send("redo")
        self.assertEqual(self.ed.doc.get(1).corner, (10, 20))

    def test_move_snaps_grabbed_corner_to_other_shape(self):
        self.load(LineShape((0, 0), (10, 0)), LineShape((33, 33), (60, 33)))
        self.drag((9.8, 0.1), (20, 20), (32.5, 33.2))
        self.assertEqual(self.ed.doc.get(1), LineShape((23, 33), (33, 33), id=1))

    def test_move_does_not_snap_to_itself(self):
        self.load(LineShape((1, 1), (31, 31)))
        self.drag((1, 1), (2.2, 2.2))
        self.assertEqual(self.ed.doc.get(1), LineShape((0, 0), (30, 30), id=1))

    def test_shift_while_moving_keeps_axis(self):
        self.at("down", 7, 0)
        self.at("move", 28, 6, shift=True)
        self.at("up", 28, 6, shift=True)
        self.assertEqual(self.ed.doc.get(1).corner, (20, 0))

    def test_cancel_move(self):
        before = self.ed.doc
        self.at("down", 7, 0)
        self.at("move", 40, 40)
        self.send("escape")
        self.at("up", 40, 40)
        self.assertIs(self.ed.doc, before)
        self.assertEqual(self.ed.selection, {1})

    def test_tiny_movement_is_click(self):
        self.drag((7, 0), (7.5, 0.3))
        self.assertFalse(self.ed.dirty)

    def test_grip_resizes(self):
        self.click(7, 0)
        self.drag((20, 10), (30, 25))
        self.assertEqual(self.ed.doc.get(1), RectShape((0, 0), 30, 25, id=1))

    def test_grip_keeps_last_valid_shape(self):
        self.click(7, 0)
        self.drag((20, 10), (30, 25), (30, 0))
        self.assertEqual(self.ed.doc.get(1), RectShape((0, 0), 30, 25, id=1))

    def test_delete_and_undo(self):
        self.send("select_all")
        self.send("delete")
        self.assertEqual(self.shapes, ())
        self.assertEqual(self.ed.selection, frozenset())
        self.send("undo")
        self.assertEqual(len(self.shapes), 3)


class TrimToolTest(EditorCase):
    def setUp(self):
        super().setUp()
        # 縦線3本と、それを横切る横線
        self.load(
            LineShape((0, 0), (40, 0)),
            *(LineShape((x, -10), (x, 10)) for x in (10, 20, 30)),
        )
        self.tool("trim")

    def erased(self):
        return [s for s in self.ed.tool.overlay().erase]

    def test_hover_shows_part_without_changing(self):
        before = self.ed.doc
        self.at("move", 15, 0.5)
        self.assertEqual(self.erased(), [LineShape((10, 0), (20, 0))])
        self.assertIs(self.ed.doc, before)
        self.at("move", 15, 5)
        self.assertEqual(self.erased(), [])

    def test_click(self):
        self.click(15, 0)
        self.assertEqual(
            self.shapes,
            (
                LineShape((0, 0), (10, 0), id=1),
                LineShape((20, 0), (40, 0), id=5),
                *(LineShape((x, -10), (x, 10), id=i) for i, x in ((2, 10), (3, 20), (4, 30))),
            ),
        )
        self.assertEqual(self.erased(), [])
        self.send("undo")
        self.assertEqual(len(self.shapes), 4)
        self.assertFalse(self.ed.dirty)

    def test_click_just_outside_end(self):
        self.click(40.5, 0)
        self.assertEqual(self.ed.doc.get(1), LineShape((0, 0), (30, 0), id=1))

    def test_drag_cuts_everything_crossed_as_one_step(self):
        self.drag((5, 5), (25, 5), (35, 5))
        self.assertEqual([s.bbox[3] for s in self.shapes], [0, 0, 0, 0])
        self.send("undo")
        self.assertFalse(self.ed.dirty)
        self.send("redo")
        self.assertEqual([s.bbox[3] for s in self.shapes], [0, 0, 0, 0])

    def test_drag_uses_result_of_previous_cuts(self):
        """縦線を先に消すと、横線はその分だけ長く消える。"""
        self.drag((8, 5), (15, 5), (15, -5))
        self.assertEqual(self.ed.doc.get(2), LineShape((10, -10), (10, 0), id=2))
        self.assertEqual(self.ed.doc.get(1), LineShape((0, 0), (10, 0), id=1))
        self.ed.reset(Document().add(LineShape((0, 0), (40, 0))).add(LineShape((10, 0), (10, 10))))
        self.tool("trim")
        self.drag((8, 5), (15, 5), (15, -5))
        self.assertEqual(self.shapes, ())

    def test_drag_across_one_shape_twice(self):
        self.load(RectShape((0, 0), 20, 10), LineShape((-5, 5), (25, 5)), LineShape((10, -5), (10, 15)))
        self.tool("trim")
        self.drag((5, -3), (5, 13))
        # 矩形は下辺側と上辺側の2か所、横線は中央の1か所が消える
        self.assertAlmostEqual(self.ed.doc.get(1).chains[0].length, 30)
        self.assertEqual(self.ed.doc.get(2), LineShape((-5, 5), (0, 5), id=2))
        self.assertEqual(self.ed.doc.get(4), LineShape((10, 5), (25, 5), id=4))
        self.assertEqual(len(self.shapes), 4)

    def test_drag_across_pieces_left_by_previous_cuts(self):
        corners = [(0, 0), (0, 20), (10, 20), (10, 0), (20, 0), (20, 20)]
        self.load(
            PathShape(tuple(Line(a, b) for a, b in zip(corners, corners[1:]))),
            LineShape((-5, 5), (25, 5)),
            LineShape((-5, 15), (25, 15)),
        )
        self.tool("trim")
        self.drag((-3, 10), (23, 10))
        self.assertEqual(sorted(s.chains[0].length for s in self.shapes), [5, 5, 20, 20, 30, 30])

    def test_escape_during_drag_restores(self):
        self.at("down", 5, 5)
        self.at("move", 25, 5)
        self.assertTrue(self.ed.dirty)
        self.send("escape")
        self.assertFalse(self.ed.dirty)
        self.at("up", 25, 5)
        self.assertEqual(len(self.shapes), 4)
        self.assertEqual(self.ed.tool.name, "trim")
        self.assertFalse(self.ed.state()["canUndo"])

    def test_shift_stops_at_corner(self):
        self.load(RectShape((0, 0), 20, 10))
        self.tool("trim")
        self.at("move", 5, 0)
        self.assertEqual(self.erased()[0].kind, "path")
        self.click(5, 0, shift=True)
        (path,) = self.shapes
        self.assertIsInstance(path, PathShape)
        self.assertEqual([c.length for c in path.segments], [10, 20, 10])

    def test_circle_becomes_arc(self):
        self.load(CircleShape((0, 0), 10), LineShape((-20, 0), (20, 0)))
        self.tool("trim")
        self.click(0, 10)
        arc = self.ed.doc.get(1)
        self.assertIsInstance(arc, ArcShape)
        self.assertEqual(arc.radius, 10)
        self.assertAlmostEqual(abs(arc.sweep), math.pi)

    def test_undo_clears_highlight(self):
        self.click(15, 0)
        self.at("move", 25, 0)
        self.send("undo")
        self.assertEqual(self.erased(), [])


class ExtendToolTest(EditorCase):
    def setUp(self):
        super().setUp()
        self.load(
            LineShape((10, 0), (20, 0)), LineShape((30, -5), (30, 5)), RectShape((0, 20), 10, 10)
        )
        self.tool("extend")

    def test_preview_and_click(self):
        self.at("move", 19, 0)
        self.assertEqual(self.ed.tool.overlay().preview, [LineShape((20, 0), (30, 0))])
        self.click(19, 0)
        self.assertEqual(self.ed.doc.get(1), LineShape((10, 0), (30, 0), id=1))

    def test_impossible_cases_only_explain(self):
        for x, y in ((11, 0), (5, 20)):
            self.at("move", x, y)
            self.assertEqual(self.ed.message, "")
            self.at("down", x, y)
            self.assertTrue(self.ed.message)
        self.assertFalse(self.ed.dirty)


class CornerToolTest(EditorCase):
    def setUp(self):
        super().setUp()
        self.load(
            LineShape((0, 0), (20, 0)),
            LineShape((30, 5), (30, 25)),
            CircleShape((60, 60), 10),
            LineShape((0, 40), (20, 40 + 1e-7)),
        )
        self.tool("corner")

    def test_two_lines_become_path(self):
        self.click(10, 0)
        self.at("move", 30, 15)
        overlay = self.ed.tool.overlay()
        self.assertEqual(overlay.dimmed, {1, 2})
        self.click(30, 15)
        self.assertEqual([s.id for s in self.shapes], [1, 3, 4])
        self.assertEqual(self.ed.doc.get(1), overlay.preview[0].__class__(overlay.preview[0].segments, id=1))
        self.assertEqual([c.p1 for c in self.ed.doc.get(1).segments], [(30, 0), (30, 25)])
        self.assertIsNone(self.ed.tool.first)
        self.send("undo")
        self.assertFalse(self.ed.dirty)

    def test_problem_is_explained_and_first_pick_kept(self):
        self.at("down", 50, 60)
        self.assertTrue(self.ed.message)
        self.click(10, 0)
        self.at("move", 10, 40)  # ほぼ平行で、交点が扱える範囲の外になる
        self.assertTrue(self.ed.tool.overlay().label)
        self.at("down", 10, 40)
        self.assertTrue(self.ed.message)
        self.assertFalse(self.ed.dirty)
        self.click(30, 15)
        self.assertTrue(self.ed.dirty)

    def test_undo_only_drops_first_pick(self):
        self.click(10, 0)
        self.send("undo")
        self.assertIsNone(self.ed.tool.first)

    def test_close_path(self):
        self.tool("line")
        for p in ((5, 60), (0, 60), (0, 80), (20, 80), (20, 65)):
            self.click(*p)
        self.send("escape")
        self.send("escape")
        self.drag((-5, 55), (25, 85))
        self.send("join")
        self.tool("corner")
        self.click(3, 60)
        self.click(20, 70)
        self.assertTrue(self.shapes[-1].closed)
        self.assertAlmostEqual(self.shapes[-1].chains[0].length, 80)


class SplitJoinTest(EditorCase):
    def test_split_selected_only(self):
        self.load(
            LineShape((0, 0), (40, 0)), LineShape((10, -5), (10, 5)), LineShape((20, -5), (20, 5))
        )
        self.click(5, 0)
        self.click(10, 3, shift=True)
        self.send("split")
        self.assertEqual(len(self.shapes), 5)
        self.assertEqual(len(self.ed.selection), 4)
        self.assertEqual(self.ed.doc.get(3), LineShape((20, -5), (20, 5), id=3))
        self.send("undo")
        self.assertEqual(len(self.shapes), 3)

    def test_join_uses_gap_setting(self):
        self.load(LineShape((0, 0), (20, 0)), CircleShape((50, 50), 5), LineShape((20, 1), (20, 20)))
        self.send("select_all")
        self.send("join")
        self.assertFalse(self.ed.dirty)
        self.assertIn("0.1 mm", self.ed.message)
        self.send("settings", joinGap=1.5)
        self.send("join")
        self.assertEqual([s.kind for s in self.shapes], ["path", "circle"])
        self.assertEqual(self.ed.selection, {1, 2})
        for bad in (-1, 1000, None):
            with self.assertRaises(EventError):
                self.send("settings", joinGap=bad)

    def test_nothing_to_do(self):
        self.load(LineShape((0, 0), (20, 0)), LineShape((0, 10), (20, 10)))
        for command in ("split", "join"):
            self.ed.selection = frozenset()
            self.send(command)
            self.assertIn("選んで", self.ed.message)
            self.send("select_all")
            self.send(command)
            self.assertIn("ありません", self.ed.message)
        self.assertFalse(self.ed.dirty)


class CombineTest(EditorCase):
    def combine(self, operation):
        self.send("combine", operation=operation)

    def test_flange_drawn_by_mouse_only(self):
        """完了条件: 穴あきフランジを、作図と合成だけで描く。"""
        self.tool("circle")
        self.drag((0, 0), (50, 0))
        self.drag((0, 0), (20, 0))
        for x, y in ((35, 0), (0, 35), (-35, 0), (0, -35)):
            self.drag((x, y), (x + 5, y))
        self.send("select_all")
        self.combine("subtract")
        (flange,) = self.shapes
        self.assertIsInstance(flange, RegionShape)
        self.assertEqual(flange.loops[0], CircleShape((0, 0), 50))
        self.assertEqual(len(flange.loops), 6)
        self.assertEqual(self.ed.selection, {flange.id})
        area = math.pi * (2500 - 400 - 4 * 25)
        self.assertIn(f"穴 5個  面積 {area:.2f}", self.ed.state()["info"])
        self.assertEqual(Document.from_json(self.ed.export()).shapes, self.shapes)
        self.send("undo")
        self.assertEqual(len(self.shapes), 6)

    def test_subtract_from_first_clicked(self):
        self.load(CircleShape((0, 0), 10), RectShape((0, -20), 40, 40))
        for first, second, size in (((-10, 0), (40, 0), 1), ((40, 0), (-10, 0), 2)):
            self.click(*first)
            self.click(*second, shift=True)
            self.assertEqual(self.ed.state()["base"], size)
            self.combine("subtract")
            (result,) = self.shapes
            self.assertEqual(result.id, size)
            self.assertEqual(len(result.curves), 2 if size == 1 else 6)
            self.send("undo")
            self.send("escape")

    def test_marquee_subtracts_from_backmost(self):
        self.load(CircleShape((0, 0), 10), RectShape((0, -20), 40, 40))
        self.click(40, 0)
        self.drag((-30, -30), (60, 30))
        self.assertEqual(self.ed.state()["base"], 1)
        self.click(40, 0)
        self.click(-10, 0, shift=True)
        self.assertEqual((self.ed.state()["base"], self.ed.selection), (2, {1, 2}))

    def test_result_keeps_place_and_untouched_shapes(self):
        far = RectShape((100, 0), 5, 5)
        self.load(LineShape((0, 50), (9, 50)), RectShape((0, 0), 10, 10), far, CircleShape((10, 5), 2))
        self.ed.selection = frozenset({2, 3, 4})
        self.combine("union")
        self.assertEqual([s.id for s in self.shapes], [1, 2, 3])
        self.assertEqual(self.shapes[2], replace(far, id=3))
        self.assertEqual(self.ed.selection, {2, 3})
        self.assertIn("1個はそのまま", self.ed.message)

    def test_fragment(self):
        self.load(RectShape((0, 0), 10, 10), RectShape((5, 0), 10, 10))
        self.send("select_all")
        self.combine("fragment")
        self.assertEqual(
            sorted((s.corner, s.width) for s in self.shapes),
            [((0, 0), 5), ((5, 0), 5), ((10, 0), 5)],
        )

    def test_impossible_cases_only_explain(self):
        self.load(
            RectShape((0, 0), 10, 10),
            RectShape((50, 0), 10, 10),
            LineShape((0, 5), (20, 5)),
            RectShape((-5, -5), 30, 30),
        )
        before = self.ed.doc
        for ids, operation in (
            ((), "union"), ((1,), "union"), ((1, 2), "union"), ((1, 2), "intersect"),
            ((1, 3), "union"), ((1, 4), "subtract"),
        ):  # fmt: skip
            self.ed.selection = frozenset(ids)
            self.ed.first_pick = 1
            self.combine(operation)
            self.assertTrue(self.ed.message, (ids, operation))
            self.assertIs(self.ed.doc, before)

    def test_explode(self):
        plate = RegionShape((RectShape((0, 0), 40, 30), CircleShape((20, 15), 5)))
        self.load(plate, CircleShape((100, 0), 5))
        self.send("select_all")
        self.send("explode")
        self.assertEqual(len(self.shapes), 3)
        self.assertEqual(self.shapes[1], CircleShape((20, 15), 5, id=3))
        self.send("explode")
        self.assertEqual([s.kind for s in self.shapes].count("line"), 4)
        self.send("explode")
        self.assertIn("分解できません", self.ed.message)


class RegionEditTest(EditorCase):
    """穴あき図形を、線の編集ツールで扱う。"""

    def setUp(self):
        super().setUp()
        holes = CircleShape((10, 15), 5), CircleShape((30, 15), 5)
        self.load(RegionShape((RectShape((0, 0), 40, 30), *holes)))

    def kinds(self):
        return [[p.kind for p in s.parts] for s in self.shapes]

    def test_move_and_resize_hole(self):
        self.click(35, 15)
        self.drag((35, 15), (40, 15))
        self.assertEqual(self.shapes[0].loops[2].radius, 10)
        self.drag((20, 0), (20, -10))
        self.assertEqual(self.shapes[0].loops[0].height, 40)

    def test_trim_removes_uncut_hole(self):
        self.tool("trim")
        self.click(10, 20)
        self.assertEqual(self.kinds(), [["rect", "circle"]])
        self.click(30, 20)
        self.assertEqual(self.kinds(), [["rect"]])

    def test_trim_outline_leaves_holes(self):
        self.tool("line")
        self.drag((20, -10), (20, 40))
        self.tool("trim")
        self.click(0, 25)
        self.assertEqual(self.kinds(), [["circle"], ["circle"], ["path"], ["line"]])

    def test_trim_part_of_hole(self):
        self.load(*self.shapes, LineShape((30, 0), (30, 30)))
        self.tool("trim")
        self.drag((33, 15), (37, 15))
        self.assertEqual(self.kinds(), [["rect", "circle"], ["arc"], ["line"]])

    def test_split_and_join_accept_regions(self):
        self.load(*self.shapes, LineShape((30, 0), (30, 30)))
        self.send("select_all")
        self.send("join")
        self.assertEqual(len(self.shapes), 2)
        self.send("split")
        kinds = [s.kind for s in self.shapes]
        self.assertEqual([kinds.count(k) for k in ("arc", "circle", "line", "path")], [2, 1, 3, 2])

    def test_hole_touching_outline_is_a_cut(self):
        plate = RegionShape((RectShape((0, 0), 40, 10), CircleShape((20, 5), 5)))
        self.load(plate)
        self.ed.selection = frozenset({1})
        self.send("split")
        self.assertEqual(self.kinds(), [["path"], ["path"], ["arc"], ["arc"]])
        self.load(plate)
        self.tool("trim")
        self.click(0, 5)
        self.assertEqual(self.kinds(), [["circle"], ["path"]])
        self.assertAlmostEqual(self.shapes[1].bbox[0], 20)

    def test_fillet_one_corner_of_outline(self):
        self.tool("fillet")
        self.click(1, 1)
        self.assertEqual(self.kinds(), [["path", "circle", "circle"]])


class FinishToolTest(EditorCase):
    def test_fillet_preview_and_click(self):
        self.load(RectShape((0, 0), 40, 30))
        self.tool("fillet")
        self.send("field", index=0, value=4)
        self.at("move", 39, 29)
        overlay = self.ed.state()["overlay"]
        self.assertEqual((overlay["label"], overlay["dimmed"]), ("半径 4", [1]))
        self.assertEqual(self.shapes, (RectShape((0, 0), 40, 30, id=1),))
        self.click(39, 29)
        (shape,) = self.shapes
        self.assertEqual([c.radius for c in shape.curves if isinstance(c, Arc)], [4])
        self.assertAlmostEqual(shape.distance((40, 30)), 4 * (math.sqrt(2) - 1))
        self.send("undo")
        self.click(1, 1, shift=True)
        self.assertEqual(len(self.shapes[0].curves), 8)

    def test_chamfer(self):
        self.load(PathShape((Line((0, 0), (20, 0)), Line((20, 0), (20, 20)))))
        self.tool("chamfer")
        self.click(20, 0)
        self.assertIn(Line((18, 0), (20, 2)), self.shapes[0].curves)

    def test_two_separate_lines(self):
        self.load(
            LineShape((20, 0), (40, -10)), LineShape((20, 0), (0, 0)), LineShape((20, 0), (20, 20))
        )
        self.tool("fillet")
        self.click(19, 1)
        self.assertEqual([len(s.curves) for s in self.shapes], [1, 3])
        ends = {self.shapes[1].curves[0].p0, self.shapes[1].curves[-1].p1}
        self.assertEqual(ends, {(0, 0), (20, 20)})

    def test_path_returning_to_start(self):
        """閉じていないが、両端が同じ位置にある連続線。"""
        points = (0, 0), (20, 0), (20, 20), (0, 0)
        self.load(PathShape(tuple(Line(a, b) for a, b in zip(points, points[1:]))))
        self.tool("fillet")
        self.send("field", index=0, value=1)
        self.click(0, 0)
        (shape,) = self.shapes
        self.assertEqual((shape.closed, len(shape.curves)), (True, 4))

    def test_separate_line_and_arc_become_closed(self):
        self.load(LineShape((-10, 0), (10, 0)), ArcShape((0, 0), 10, 0, math.pi))
        self.tool("fillet")
        self.send("field", index=0, value=2)
        self.click(10, 0, shift=True)
        (shape,) = self.shapes
        self.assertTrue(shape.closed)
        self.assertEqual(len(shape.curves), 4)

    def test_too_large_is_explained(self):
        self.load(RectShape((0, 0), 40, 30))
        self.tool("fillet")
        self.send("field", index=0, value=31)
        self.at("move", 0, 0)
        self.assertIn("大きすぎ", self.ed.state()["overlay"]["label"])
        for p in ((0, 0), (20, 15)):
            self.click(*p)
            self.assertEqual(len(self.shapes[0].curves), 4)
        self.at("down", 20, 15)
        self.assertIn("角の近く", self.ed.message)

    def test_offset_both_sides(self):
        self.load(RectShape((0, 0), 40, 30))
        self.tool("offset")
        for q, corner in (((-3, 15), (-5, -5)), ((3, 15), (5, 5))):
            self.click(0, 15)
            self.at("move", *q)
            self.assertEqual(self.ed.state()["overlay"]["label"], "距離 5")
            self.click(*q)
            self.assertEqual(self.shapes[-1].corner, corner)
        self.assertEqual([s.kind for s in self.shapes], ["rect"] * 3)
        self.assertEqual(self.shapes[0].width, 40)

    def test_offset_open_line_and_region(self):
        plate = RegionShape((RectShape((50, 0), 40, 40), CircleShape((70, 20), 8)))
        self.load(LineShape((0, 0), (20, 0)), plate)
        self.tool("offset")
        self.click(10, 0)
        self.click(10, 9)
        self.assertEqual(self.shapes[-1], LineShape((0, 5), (20, 5), id=3))
        self.click(50, 20)
        self.click(70, 20)  # 穴の中は面の外側なので、面が広がって穴が縮む
        outer, hole = self.shapes[-1].loops
        self.assertEqual((outer.width, round(hole.radius, 9)), (50, 3))

    def test_offset_too_far(self):
        self.load(CircleShape((0, 0), 4))
        self.tool("offset")
        self.click(4, 0)
        self.at("move", 0, 0)
        self.assertIn("残りません", self.ed.state()["overlay"]["label"])
        self.at("down", 0, 0)
        self.assertIn("残りません", self.ed.message)
        self.assertEqual(len(self.shapes), 1)
        self.send("escape")
        self.assertIsNone(self.ed.tool.source)
        self.assertEqual(self.ed.tool.name, "offset")

    def test_size_setting(self):
        self.assertEqual(self.ed.state()["fields"], [])
        with self.assertRaises(EventError):
            self.send("field", index=0, value=3)
        self.tool("chamfer")
        self.assertEqual(
            self.ed.state()["fields"],
            [{"label": "面取り", "unit": "mm", "value": 2, "locked": True}],
        )
        for bad in (0, -1, 1e6, None):
            self.send("field", index=0, value=bad)
            self.assertIn("0.001～100000", self.ed.message)
        with self.assertRaises(EventError):
            self.send("field", index=0, value="3")
        self.send("field", index=0, value=3)
        self.tool("fillet")
        self.assertEqual(self.ed.state()["fields"][0]["value"], 5)
        self.tool("chamfer")
        self.assertEqual(self.ed.state()["fields"][0]["value"], 3)


class RandomOperationTest(EditorCase):
    """でたらめに操作しても、保存でき、すべて元に戻せること。"""

    def test_seed_00(self):
        self.check_random_operations(0)

    def test_seed_01(self):
        self.check_random_operations(1)

    def test_seed_02(self):
        self.check_random_operations(2)

    def test_seed_03(self):
        self.check_random_operations(3)

    def test_seed_04(self):
        self.check_random_operations(4)

    def test_seed_05(self):
        self.check_random_operations(5)

    def test_seed_06(self):
        self.check_random_operations(6)

    def test_seed_07(self):
        self.check_random_operations(7)

    def test_seed_08(self):
        self.check_random_operations(8)

    def test_seed_09(self):
        self.check_random_operations(9)

    def test_seed_10(self):
        self.check_random_operations(10)

    def test_seed_11(self):
        self.check_random_operations(11)

    def test_seed_12(self):
        self.check_random_operations(12)

    def test_seed_13(self):
        self.check_random_operations(13)

    def test_seed_14(self):
        self.check_random_operations(14)

    def test_seed_15(self):
        self.check_random_operations(15)

    def test_seed_16(self):
        self.check_random_operations(16)

    def test_seed_17(self):
        self.check_random_operations(17)

    def test_seed_18(self):
        self.check_random_operations(18)

    def test_seed_19(self):
        self.check_random_operations(19)

    def test_seed_20(self):
        self.check_random_operations(20)

    def test_seed_21(self):
        self.check_random_operations(21)

    def test_seed_22(self):
        self.check_random_operations(22)

    def test_seed_23(self):
        self.check_random_operations(23)

    def test_seed_24(self):
        self.check_random_operations(24)

    def test_seed_25(self):
        self.check_random_operations(25)

    def test_seed_26(self):
        self.check_random_operations(26)

    def test_seed_27(self):
        self.check_random_operations(27)

    def test_seed_28(self):
        self.check_random_operations(28)

    def test_seed_29(self):
        self.check_random_operations(29)

    def test_seed_30(self):
        self.check_random_operations(30)

    def test_seed_31(self):
        self.check_random_operations(31)

    def test_seed_32(self):
        self.check_random_operations(32)

    def test_seed_33(self):
        self.check_random_operations(33)

    def test_seed_34(self):
        self.check_random_operations(34)

    def test_seed_35(self):
        self.check_random_operations(35)

    @patch("trimdraft.editor.editor.UNDO_LIMIT", 10**6)
    def check_random_operations(self, seed):
        rng = random.Random(seed)
        start = self.ed.doc
        combined, dimensions, kinds, grouped = 0, set(), set(), False
        if seed % 2:
            self.send("settings", gridSnap=False, objectSnap=False)
        for _ in range(155):  # 36種類の乱数を合わせて、操作ごとに100回以上になる
            kind = rng.choice(
                ["draw"] * 5
                + ["trim"] * 3
                + ["combine"] * 3
                + ["extend", "corner", "split", "join", "explode", "undo"]
                + ["fillet", "chamfer", "offset"]
                + ["gallery"] * 2
                + ["polyline", "curve", "bezier", "arrow", "paint", "style", "transform", "order", "grip"]
                + ["dimension"] * 3
                + ["center", "hatch", "move", "sheet", "measure"]
                + ["wire", "symbol", "text"] * 3
                + ["align", "distribute", "duplicate", "copy", "delete"]
                + ["group"] * 3
                + ["ungroup"]
            )
            keys = {"shift": rng.random() < 0.3}
            spots = [(rng.uniform(0, 60), rng.uniform(0, 60)) for _ in range(4)]
            if kind == "draw":
                self.tool(rng.choice(("line", "rect", "circle", "arc", "center_arc")))
                for p in spots[:3]:
                    self.click(*p, **keys)
                    if self.ed.state()["fields"] and rng.random() < 0.3:
                        self.send("field", index=0, value=rng.uniform(-5, 60))
                        self.send("confirm")
            elif kind == "trim" and rng.random() < 0.5:
                self.tool("trim")
                self.drag(*spots, **keys)
            elif kind == "combine":
                for name in ("rect", "circle"):
                    self.tool(name)
                    self.drag(*rng.sample(spots, 2))
                self.tool("select")
                self.ed.selection = frozenset(s.id for s in self.shapes if s.closed)
                self.send(kind, operation=rng.choice(OPERATIONS))
                combined += "合成して" in self.ed.message
            elif kind in ("split", "join", "explode", "ungroup"):
                self.tool("select")
                self.drag(*spots[:2])
                self.send(kind)
            elif kind == "group":
                self.tool("select")
                ids = [s.id for s in self.shapes]
                self.ed.selection = frozenset(rng.sample(ids, min(len(ids), rng.randint(2, 4))))
                self.send(kind)
            elif kind == "undo":
                self.send("undo")
            elif kind == "gallery":
                self.tool("shape", rng.choice(list(ITEMS)))
                self.drag(*spots[:2], **keys)
            elif kind in ("polyline", "curve", "arrow", "paint", "hatch"):
                self.tool(kind)
                for p in spots[: rng.randint(1, 4)]:
                    self.click(*p, **keys)
                if rng.random() < 0.5:
                    self.click(*spots[0])
                self.send("enter")
            elif kind == "bezier":
                self.tool(kind)
                for p in spots[: rng.randint(1, 4)]:
                    if rng.random() < 0.6:
                        self.drag(p, (p[0] + rng.uniform(-15, 15), p[1] + rng.uniform(-15, 15)), **keys)
                    else:
                        self.click(*p, **keys)
                if rng.random() < 0.5:
                    self.click(*spots[0])
                self.send("enter")
            elif kind in ("style", "transform", "order"):
                self.tool("select")
                self.drag(*spots[:2])
                changes = {
                    "stroke": rng.choice(("none", "#ff0000", "#0000ff")),
                    "fill": rng.choice(("none", "none", "#ffff00")),
                    "width": rng.choice((0.18, 0.7, 3)),
                    "dash": rng.choice(list(DASHES)),
                    "start": rng.choice(ARROWS),
                    "end": rng.choice(ARROWS),
                    "hatch": rng.choice(list(HATCHES)),
                }
                self.send(
                    kind,
                    turn=rng.choice(("left", "right", "flip_x", "flip_y")),
                    to=rng.choice(("front", "back")),
                    **dict(rng.sample(list(changes.items()), 2)),
                )
            elif kind == "wire":
                self.tool(kind)
                ends = [p for s in self.shapes for p, _ in s.snap_points] + spots
                for p in rng.choices(ends, k=rng.randint(2, 4)):
                    self.click(*p, **keys)
                self.send("enter")
            elif kind == "symbol":
                self.tool(kind, rng.choice(list(SYMBOLS)))
                self.send("transform", turn=rng.choice(("left", "right", "flip_x", "flip_y")))
                ends = [p for s in self.shapes for p, _ in s.snap_points] + spots
                for p in rng.choices(ends, k=2):
                    self.click(*p)
            elif kind == "text":
                self.tool("select")
                places = [s.curves[0].point(0.5) for s in self.shapes] + spots
                if rng.random() < 0.7:
                    self.at("double", *rng.choice(places))
                else:
                    self.tool("text")
                    self.click(*spots[0])
                self.send("text", content=rng.choice(("文字", "a\nb\nc", "はい", "")))
            elif kind in ("align", "distribute", "duplicate", "copy", "delete"):
                self.tool("select")
                self.drag(*spots[:2])
                if len(self.ed.selection) < 8:  # 図形が増えすぎないようにする
                    to = rng.choice(("left", "center", "right", "top", "middle", "bottom"))
                    self.send(kind, to=to, axis=rng.choice("xy"))
                    if kind == "copy":
                        self.send("paste")
            elif kind == "sheet":
                self.send(kind, size=rng.choice(("none", "A4")), scale=rng.choice(SCALES[2:6]))
            elif kind == "move":
                self.tool("select")
                self.drag(*spots[:2])
                if self.ed.selection:
                    s = self.ed.doc.get(rng.choice(sorted(self.ed.selection)))
                    self.drag(rng.choice(s.curves).point(rng.random()), spots[2], **keys)
            elif kind == "measure":
                self.tool("select")
                if self.shapes:
                    self.ed.selection = frozenset({rng.choice(self.shapes).id})
                    if fields := self.ed.state()["fields"]:
                        value = "2×<>" if fields[0]["value"].__class__ is str else rng.uniform(-5, 60)
                        self.send("field", index=0, value=value)
            elif kind == "grip":
                self.tool("select")
                if self.shapes:
                    self.ed.selection = frozenset({rng.choice(self.shapes).id})
                    if grips := self.ed.tool.overlay().grips:
                        self.drag(rng.choice(grips)[0], *spots[:2], **keys)
            else:
                self.tool(kind)
                if kind in self.ed.sizes:
                    self.send("field", index=0, value=rng.uniform(0.5, 5))
                for _ in range(3 if kind == "dimension" else 2):
                    if not self.shapes:
                        break
                    c = rng.choice(rng.choice(self.shapes).curves)
                    self.click(*c.point(rng.choice((0, 1, rng.random()))), **keys)
            self.assertNotIn("複雑", self.ed.message)
            self.ed.state()
            doc = self.ed.doc
            loaded = Document.from_json(doc.to_json())
            self.assertEqual((loaded.shapes, loaded.sheet), (doc.shapes, doc.sheet))
            self.assertEqual(loaded.live_groups, doc.live_groups)
            grouped = grouped or bool(doc.live_groups)
            self.assertEqual({s.unit for s in self.shapes if s.is_note} - {doc.sheet.unit}, set())
            dimensions |= {s.kind for s in self.shapes if s.is_note}
            kinds |= {s.kind for s in self.shapes}
        self.assertGreater(len(self.ed._undo), 30)
        self.assertGreater(combined, 0)
        self.assertTrue(grouped)
        self.assertGreater(len(dimensions), 0)
        self.assertLessEqual({"wire", "symbol", "text"}, kinds)
        # どんな図面でも書き出せて、DXFは同じ範囲に読み戻せる
        for write in (to_print_page, to_emf, to_eps):
            write(self.ed.doc)
        self.assertNotIn("読めなかった", from_dxf(to_dxf(self.ed.doc)).note)
        plain = self.ed.doc.update(  # 矢印は、図形の範囲から少しはみ出す
            s.with_style(replace(s.style, start="none", end="none")) for s in self.shapes
        )
        # 接続点の黒丸も、図面の端になることがある
        dots = [c.bbox for p in dot_pictures(plain) for loop in p.loops for c in loop.curves]
        corners = [p for x0, y0, x1, y1 in (plain.bounds, *dots) for p in ((x0, y0), (x1, y1))]
        for a, b in zip(bbox_of(corners), from_dxf(to_dxf(plain)).doc.bounds, strict=True):
            self.assertAlmostEqual(a, b, 5)
        self.send("tool", name="select")
        while self.ed._undo:
            self.send("undo")
        self.assertIs(self.ed.doc, start)


class StateTest(EditorCase):
    def test_scene_is_sent_only_when_changed(self):
        rev = self.ed.state()["rev"]
        self.at("move", 1, 1)
        self.assertNotIn("scene", self.ed.state(rev))
        self.tool("line")
        self.drag((0, 0), (10, 0))
        self.assertEqual(len(self.ed.state(rev)["scene"]["shapes"]), 1)

    def test_undo_limit(self):
        self.tool("circle")
        for _ in range(UNDO_LIMIT + 5):
            self.drag((0, 0), (10, 0))
        while self.ed._undo:
            self.send("undo")
        self.assertEqual(len(self.shapes), 5)

    def test_dirty_follows_save_and_undo(self):
        self.tool("line")
        self.drag((0, 0), (10, 0))
        self.assertTrue(self.ed.dirty)
        self.ed.export()
        self.drag((0, 10), (10, 10))  # 書き込み中に加えた変更は未保存として残る
        self.send("saved")
        self.assertTrue(self.ed.dirty)
        self.send("undo")
        self.assertFalse(self.ed.dirty)

    def test_bad_events(self):
        for event in (
            {},
            {"type": "nothing"},
            {"type": ["down"]},
            {"type": "tool", "name": ["line"]},
            {"type": "down", "x": 0, "y": 0},
            {"type": "down", "x": "0", "y": 0, "px": 1},
            {"type": "down", "x": math.nan, "y": 0, "px": 1},
            {"type": "down", "x": 0, "y": 0, "px": 0},
        ):
            with self.subTest(event), self.assertRaises(EventError):
                self.ed.handle(event)

    def test_too_large_shape_is_reported(self):
        self.tool("line")
        self.drag((0, 0), (1e9, 0))
        self.assertEqual(self.shapes, ())


if __name__ == "__main__":
    unittest.main()
