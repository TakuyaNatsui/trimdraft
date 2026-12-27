import math
import unittest

from trimdraft.geometry import pieces, sine_wave
from trimdraft.model import ArcShape, PresetShape, ShapeError

from .test_editor import EditorCase


class CenterArcTest(EditorCase):
    def setUp(self):
        super().setUp()
        self.tool("center_arc")
        self.click(0, 0)
        self.click(20, 0)

    def turn_to(self, last, step):
        for a in range(0, last + step, step):
            self.at("move", *self.spot(a))

    def spot(self, degrees, r=30):
        return r * math.cos(math.radians(degrees)), r * math.sin(math.radians(degrees))

    def test_direction_follows_cursor(self):
        for last, step in ((250, 10), (-250, -10), (90, 10), (-90, -10)):
            with self.subTest(last):
                self.turn_to(last, step)
                self.click(*self.spot(last))
                arc = self.shapes[-1]
                self.assertIsInstance(arc, ArcShape)
                self.assertEqual((arc.center, arc.radius), ((0, 0), 20))  # 終点の距離は使わない
                self.assertAlmostEqual(math.degrees(arc.sweep), last)
                self.click(0, 0)
                self.click(20, 0)

    def test_going_back_over_start_reverses(self):
        self.turn_to(30, 10)
        for a in (20, 10, -10, -20):
            self.at("move", *self.spot(a))
        self.click(*self.spot(-40))
        self.assertAlmostEqual(math.degrees(self.shapes[0].sweep), -40)

    def test_more_than_one_turn_starts_over(self):
        self.turn_to(380, 10)
        self.click(*self.spot(20))
        self.assertAlmostEqual(math.degrees(self.shapes[0].sweep), 20)

    def test_click_without_moving_takes_shorter_way(self):
        for type in ("down", "up"):
            self.at(type, 0, -20)
        self.assertAlmostEqual(math.degrees(self.shapes[0].sweep), -90)

    def test_numbers(self):
        self.at("move", *self.spot(20))
        self.send("field", index=0, value=270)
        self.assertEqual([f["label"] for f in self.ed.state()["fields"]], ["終点の角度", "中心角"])
        self.assertAlmostEqual(self.ed.state()["fields"][1]["value"], 270)
        self.send("field", index=1, value=45)  # 後から入れた方を使う
        self.send("confirm")
        self.assertAlmostEqual(math.degrees(self.shapes[0].sweep), 45)
        self.click(0, 0)
        self.at("move", 10, 10)
        self.send("field", index=0, value=8)
        self.send("field", index=1, value=30)
        self.send("confirm")
        self.at("move", 20, 0)
        self.send("field", index=1, value=360)
        self.assertIn("中心角", self.ed.state()["overlay"]["label"])
        self.send("field", index=1, value=60)
        self.send("confirm")
        arc = self.shapes[1]
        self.assertAlmostEqual(arc.radius, 8)
        self.assertEqual([round(math.degrees(v), 6) for v in (arc.angle, arc.sweep)], [30, -60])

    def test_center_and_start_make_no_arc(self):
        for p in ((0, 0), (30, 0)):
            self.click(*p)
            self.assertEqual(self.shapes, ())
            self.assertEqual(self.ed.tool.name, "center_arc")
        self.send("escape")
        self.assertEqual(self.ed.tool.points, [])

    def test_shift_steps(self):
        self.click(*self.spot(52), shift=True)
        self.assertAlmostEqual(math.degrees(self.shapes[0].sweep), 45)

    def test_ends_can_be_changed_later(self):
        for side in (1, -1):
            arc = ArcShape((5, 5), 10, 0.0, side * math.pi / 2)
            first, last = arc.with_measure(2, -30), arc.with_measure(3, 180)
            self.assertAlmostEqual(first.measures[3][2], arc.measures[3][2])
            self.assertAlmostEqual(first.measures[2][2], -30)
            self.assertAlmostEqual(math.degrees(first.sweep), side * (120 if side > 0 else 60))
            self.assertEqual(last.angle, arc.angle)
            self.assertAlmostEqual(math.degrees(last.sweep), side * 180)
            with self.assertRaises(ShapeError):
                arc.with_measure(3, 360)


class CurvePresetTest(EditorCase):
    def draw(self, item, a, b, **keys):
        self.tool("shape", item)
        self.drag(a, b, **keys)
        return self.shapes[-1]

    def near(self, p, q):
        for a, b in zip(p, q, strict=True):
            self.assertAlmostEqual(a, b, 6)

    def test_quarter_ellipse_runs_from_first_point_to_second(self):
        corners = ((0, 0), (40, 20)), ((40, 20), (0, 0)), ((0, 20), (40, 0)), ((40, 0), (0, 20))
        for a, b in corners:
            s = self.draw("quarter_ellipse", a, b)
            (chain,) = s.chains
            self.assertFalse(s.closed)
            self.near(chain.p0, a)
            self.near(chain.p1, b)
            self.near(s.bbox, (0, 0, 40, 20))
            for c in chain.curves:  # 中心は、始点の真上か真下で、終点の真横
                x, y = c.point(0.5)
                self.assertAlmostEqual(((x - a[0]) / 40) ** 2 + ((y - b[1]) / 20) ** 2, 1, 3)
        self.assertEqual(len(self.draw("quarter_ellipse", (0, 0), (30, 20), shift=True).curves), 1)  # 真円

    def test_sine(self):
        s = self.draw("sine", (0, 30), (80, 10))
        self.near(s.bbox, (0, 10, 80, 30))
        self.near((*s.chains[0].p0, *s.chains[0].p1), (0, 20, 80, 20))
        self.assertEqual(len(pieces(s.chains[0])), 1)  # 1本の曲線として扱う
        for i in range(401):
            p = 0.2 * i, 20 + 10 * math.sin(math.tau * i / 400)
            self.assertLess(s.distance(p), 3e-3)
        self.send("field", index=0, value=100)
        self.near(self.shapes[0].bbox, (0, 10, 100, 30))

    def test_sine_of_extreme_sizes(self):
        for w, h in ((0.01, 1000), (1000, 0.01), (0.01, 0.01), (1e5, 1e5)):
            curves = sine_wave(w, h)
            self.assertLess(len(curves), 400)
            top = max(c.bbox[3] for c in curves)
            self.assertAlmostEqual(top / h, 1, 6)

    def test_two_periods_join_smoothly(self):
        self.load(PresetShape("sine", (20, 0), 40, 20), PresetShape("sine", (60, 0), 40, 20))
        self.send("select_all")
        self.send("join")
        (s,) = self.shapes
        self.assertEqual(len(pieces(s.chains[0])), 1)

    def test_curves_can_be_trimmed(self):
        self.draw("sine", (0, 10), (40, -10))
        self.tool("line")
        self.click(20, -15)
        self.click(20, 15)
        self.send("escape")
        self.tool("trim")
        self.click(30, -10)
        self.near(self.shapes[0].bbox, (0, 0, 20, 10))


if __name__ == "__main__":
    unittest.main()
