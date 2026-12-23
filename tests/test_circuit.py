"""記号・文字の図形と、配線・記号・文字のツール、整列、複製。"""

import json
import math
import random
import unittest
from dataclasses import replace

from tests.test_editor import EditorCase, EventError
from trimdraft.editor.gallery import SYMBOL_GROUPS, symbol_catalog
from trimdraft.editor.tools import pivot_of
from trimdraft.geometry import Motion, dist
from trimdraft.geometry.route import DOWN, LEFT, RIGHT, UP
from trimdraft.model import (
    SYMBOLS,
    CircleShape,
    CurveShape,
    Document,
    DocumentError,
    LineShape,
    PathShape,
    RectShape,
    ShapeError,
    Style,
    SymbolShape,
    TextShape,
    WireShape,
)

QUARTER = math.pi / 2


def symbol(name, x, y, angle=0.0, **values):
    return SymbolShape(name, (x, y), angle, **values)


class TextShapeTest(unittest.TestCase):
    def test_lines(self):
        t = TextShape((10, 20), "一行目\n\n三行目", 2, align="center")
        texts = t.marks.texts
        self.assertEqual([x.content for x in texts], ["一行目", "三行目"])
        self.assertAlmostEqual((texts[0].at[1] + texts[1].at[1]) / 2 + 1, 20)  # 全体の真ん中
        self.assertAlmostEqual(texts[0].at[1] - texts[1].at[1], 2 * 2 * 1.8)
        x0, y0, x1, y1 = t.bbox
        self.assertAlmostEqual((x0 + x1) / 2, 10)
        self.assertAlmostEqual((y0 + y1) / 2, 20)
        self.assertAlmostEqual(y1 - y0, 2 * (1 + 2 * 1.8))

    def test_box(self):
        for align, side in (("left", 0), ("center", 0.5), ("right", 1)):
            t = TextShape((0, 0), "abcdef", 5, align=align)
            x0, _, x1, _ = t.bbox
            self.assertAlmostEqual(x0 + (x1 - x0) * side, 0)
        t = TextShape((0, 0), "abcdef", 5, angle=QUARTER)
        x0, y0, x1, y1 = t.bbox
        self.assertAlmostEqual(y0, 0)
        self.assertGreater(y1, 10)
        self.assertEqual(t.distance((0, 5)), 0)
        self.assertAlmostEqual(t.distance((5, 5)), 2.5)

    def test_turned_text_stays_readable(self):
        t = TextShape((10, 0), "abc", 5)
        half = t.transformed(Motion.about((0, 0), math.pi))
        self.assertAlmostEqual(half.angle, 0)
        self.assertEqual(half.align, "right")
        for a, b in zip(half.bbox, (-t.bbox[2], -t.bbox[3], -t.bbox[0], -t.bbox[1])):
            self.assertAlmostEqual(a, b)
        mirrored = t.transformed(Motion.about((0, 0), 0, True))
        self.assertEqual((mirrored.align, round(mirrored.angle, 9)), ("right", 0))
        for quarter in (1, 3):
            turned = t.transformed(Motion.about((0, 0), quarter * QUARTER))
            self.assertAlmostEqual(turned.angle, QUARTER)
            self.assertAlmostEqual(turned.bbox[1 if quarter == 1 else 3], 10 if quarter == 1 else -10)

    def test_content(self):
        self.assertEqual(TextShape.cleaned("\r\n\ta  \r\nb \n\n"), "    a\nb")
        for content in ("", "  \n ", "a\x00", "あ" * 2001):
            with self.assertRaises(ShapeError):
                TextShape((0, 0), content)
        for height in (0, -1, 2000, math.nan):
            with self.assertRaises(ShapeError):
                TextShape((0, 0), "a", height)

    def test_measures_and_style(self):
        t = TextShape((0, 0), "a").with_measure(0, 7).with_measure(1, 30)
        self.assertEqual(t.height, 7)
        self.assertAlmostEqual(t.angle, math.radians(30))
        styled = t.with_style(Style(stroke=None, fill="#ffffff", hatch="left", start="arrow"))
        self.assertEqual(styled.style, Style(fill="#ffffff"))
        self.assertEqual(TextShape((0, 0), "開始\n終了").describe(), "文字 開始…")

    def test_saved(self):
        t = TextShape((1, 2), "a\nb", 5, 0.5, "right", style=Style(stroke="#ff0000", fill="#ffffff"))
        doc = Document().add(t)
        self.assertEqual(Document.from_json(doc.to_json()).shapes, doc.shapes)
        data = json.loads(doc.to_json())
        for key, value in (("content", None), ("content", 3), ("align", "top"), ("height", True), ("at", 1)):
            broken = json.loads(json.dumps(data))
            broken["shapes"][0][key] = value
            with self.subTest(key), self.assertRaises(DocumentError):
                Document.from_json(json.dumps(broken))


class SymbolShapeTest(unittest.TestCase):
    def test_definitions(self):
        for name, s in SYMBOLS.items():
            with self.subTest(name):
                shape = symbol(name, 0, 0)
                self.assertTrue(shape.ports)
                for port, (p, u) in zip(shape.ports, s.terminals):
                    self.assertEqual((port.point, port.ahead), (p, u))
                    self.assertTrue(p[0] % 5 == p[1] % 5 == 0)
                    # 端子には記号の線が届いていて、線の出る向きには何もない
                    self.assertLess(min(c.distance(p) for c in shape.curves), 1e-9)
                    q = p[0] + u[0], p[1] + u[1]
                    self.assertGreaterEqual(min(c.distance(q) for c in shape.curves), 1 - 1e-9)

    def test_groups_have_every_symbol(self):
        keys = [key for _, group in SYMBOL_GROUPS for key in group]
        self.assertEqual(sorted(keys), sorted(SYMBOLS))
        for item in (i for g in symbol_catalog() for i in g["items"]):
            self.assertTrue(item["label"] and item["lines"])

    def test_labels_of_three_terminals(self):
        """左右と、上か下に端子がある記号は、空いている側に名前と値を並べる。"""
        for name, side in (("potentiometer", -1), ("regulator", 1), ("thyristor", 1)):
            for angle, way in ((0, side), (2, -side)):
                s = symbol(name, 0, 0, angle * QUARTER, label="U1", value="5 V")
                texts = [t for t in s.marks.texts if t.content in ("U1", "5 V")]
                self.assertEqual([t.at[0] for t in texts], [0, 0])
                self.assertTrue(all(t.at[1] * way > 0 for t in texts))
                self.assertGreater(texts[0].at[1], texts[1].at[1] + texts[0].height)
        # 初めからある記号の文字は動かさない
        (t,) = symbol("npn", 0, 0, QUARTER, label="Q1").marks.texts
        self.assertEqual(t.align, "left")

    def test_gates(self):
        for name in ("and", "or", "xor", "nand", "nor", "xnor"):
            s = symbol(f"{name}_gate", 0, 0)
            self.assertEqual([p.point for p in s.ports], [(-10, 5), (-10, -5), (10, 0)])
            for chain in s.chains:  # 輪郭も、入力の線も、途中で切れていない
                pairs = zip(chain.curves, chain.curves[1:] + chain.curves[:1] * chain.closed)
                self.assertTrue(all(dist(a.p1, b.p0) < 1e-9 for a, b in pairs))
            for y in (5, -5):
                lead = next(c for c in s.chains if c.p0 == (-10, y))
                others = [c for chain in s.chains if chain is not lead for c in chain.curves]
                self.assertLess(min(c.distance(lead.p1) for c in others), 1e-9)

    def test_pin_names(self):
        """端子の名前は、回しても反転しても起きたまま、自分の端子の内側にあり、線と重ならない。"""
        for name, count in (("d", 4), ("jk", 5), ("t", 4), ("rs", 4)):
            for turn in range(4):
                for flip in (False, True):
                    s = symbol(f"{name}_flip_flop", 0, 0, turn * QUARTER, flip=flip)
                    self.check_pins(s, count)
                    (bar,) = s.bars
                    q = s.marks.texts[1]
                    self.assertAlmostEqual(bar.p0[1], bar.p1[1])
                    self.assertGreater(bar.p0[1], q.at[1] + q.height)
                    self.assertAlmostEqual((bar.p0[0] + bar.p1[0]) / 2, q.at[0])
                    for p in (bar.p0, bar.p1):
                        self.assertGreater(min(c.distance(p) for c in s.curves), 0.8)
        for count in (2, 3, 4, 6, 8):
            for turn in range(4):
                s = symbol(f"connector{count}", 0, 0, turn * QUARTER)
                self.assertEqual([t.content for t in s.marks.texts], [str(i + 1) for i in range(count)])
                self.check_pins(s, count)
                self.assertEqual(s.bars, ())

    def check_pins(self, s, count):
        texts = s.marks.texts
        self.assertEqual((len(texts), len(s.ports)), (count, count))
        middles = [(t.at[0], t.at[1] + t.height / 2) for t in texts]
        for port in s.ports:  # 端子から内側へまっすぐ進んだ先に、名前が1つだけある
            (x, y), (ux, uy) = port.point, port.ahead
            inside = [(q[0] * ux + q[1] * uy, abs((q[0] - x) * uy - (q[1] - y) * ux)) for q in middles]
            self.assertEqual(sum(depth > -1e-9 and off < 1e-9 for depth, off in inside), 1)
        for i, t in enumerate(texts):
            self.assertEqual(t.angle, 0)
            for p in (*t.corners, middles[i]):
                self.assertGreater(min(c.distance(p) for c in s.curves), 0.4)
            self.assertTrue(all(u.distance(p) > 0.2 for u in texts if u is not t for p in t.corners))

    def test_pin_names_scale_and_explode(self):
        small = symbol("d_flip_flop", 3, 4, 1.0)
        big = replace(small, scale=2)
        for a, b in zip((*small.marks.texts,), big.marks.texts):
            self.assertEqual(b.height, 2 * a.height)
            self.assertLess(dist(b.at, (2 * a.at[0] - 3, 2 * a.at[1] - 4)), 1e-9)
        pieces = small.pieces(1)
        self.assertEqual([p.content for p in pieces if isinstance(p, TextShape)], ["Q", "Q", "D", "CK"])
        self.assertEqual(len(pieces), len(small.chains) + 1 + 4)

    def test_turning(self):
        s = symbol("npn", 50, 50)
        turned = s.transformed(Motion.about((50, 50), QUARTER))
        self.assertEqual([p.point for p in turned.ports], [(50, 40), (40, 55), (60, 55)])
        self.assertEqual([p.ahead for p in turned.ports], [DOWN, LEFT, RIGHT])
        mirrored = s.transformed(Motion.about((50, 50), 0, True))
        self.assertEqual([p.point for p in mirrored.ports], [(60, 50), (45, 60), (45, 40)])
        self.assertEqual([p.ahead for p in mirrored.ports], [RIGHT, UP, DOWN])
        four = s
        for _ in range(4):
            four = four.transformed(Motion.about((0, 0), QUARTER))
        self.assertEqual((four.center, round(math.remainder(four.angle, math.tau), 9)), ((50, 50), 0))

    def test_any_turn_matches_the_moved_lines(self):
        rng = random.Random(5)
        for _ in range(60):
            s = symbol(rng.choice(sorted(SYMBOLS)), 3, 4, rng.uniform(-9, 9), flip=rng.random() < 0.5)
            m = Motion.about((rng.uniform(-9, 9), 1), rng.uniform(-9, 9), rng.random() < 0.5)
            new = s.transformed(m)
            for a, b in zip(s.curves, new.curves):
                for t in (0, 0.3, 1):
                    self.assertLess(dist(m(a.point(t)), b.point(t)), 1e-9)

    def test_scale(self):
        s = replace(symbol("resistor", 0, 0, label="R1"), scale=2)
        self.assertEqual([p.point for p in s.ports], [(-20, 0), (20, 0)])
        self.assertEqual(s.marks.texts[0].height, 7)
        for scale in (0, -1, 1e4, math.nan):
            with self.assertRaises(ShapeError):
                replace(s, scale=scale)

    def test_labels_avoid_terminals(self):
        """名前と値は、記号の線にも、端子から出る配線にも重ならない。"""
        for name in SYMBOLS:
            for angle in (0, 1, 2, 3):
                for flip, value in ((False, "100k"), (True, "100k"), (False, ""), (True, "")):
                    s = symbol(name, 0, 0, angle * QUARTER, flip=flip, label="R12", value=value)
                    texts = [t for t in s.marks.texts if t.content in ("R12", "100k")]
                    self.assertEqual(len(texts), 2 if value else 1)
                    outs = [
                        LineShape(p.point, (p.point[0] + 30 * p.ahead[0], p.point[1] + 30 * p.ahead[1]))
                        for p in s.ports
                    ]
                    for t in texts:
                        self.assertEqual(t.angle, 0)
                        points = [
                            (t.corners[0][0] + (t.corners[2][0] - t.corners[0][0]) * i / 8, y)
                            for i in range(9)
                            for y in (t.corners[0][1], t.at[1] + t.height / 2, t.corners[1][1])
                        ]
                        for c in (*s.curves, *(x.curves[0] for x in outs)):
                            for p in points:
                                self.assertGreater(c.distance(p), 0.5, (name, angle, flip, t.content))

    def test_fields(self):
        s = symbol("resistor", 0, 0).with_measure(0, " R1 ").with_measure(1, "10 kΩ")
        self.assertEqual((s.label, s.value), ("R1", "10 kΩ"))
        self.assertEqual(s.describe(), "抵抗  R1  10 kΩ")
        self.assertAlmostEqual(s.with_measure(2, 90).angle, QUARTER)
        self.assertEqual(s.with_measure(3, 0.5).scale, 0.5)
        for text in ("a\nb", "あ" * 101):
            with self.assertRaises(ShapeError):
                s.with_measure(0, text)

    def test_saved(self):
        s = symbol("led", 5, 5, QUARTER, flip=True, label="D1", value="赤", style=Style(stroke="#ff0000"))
        doc = Document().add(s)
        self.assertEqual(Document.from_json(doc.to_json()).shapes, doc.shapes)
        data = json.loads(doc.to_json())
        for key, value in (("name", "x"), ("name", []), ("flip", 1), ("label", None), ("scale", "1")):
            broken = json.loads(json.dumps(data))
            broken["shapes"][0][key] = value
            with self.subTest(key), self.assertRaises(DocumentError):
                Document.from_json(json.dumps(broken))


class CircuitCase(EditorCase):
    def wires(self):
        return [s.points for s in self.shapes if isinstance(s, WireShape)]

    def select(self, *ids):
        self.tool("select")
        self.ed.selection = frozenset(ids)

    @property
    def dots(self):
        return [(x, y) for x, y, *_ in self.ed.state()["scene"]["dots"]]


class WireToolTest(CircuitCase):
    def test_terminal_to_terminal(self):
        self.load(symbol("resistor", 0, 0), symbol("resistor", 60, 20))
        self.tool("wire")
        self.click(10.5, 0.5)
        self.at("move", 49.5, 20.5)
        self.assertEqual(self.ed.state()["overlay"]["snap"], [50, 20, "port"])
        self.assertTrue(self.ed.state()["overlay"]["preview"])
        self.at("down", 49.5, 20.5)
        self.at("up", 49.5, 20.5)
        self.assertEqual(self.wires(), [((10, 0), (50, 0), (50, 20))])
        self.at("move", 49.5, 20.5)
        self.assertEqual(self.ed.state()["overlay"]["snap"][2], "port")  # 配線の端より端子を優先する
        self.assertEqual(self.ed.state()["overlay"]["preview"], [])  # 次の配線を始められる

    def test_drag(self):
        self.load(symbol("resistor", 0, 0), symbol("resistor", 60, 0))
        self.tool("wire")
        self.drag((10, 0), (30, 3), (50, 0))
        self.assertEqual(self.wires(), [((10, 0), (50, 0))])
        self.drag((0, 40), (22, 51))  # 空いた所でも、離したところで終わる
        self.assertEqual(self.wires()[1:], [((0, 40), (20, 40), (20, 50))])

    def test_corners(self):
        self.tool("wire")
        for p in ((0, 0), (20, 0), (20, 30), (50, 40)):
            self.click(*p)
        self.assertEqual(self.wires(), [])
        self.send("enter")
        self.assertEqual(self.wires(), [((0, 0), (20, 0), (20, 40), (50, 40))])

    def test_double_click_ends(self):
        self.tool("wire")
        for p in ((0, 0), (20, 0), (20, 0)):
            self.click(*p)
        self.assertEqual(self.wires(), [((0, 0), (20, 0))])
        self.click(0, 10)
        self.click(0, 10)  # 同じ位置だけなら、何も描かない
        self.assertEqual(len(self.shapes), 1)

    def test_undo_and_escape(self):
        self.tool("wire")
        for p in ((0, 0), (20, 0), (20, 30)):
            self.click(*p)
        self.send("undo")
        self.click(40, 0)
        self.send("escape")  # 決めた分は残る
        self.assertEqual(self.wires(), [((0, 0), (40, 0))])
        self.click(0, 50)
        self.assertTrue(self.ed.state()["canUndo"])
        self.send("undo")
        self.assertEqual(len(self.shapes), 1)
        self.send("escape")
        self.assertEqual(self.ed.tool.name, "select")

    def test_shift_swaps_the_corner(self):
        self.tool("wire")
        self.click(0, 0)
        self.click(20, 10, shift=True)
        self.send("enter")
        self.assertEqual(self.wires(), [((0, 0), (0, 10), (20, 10))])

    def test_joins_a_wire(self):
        """配線の途中へは、格子にそろえて垂直につなぐ。"""
        self.load(WireShape(((0, 0), (60, 0))))
        self.tool("wire")
        self.click(20, 30)
        self.click(21, 1)
        self.assertEqual(self.wires()[1], ((20, 30), (20, 0)))
        self.assertEqual(self.dots, [(20, 0)])

    def test_joins_a_box(self):
        self.load(RectShape((0, 0), 40, 20), RectShape((80, 0), 40, 23))
        self.tool("wire")
        self.click(40.4, 9.5)
        self.assertEqual(self.ed.tool.points, [(40, 10)])
        self.click(79.8, 11.7)
        self.assertEqual(self.wires(), [((40, 10), (60, 10), (60, 11.5), (80, 11.5))])

    def test_does_not_join_the_body_of_a_symbol(self):
        self.load(symbol("resistor", 0, 0))
        self.tool("wire")
        self.click(0, 2)
        self.assertEqual(self.ed.state()["overlay"]["snap"], [0, 0, "grid"])

    def test_joint_stays_on_the_line(self):
        self.load(WireShape(((1, 0), (40, 0))))
        self.send("settings", gridSize=10)
        self.tool("wire")
        self.at("move", 4, 0.5)
        self.assertEqual(self.ed.state()["overlay"]["snap"], [1, 0, "on"])

    def test_other_tools_snap_to_terminals(self):
        self.load(symbol("resistor", 1.3, 0.7))
        self.tool("line")
        self.drag((11, 1), (30, 30))
        self.assertEqual(self.shapes[1].p0, (11.3, 0.7))

    def test_keeps_style(self):
        self.send("style", end="arrow", stroke="#ff0000", fill="#ffff00")
        self.tool("wire")
        self.drag((0, 0), (20, 0))
        self.assertEqual(self.shapes[0].style, Style(stroke="#ff0000", end="arrow"))

    def test_without_snapping(self):
        self.send("settings", gridSnap=False, objectSnap=False)
        self.tool("wire")
        self.drag((0.3, 0.4), (20.1, 9.7))
        self.assertEqual(self.wires(), [((0.3, 0.4), (20.1, 0.4), (20.1, 9.7))])


class SymbolToolTest(CircuitCase):
    def names(self):
        return [s.label for s in self.shapes if isinstance(s, SymbolShape)]

    def test_places_with_numbers(self):
        self.tool("symbol", "resistor")
        self.click(1, 1)
        self.click(41, 1)
        self.tool("symbol", "capacitor")
        self.click(0, 40)
        self.tool("symbol", "resistor")
        self.click(40, 40)
        self.tool("symbol", "ground")
        self.click(80, 40)
        self.assertEqual(self.names(), ["R1", "R2", "C1", "R3", ""])
        self.assertEqual([s.center for s in self.shapes[:2]], [(0, 0), (40, 0)])

    def test_name_and_value(self):
        self.tool("symbol", "resistor")
        self.send("field", index=0, value="Rin1")
        self.send("field", index=1, value="1k")
        self.click(0, 0)
        self.click(40, 0)
        self.assertEqual([(s.label, s.value) for s in self.shapes], [("Rin1", "1k"), ("Rin2", "1k")])
        self.send("field", index=0, value="負荷")
        self.click(80, 0)
        self.click(80, 40)
        self.assertEqual(self.names()[2:], ["負荷", "負荷"])
        self.assertEqual(self.ed.state()["item"], "resistor")

    def test_turning_before_placing(self):
        self.tool("symbol", "diode")
        self.assertTrue(self.ed.state()["canTurn"])
        self.at("move", 20, 20)
        self.send("transform", turn="right")
        self.click(20, 20)
        self.assertEqual([p.point for p in self.shapes[0].ports], [(20, 30), (20, 10)])

    def test_terminal_snaps_to_terminal(self):
        self.load(symbol("resistor", 0, 0))
        self.tool("symbol", "resistor")
        self.click(21, 1.5)
        self.assertEqual(self.shapes[1].center, (20, 0))
        self.load(symbol("resistor", 1.3, 0.7))
        self.tool("symbol", "resistor")
        self.click(21, 1.5)
        self.assertEqual(self.shapes[1].center, (21.3, 0.7))

    def test_opens_the_wire(self):
        self.load(WireShape(((0, 0), (60, 0), (60, 50)), style=Style(stroke="#ff0000", end="arrow")))
        self.tool("symbol", "resistor")
        self.click(30, 1)
        self.assertEqual(self.wires(), [((0, 0), (20, 0)), ((40, 0), (60, 0), (60, 50))])
        first, second = (s.style for s in self.shapes[:2])
        self.assertEqual((first.end, second.end, second.stroke), ("none", "arrow", "#ff0000"))
        self.send("undo")  # 1回で元に戻る
        self.assertEqual(len(self.shapes), 1)

    def test_opens_only_a_straight_part(self):
        self.load(WireShape(((0, 0), (20, 0), (20, 10), (40, 10), (40, 0), (60, 0))))
        self.tool("symbol", "resistor")
        self.click(30, 0)  # 両端は配線に載るが、間の配線は遠回りしている
        self.assertEqual(len(self.wires()), 1)

    def test_at_the_end_of_a_wire(self):
        self.load(WireShape(((0, 0), (20, 0))))
        self.tool("symbol", "resistor")
        self.click(10, 0)
        self.assertEqual(self.wires(), [])
        self.load(WireShape(((0, 0), (30, 0))))
        self.tool("symbol", "resistor")
        self.click(10, 0)
        self.assertEqual(self.wires(), [((20, 0), (30, 0))])

    def test_unknown(self):
        for item in (None, "x", ["resistor"]):
            with self.assertRaises(EventError):
                self.tool("symbol", item)


class CircuitEditTest(CircuitCase):
    def circuit(self):
        self.load(
            symbol("resistor", 0, 0, label="R1"),
            symbol("resistor", 60, 0, label="R2"),
            WireShape(((10, 0), (50, 0))),
        )

    def test_drag_part(self):
        self.circuit()
        self.tool("select")
        self.at("move", 60, 0)
        self.at("down", 60, 0)
        self.at("move", 60, 10)
        self.at("move", 60, 20)
        state = self.ed.state()
        self.assertEqual(state["overlay"]["dimmed"], [2, 3])
        self.assertEqual(state["overlay"]["dots"], [])
        self.at("up", 60, 20)
        self.assertEqual(self.wires(), [((10, 0), (30, 0), (30, 20), (50, 20))])
        self.send("undo")
        self.assertEqual(self.wires(), [((10, 0), (50, 0))])

    def test_drag_by_its_terminal(self):
        """端子をつかんで動かすとき、付いて動く配線の元の端には吸着しない。"""
        self.circuit()
        self.tool("select")
        self.send("settings", gridSnap=False)
        self.drag((51, 0), (51.5, 1))
        self.assertEqual(self.ed.doc.get(2).center, (61.5, 1))
        self.assertEqual(self.wires()[0][-1], (51.5, 1))

    def test_drag_the_end_of_a_wire(self):
        self.circuit()
        self.select(3)
        self.assertEqual([k for *_, k in self.ed.state()["overlay"]["grips"]], ["size", "size"])
        self.drag((50, 0), (70.4, 0.3))
        path = self.wires()[0]
        self.assertEqual((path[0], path[-1]), ((10, 0), (70, 0)))
        self.assertEqual((path[-2][0], abs(path[-2][1])), (70, 5))  # R2を通り抜けずに回り込む

    def test_drag_the_end_to_other_places(self):
        self.load(WireShape(((0, 0), (20, 0), (20, 20))), RectShape((43, 0), 40, 50))
        self.select(1)
        self.drag((20, 20), (20, 10))  # 縮めても、折れ方は変わらない
        self.assertEqual(self.wires(), [((0, 0), (20, 0), (20, 10))])
        self.drag((20, 10), (10, 10), (0, 0))  # 長さが0になる位置では、直前の形を保つ
        self.assertEqual(self.wires(), [((0, 0), (10, 0), (10, 10))])
        self.drag((10, 10), (42, 31))  # 格子に載っていない辺にも付く
        self.assertEqual(self.wires()[0][-1], (43, 30))

    def test_drag_the_middle_of_a_wire(self):
        self.load(WireShape(((0, 0), (20, 0), (20, 20), (50, 20))))
        self.select(1)
        self.drag((20, 10), (31, 17))
        self.assertEqual(self.wires(), [((0, 0), (30, 0), (30, 20), (50, 20))])

    def test_turn_keeps_the_grid(self):
        self.load(
            symbol("resistor", 0, 0),
            symbol("capacitor", 45, 20),
            WireShape(((10, 0), (20, 0), (20, 20), (35, 20))),
        )
        self.send("select_all")
        for turn in ("left", "flip_x", "right", "flip_y"):
            self.send("transform", turn=turn)
            for s in self.shapes:
                points = s.points if isinstance(s, WireShape) else [p.point for p in s.ports]
                self.assertTrue(all(round(v, 9) % 5 == 0 for p in points for v in p), (turn, points))
            self.assertEqual(self.ed.doc.wire_contacts, {3: ([1], [2])})
        self.assertEqual(len(self.shapes[2].points), 4)

    def test_pivot_ignores_labels(self):
        shapes = [symbol("resistor", 0, 0, label="R1"), symbol("resistor", 0, 40, label="R2")]
        self.assertEqual(pivot_of(shapes, None), (0, 20))

    def test_turn_by_dragging(self):
        """記号と配線は90°刻みで、Shiftを押すと15°刻みで回る。"""
        self.load(symbol("resistor", 0, 0))
        self.select(1)
        (x, y, kind), = self.ed.state()["overlay"]["grips"]
        self.assertEqual(kind, "rotate")
        self.drag((x, y), (-20, 9))
        self.assertAlmostEqual(self.shapes[0].angle, QUARTER)
        self.load(symbol("resistor", 0, 0))
        self.select(1)
        self.drag((x, y), (-20, 21), shift=True)
        self.assertAlmostEqual(math.degrees(self.shapes[0].angle), 45)

    def test_fields(self):
        self.circuit()
        self.select(2)
        self.assertEqual([f["label"] for f in self.ed.state()["fields"]], ["名前", "値", "角度", "倍率"])
        self.send("field", index=0, value="Rx")
        self.send("field", index=2, value=90)
        self.assertEqual(self.ed.doc.get(2).label, "Rx")
        self.assertEqual(self.wires()[0][-1], (60, -10))

    def test_explode(self):
        self.load(symbol("diode", 0, 0, label="D1"), RectShape((50, 0), 10, 10), symbol("npn", 0, 50))
        self.select(1)
        self.send("explode")
        self.assertEqual(self.ed.message, "1個の図形を4個に分解しました")
        self.assertEqual({s.kind for s in self.shapes[:4]}, {"line", "path", "text"})
        self.assertEqual([s.kind for s in self.shapes[4:]], ["rect", "symbol"])
        self.assertEqual(len(self.ed.selection), 4)
        text = next(s for s in self.shapes if isinstance(s, TextShape))
        label = symbol("diode", 0, 0, label="D1").marks.texts[0]
        self.assertAlmostEqual(text.marks.texts[0].at[1], label.at[1])
        self.send("undo")
        self.select(2, 3)
        self.send("explode")
        self.assertEqual(self.ed.message, "2個の図形を10個に分解しました")
        red = Style(stroke="#ff0000")
        self.load(symbol("coil", 0, 0), symbol("led", 50, 0, style=red))
        self.send("select_all")
        self.send("explode")
        self.assertEqual(len(self.shapes), 8)
        filled = [s.style for s in self.shapes if s.closed and s.style.fill]
        self.assertEqual(filled, [Style(stroke=None, fill="#ff0000")] * 2)
        self.assertEqual({s.style for s in self.shapes if not s.closed}, {Style(), red})

    def test_symbols_are_not_outlines(self):
        self.load(symbol("resistor", 0, 0), symbol("resistor", 10, 0))
        self.send("select_all")
        for event in ("split", "join", "combine"):
            self.send(event, operation="union")
            self.assertIn("分解", self.ed.message)
        self.tool("trim")
        self.click(-4, 1.8)
        self.assertEqual(len(self.shapes), 2)

    def test_trimmed_wire_is_still_a_wire(self):
        self.load(WireShape(((0, 0), (40, 0), (40, 40))), LineShape((20, -10), (20, 10)))
        self.tool("trim")
        self.click(10, 0)
        self.assertEqual(self.wires(), [((20, 0), (40, 0), (40, 40))])
        self.load(WireShape(((0, 0), (10, 0))), LineShape((20, -10), (20, 10)))
        self.tool("extend")
        self.click(9, 0)
        self.assertEqual(self.wires(), [((0, 0), (20, 0))])
        self.assertEqual(self.shapes[0].id, 1)

    def test_exploded_wire(self):
        self.load(WireShape(((0, 0), (40, 0), (40, 40))))
        self.select(1)
        self.send("explode")
        self.assertEqual(self.wires(), [((0, 0), (40, 0)), ((40, 0), (40, 40))])

    def test_fillet_makes_a_path(self):
        self.load(WireShape(((0, 0), (40, 0), (40, 40))))
        self.tool("fillet")
        self.click(40, 0)
        self.assertIsInstance(self.shapes[0], PathShape)

    def test_pick_inside_a_symbol(self):
        self.load(symbol("npn", 0, 0))
        self.tool("select")
        self.click(3.2, 0)  # 線のない場所でも選べる
        self.assertEqual(self.ed.selection, {1})

    def test_style_state(self):
        self.load(symbol("npn", 0, 0), WireShape(((0, 20), (20, 20))), TextShape((0, 50), "a"))
        for id, *expected in ((1, False, False, False), (2, True, False, False), (3, False, True, False)):
            self.select(id)
            state = self.ed.state()
            self.assertEqual([state["canArrow"], state["canFill"], state["canHatch"]], expected)
        self.send("style", fill="#ffff00")
        self.assertEqual(self.ed.state()["scene"]["shapes"][2]["fill"], "#ffff00")
        self.select(1)
        self.send("style", stroke="#ff0000", width=0.7)
        self.assertEqual(self.shapes[0].style, Style(stroke="#ff0000", width=0.7))


class TextToolTest(CircuitCase):
    @property
    def editing(self):
        return self.ed.state()["editing"]

    def test_write(self):
        self.tool("text")
        self.send("field", index=0, value=5)
        self.click(21, 19)
        state = self.editing
        self.assertEqual((state["id"], state["at"], state["content"], state["height"]), (0, (20, 20), "", 5))
        self.send("text", content="こんにちは\n世界 ")
        (s,) = self.shapes
        self.assertEqual((s.content, s.at, s.height, s.align), ("こんにちは\n世界", (20, 20), 5, "left"))
        self.assertEqual((self.ed.tool.name, self.ed.selection), ("select", {1}))
        self.assertIsNone(self.editing)

    def test_empty_text(self):
        self.tool("text")
        self.click(20, 20)
        self.send("text", content=" \n")
        self.assertEqual((self.shapes, self.ed.tool.name), ((), "select"))
        self.assertFalse(self.ed.state()["canUndo"])

    def test_escape_discards(self):
        self.tool("text")
        self.click(20, 20)
        self.send("escape")
        self.assertIsNone(self.editing)
        self.send("text", content="遅れて届いた文字")
        self.assertEqual(self.shapes, ())

    def test_edit(self):
        self.load(TextShape((0, 0), "前", 3.5))
        self.tool("text")
        self.click(1, 0)
        self.assertEqual(self.editing["content"], "前")
        self.send("text", content="後")
        self.assertEqual([(s.id, s.content) for s in self.shapes], [(1, "後")])
        self.at("double", 1, 0)
        self.send("text", content="後")  # 変わらなければ、履歴に残さない
        self.assertEqual(len(self.ed._undo), 1)
        self.at("double", 1, 0)
        self.send("text", content="")
        self.assertEqual(self.shapes, ())

    def test_bad_text_can_be_corrected(self):
        self.tool("text")
        self.click(0, 0)
        self.send("text", content="a\x07")
        self.assertIn("表示できない", self.ed.message)
        self.assertIsNotNone(self.editing)
        self.send("text", content="a")
        self.assertEqual(self.shapes[0].content, "a")
        with self.assertRaises(EventError):
            self.send("text", content=None)

    def test_double_click_in_a_box(self):
        self.load(RectShape((0, 0), 100, 80), RectShape((10, 10), 40, 20))
        self.at("double", 20, 15)  # 塗りがなくても、囲んでいる最も小さい図形に書く
        self.assertEqual((self.editing["at"], self.editing["align"]), ((30, 20), "center"))
        self.send("text", content="処理")
        self.at("double", 12, 12)
        self.assertEqual(self.editing["id"], 3)
        self.send("escape")
        self.at("double", 200, 200)
        self.assertIsNone(self.editing)

    def test_double_click_on_a_smooth_curve(self):
        """辺の中点がない線では、全体の長さの真ん中に書く。"""
        curve = CurveShape(((0, 0), (10, 10), (30, 10), (40, 0)))
        self.load(curve)
        self.at("double", *curve.curves[0].point(0.5))
        self.assertAlmostEqual(self.editing["at"][0], 20)
        self.assertGreater(self.editing["at"][1], 10)

    def test_any_closed_shape_can_hold_text(self):
        """角を丸めた矩形のように、中心が吸着する点でない図形でも、文字は真ん中に付いて動く。"""
        self.load(RectShape((0, 0), 40, 20))
        self.tool("fillet")
        self.click(0, 0)
        self.tool("select")
        self.at("double", 20, 5)
        self.assertEqual(self.editing["at"], (20, 10))
        self.send("text", content="処理")
        self.drag((40, 5), (50, 5))
        self.assertEqual(self.shapes[1].at, (30, 10))
        self.tool("shape", "terminator")
        self.drag((0, 50), (60, 70))
        self.tool("select")
        self.at("double", 5, 60)
        self.assertEqual(self.editing["at"], (30, 60))

    def test_label_on_a_wire(self):
        self.load(WireShape(((0, 0), (40, 0), (40, 40))), symbol("resistor", 90, 90))
        self.at("double", 40, 30)
        self.assertEqual(self.editing["at"], (40, 20))
        self.send("text", content="はい")
        self.assertEqual(self.shapes[-1].style.fill, "#ffffff")
        self.at("double", 90, 91)
        self.assertIsNone(self.editing)

    def test_label_follows_the_wire(self):
        self.load(
            RectShape((0, 0), 40, 20),
            RectShape((100, 0), 40, 20),
            WireShape(((40, 10), (100, 10))),
            TextShape((70, 10), "はい", align="center"),
        )
        self.select(2)
        self.drag((100, 5), (100, 45))
        self.assertEqual(self.wires(), [((40, 10), (70, 10), (70, 50), (100, 50))])
        self.assertEqual(self.ed.doc.get(4).at, (70, 30))
        self.drag((100, 45), (120, 65))
        self.assertEqual(self.ed.doc.get(4).at, (70, 40))
        self.drag((120, 65), (120, 5))
        self.assertEqual(self.wires(), [((40, 10), (120, 10))])
        self.assertEqual(self.ed.doc.get(4).at, (80, 10))

    def test_text_is_a_part_of_the_box(self):
        self.load(RectShape((0, 0), 40, 20), TextShape((20, 10), "処理", align="center"))
        self.tool("select")
        self.click(20, 10)
        self.assertEqual(self.ed.selection, {1})
        self.drag((20, 10), (40, 10))
        self.assertEqual((self.shapes[0].corner, self.shapes[1].at), ((20, 0), (40, 10)))
        self.click(40, 10)  # 選ばれている図形の文字をもう一度クリックすると、文字を選ぶ
        self.assertEqual(self.ed.selection, {2})
        self.drag((41, 10), (41, 30))
        self.assertEqual((self.shapes[0].corner, self.shapes[1].at), ((20, 0), (40, 30)))

    def test_text_at_a_corner_is_separate(self):
        self.load(RectShape((0, 0), 40, 20), TextShape((40, 20), "注意"))
        self.tool("select")
        self.click(41, 20)
        self.assertEqual(self.ed.selection, {2})

    def test_turn_only_a_text(self):
        self.load(TextShape((0, 0), "a", align="center"))
        self.select(1)
        self.send("transform", turn="left")
        self.assertAlmostEqual(self.shapes[0].angle, QUARTER)
        self.assertTrue(self.ed.state()["canTurn"])

    def test_text_snaps_to_the_center(self):
        self.load(RectShape((0, 0), 43, 21), TextShape((80, 10), "処理", align="center"))
        self.select(2)
        self.drag((82, 11), (23, 12))
        self.assertEqual(self.shapes[1].at, (21.5, 10.5))

    def test_deleted_with_the_box(self):
        self.load(
            RectShape((0, 0), 40, 20), TextShape((20, 10), "a"), TextShape((40, 0), "b"),
            RectShape((40, 0), 40, 20), TextShape((25, 5), "c"),
        )  # fmt: skip
        self.select(1)
        self.send("delete")
        self.assertEqual([s.id for s in self.shapes], [3, 4, 5])  # 別の図形にも付いた文字は残る

    def test_height_is_remembered(self):
        self.load(TextShape((0, 0), "a"))
        self.select(1)
        self.send("field", index=0, value=7)
        self.assertEqual(self.shapes[0].height, 7)
        self.tool("text")
        self.assertEqual(self.ed.state()["fields"][0]["value"], 7)
        self.send("field", index=0, value=-3)
        self.assertIn("高さ", self.ed.message)
        self.assertEqual(self.ed.text_height, 7)

    def test_marquee(self):
        self.load(TextShape((10, 10), "abcdefgh", 5, angle=QUARTER / 2))
        self.tool("select")
        x0, y0, x1, y1 = self.shapes[0].bbox
        self.drag((x0 - 1, y0 - 1), (x1 + 1, y1 + 1))
        self.assertEqual(self.ed.selection, {1})
        self.drag((x0 - 1, y1 + 1), (x0 + 4, y1 - 4))
        self.assertEqual(self.ed.selection, set())
        self.drag((x1 + 1, y0 + 8), (x0 + 5, y0 + 9))
        self.assertEqual(self.ed.selection, {1})


class ArrangeTest(CircuitCase):
    def boxes(self):
        self.load(
            RectShape((0, 0), 20, 10), RectShape((37, 23), 10, 20), CircleShape((100, 50), 10),
            TextShape((10, 5), "a", align="center"),
        )  # fmt: skip
        self.send("select_all")

    def test_align(self):
        for to, axis, side, expected in (
            ("left", 0, 0, 0), ("right", 0, 1, 110), ("bottom", 1, 0, 0), ("top", 1, 1, 60),
            ("center", 0, 0.5, 55), ("middle", 1, 0.5, 30),
        ):  # fmt: skip
            self.boxes()
            self.send("align", to=to)
            for s in self.shapes[:3]:
                a, b = s.bbox[axis], s.bbox[axis + 2]
                self.assertAlmostEqual(a + (b - a) * side, expected)
            self.assertEqual(self.shapes[3].at, self.shapes[0].pivot)  # 中の文字は付いて動く
            self.send("undo")
            self.assertEqual(self.shapes[1].corner, (37, 23))

    def test_distribute(self):
        self.boxes()
        self.send("distribute", axis="x")
        spans = [(s.bbox[0], s.bbox[2]) for s in self.shapes[:3]]
        self.assertAlmostEqual(spans[1][0] - spans[0][1], spans[2][0] - spans[1][1])
        self.assertEqual((spans[0][0], spans[2][1]), (0, 110))
        self.send("distribute", axis="y")
        spans = [(s.bbox[1], s.bbox[3]) for s in self.shapes[:3]]
        self.assertAlmostEqual(spans[1][0] - spans[0][1], spans[2][0] - spans[1][1])

    def test_symbols_stay_on_the_grid(self):
        self.load(symbol("resistor", 0, 0), symbol("npn", 45, 10), symbol("ground", 80, 15))
        self.send("select_all")
        self.send("align", to="middle")
        self.assertEqual({s.center[1] for s in self.shapes}, {10})
        self.send("distribute", axis="x")
        self.assertEqual([s.center[0] for s in self.shapes], [0, 40, 80])

    def test_wires_follow(self):
        self.load(symbol("resistor", 0, 0), symbol("resistor", 60, 20), WireShape(
            ((10, 0), (30, 0), (30, 20), (50, 20))
        ))  # fmt: skip
        self.send("select_all")
        self.send("align", to="top")
        self.assertEqual(self.wires(), [((10, 20), (50, 20))])

    def test_too_few(self):
        self.load(RectShape((0, 0), 20, 10), WireShape(((20, 5), (50, 5))), RectShape((0, 50), 9, 9))
        self.select(1, 2)
        self.send("align", to="left")
        self.assertIn("2つ以上", self.ed.message)
        self.select(1, 2, 3)
        self.send("distribute", axis="y")
        self.assertIn("3つ以上", self.ed.message)
        self.select()
        self.send("align", to="left")
        self.assertIn("先に", self.ed.message)
        self.assertEqual(self.ed._undo, [])
        for event in ({"type": "align", "to": "x"}, {"type": "align"}, {"type": "distribute", "axis": 1}):
            with self.assertRaises(EventError):
                self.ed.handle(event)


class CopyTest(CircuitCase):
    def test_duplicate(self):
        self.load(RectShape((0, 0), 20, 10), TextShape((10, 5), "a", align="center"))
        self.select(1)
        self.send("duplicate")
        self.assertEqual((self.shapes[2].corner, self.shapes[3].at), ((5, -5), (15, 0)))
        self.assertEqual(self.ed.selection, {3, 4})
        self.send("duplicate")
        self.assertEqual(self.shapes[4].corner, (10, -10))

    def test_new_numbers(self):
        self.load(symbol("resistor", 0, 0, label="R1"), symbol("resistor", 40, 0, label="R7"),
                  WireShape(((10, 0), (30, 0))), symbol("lamp", 0, 40, label="警報"))  # fmt: skip
        self.send("select_all")
        self.send("duplicate")
        self.assertEqual([s.label for s in self.shapes if s.kind == "symbol"][3:], ["R8", "R9", "警報"])
        self.assertEqual(self.wires()[1], ((15, -5), (35, -5)))

    def test_paste(self):
        self.send("paste")
        self.assertIn("コピー", self.ed.message)
        self.send("copy")
        self.assertIn("選んで", self.ed.message)
        self.load(CircleShape((0, 0), 5))
        self.select(1)
        self.send("copy")
        self.send("paste")
        self.send("paste")
        self.assertEqual([s.center for s in self.shapes], [(0, 0), (5, -5), (10, -10)])
        self.send("new")  # 別の図面にも貼り付けられる
        self.send("paste")
        self.assertEqual(len(self.shapes), 1)

    def test_picture_for_other_software(self):
        """コピーした図形だけの図を渡す。図枠は含めないが、尺度は同じにする。"""
        self.load(CircleShape((0, 0), 5), RectShape((20, 0), 20, 10), TextShape((30, 5), "a"))
        self.send("sheet", size="A4", scale="1:2")
        self.assertIsNone(self.ed.handed)
        self.select(2)
        self.send("copy")
        handed = self.ed.handed
        self.assertEqual([s.kind for s in handed.shapes], ["rect", "text"])
        self.assertEqual((handed.sheet.bounds, handed.sheet.scale, handed.shapes[1].unit), (None, "1:2", 2))
        self.send("select_all")
        self.assertIsNone(self.ed.handed)

    def test_cut(self):
        self.load(RectShape((0, 0), 20, 10), TextShape((10, 5), "a"), CircleShape((0, 0), 5))
        self.select(1)
        self.send("cut")
        self.assertEqual([s.id for s in self.shapes], [3])
        self.send("paste")
        self.assertEqual((self.shapes[1].corner, self.shapes[2].at), ((0, 0), (10, 5)))
        self.send("undo")
        self.send("undo")
        self.assertEqual(len(self.shapes), 3)

    def test_shift_is_visible(self):
        """グリッドが細かくても、用紙の上で5mm以上ずらす。"""
        self.load(CircleShape((0, 0), 5))
        self.send("settings", gridSize=2)
        self.select(1)
        self.send("duplicate")
        self.assertEqual(self.shapes[1].center, (6, -6))
        self.send("sheet", scale="1:2")
        self.select(1)
        self.send("duplicate")
        self.assertEqual(self.shapes[2].center, (10, -10))


if __name__ == "__main__":
    unittest.main()
