"""EPSの書き出しと、そのための文字の形の読み取り。"""

import math
import re
import unittest

from trimdraft.files import FileError, eps, to_eps
from trimdraft.files.fonts import WIDTHS, fonts, layout, split
from trimdraft.files.page import beziers, drawing_page
from trimdraft.geometry import Arc, Chain, Line
from trimdraft.model import (
    CircleShape,
    Document,
    LineShape,
    PathShape,
    RectShape,
    Sheet,
    Style,
    SymbolShape,
    Text,
    TextShape,
)


def document(*shapes, sheet=None):
    doc = Document()
    for s in shapes:
        doc = doc.add(s)
    return doc.with_sheet(sheet) if sheet else doc


class Eps:
    """このEPSで使う命令だけを読む、小さなPostScriptの処理系。座標はmmに直す。"""

    def __init__(self, data):
        self.lines = data.decode("ascii").splitlines()
        self.steps = []  # (命令, 線の並び, 色, 太さ, 端の形, 破線)
        self.stack, self.path, self.procedures, self.saved = [], [], {}, []
        self.state = {"at": (1, 0, 0, 1, 0, 0), "color": None, "width": None, "cap": None, "dash": None}
        text = "\n".join(line for line in self.lines if not line.startswith("%"))
        self._run(re.findall(r"[{}\[\]]|[^\s{}\[\]]+", text))
        assert not self.stack and not self.saved
        self.glyphs = [name for name in self.procedures if re.fullmatch(r"/g\d+", name)]

    def _run(self, tokens):
        i = 0
        while i < len(tokens):
            token = tokens[i]
            i += 1
            if token == "{":
                end = tokens.index("}", i)
                self.stack.append(tokens[i:end])
                i = end + 1
            elif token == "[":
                end = tokens.index("]", i)
                self.stack.append([float(v) for v in tokens[i:end]])
                i = end + 1
            elif "/" + token in self.procedures:
                self._run(self.procedures["/" + token])
            elif action := getattr(self, f"_{token}", None):
                action()
            else:
                self.stack.append(token if token[0] == "/" else float(token))

    def _pop(self, count=1):
        values = self.stack[-count:]
        assert len(values) == count
        del self.stack[-count:]
        return values

    def _def(self):
        name, value = self._pop(2)
        self.procedures[name] = value

    def _dict(self):
        self._pop()
        self.stack.append([])

    def _nothing(self):
        pass

    _bind = _begin = _end = _showpage = _nothing

    def _dup(self):
        self.stack.append(self.stack[-1])

    def _div(self):
        a, b = self._pop(2)
        self.stack.append(a / b)

    def _roll(self):
        count, by = map(int, self._pop(2))
        values = self._pop(count)
        self.stack += values[-by:] + values[:-by]

    def _place(self, x, y):
        a, b, c, d, e, f = self.state["at"]
        return a * x + c * y + e, b * x + d * y + f

    def _turn(self, a, b, c, d, e, f):
        """座標の変換を、いまの変換の内側に加える。"""
        x, y = self._place(e, f)
        p, q, r, s, _, _ = self.state["at"]
        self.state["at"] = p * a + r * b, q * a + s * b, p * c + r * d, q * c + s * d, x, y

    def _translate(self):
        self._turn(1, 0, 0, 1, *self._pop(2))

    def _rotate(self):
        angle = math.radians(*self._pop())
        self._turn(math.cos(angle), math.sin(angle), -math.sin(angle), math.cos(angle), 0, 0)

    def _scale(self):
        x, y = self._pop(2)
        self._turn(x, 0, 0, y, 0, 0)

    def _gsave(self):
        self.saved.append(dict(self.state))

    def _grestore(self):
        self.state = self.saved.pop()

    def _point(self, x, y):
        x, y = self._place(x, y)
        return x / 72 * 25.4, y / 72 * 25.4

    def _moveto(self):
        self.path.append([self._point(*self._pop(2))])

    def _lineto(self):
        self.path[-1].append(self._point(*self._pop(2)))

    def _curveto(self):
        v = self._pop(6)
        self.path[-1].append(tuple(self._point(*v[i : i + 2]) for i in (0, 2, 4)))

    def _closepath(self):
        self.path[-1].append("閉じる")

    def _paint(self, name):
        s = self.state
        self.steps.append((name, self.path, s["color"], s["width"], s["cap"], s["dash"]))
        self.path = []

    def _fill(self):
        self._paint("fill")

    def _eofill(self):
        self._paint("eofill")

    def _stroke(self):
        self._paint("stroke")

    def _setrgbcolor(self):
        self.state["color"] = tuple(self._pop(3))

    def _setgray(self):
        (self.state["color"],) = self._pop()

    def _setlinewidth(self):
        (self.state["width"],) = self._pop()

    def _setlinecap(self):
        (self.state["cap"],) = self._pop()

    def _setlinejoin(self):
        assert self._pop() == [0]

    def _setmiterlimit(self):
        assert self._pop() == [10]

    def _setdash(self):
        self.state["dash"], start = self._pop(2)
        assert start == 0


def area(contours, degree):
    """輪郭の囲む面積。曲線は細かく分けて求める。"""
    total = 0
    for start, *items in contours:
        at, line = start, [start]
        for item in items:
            controls = (at, *item) if degree == 3 and isinstance(item[0], tuple) else (at, item)
            n = len(controls) - 1
            for i in range(1, 17 if n > 1 else 2):
                t = i / 16 if n > 1 else 1
                weights = [math.comb(n, k) * (1 - t) ** (n - k) * t**k for k in range(n + 1)]
                line.append(tuple(sum(w * p[j] for w, p in zip(weights, controls)) for j in (0, 1)))
            at = controls[-1]
        assert math.dist(at, start) < 1e-3, "閉じていない"
        total += sum(p[0] * q[1] - p[1] * q[0] for p, q in zip(line, line[1:])) / 2
    return total


def quadratic_area(knots):
    """2次のベジェ曲線の輪郭が囲む面積。線の上の点を結ぶ多角形に、曲線のふくらみを足す。"""
    full = []
    for p, q in zip(knots, (*knots[1:], knots[0])):
        full.append(p)
        if not p[2] and not q[2]:
            full.append(((p[0] + q[0]) / 2, (p[1] + q[1]) / 2, True))
    first = next(i for i, k in enumerate(full) if k[2])
    full = full[first:] + full[: first + 1]
    total, at = 0, None
    for i, (x, y, on) in enumerate(full):
        if on:
            if at:
                total += (at[0] * y - at[1] * x) / 2
            at = x, y
        else:
            (px, py), (qx, qy, _) = at, full[i + 1]
            # 放物線と弦の間は、3点の三角形の2/3
            total += ((x - px) * (qy - py) - (y - py) * (qx - px)) / 2 * 2 / 3
    return total


def points(paths):
    for path in paths:
        for item in path:
            if item != "閉じる":
                yield from item if isinstance(item[0], tuple) else (item,)


def box(paths):
    xs, ys = zip(*points(paths))
    return min(xs), min(ys), max(xs), max(ys)


class EpsTest(unittest.TestCase):
    def near(self, a, b, delta=0.001):
        for p, q in zip(a, b, strict=True):
            self.assertAlmostEqual(p, q, delta=delta, msg=f"{a} {b}")

    def test_comments(self):
        data = to_eps(document(RectShape((3, 4), 100, 50, style=Style(width=1)), TextShape((10, 10), "図")))
        self.assertTrue(data.startswith(b"%!PS-Adobe-3.0 EPSF-3.0\n"))
        self.assertTrue(data.endswith(b"%%EOF\n"))
        lines = data.decode("ascii").splitlines()
        self.assertIn(f"%%BoundingBox: 0 0 {math.ceil(101 * 72 / 25.4)} {math.ceil(51 * 72 / 25.4)}", lines)
        self.assertLess(max(map(len, lines)), 256)

    def test_empty_drawing(self):
        with self.assertRaisesRegex(FileError, "図形がありません"):
            to_eps(Document())

    def test_shapes(self):
        rect = RectShape((100, 50), 20, 10, style=Style(stroke="#ff0000", width=0.5, fill="#808080"))
        fill, stroke = Eps(to_eps(document(rect))).steps
        self.assertEqual((fill[0], round(fill[2], 3)), ("eofill", 0.502))
        self.assertEqual((stroke[0], stroke[2:]), ("stroke", ((1, 0, 0), 0.5, 1, [])))
        self.assertEqual(stroke[1][0][-1], "閉じる")
        self.near(box(stroke[1]), (0.25, 0.25, 20.25, 10.25))
        lower = RectShape((100, 20), 5, 5)
        second = Eps(to_eps(document(rect, lower))).steps[2]
        self.near(box(second[1]), (0.25, 0.175, 5.25, 5.175))

    def test_scale(self):
        doc = document(RectShape((0, 0), 20, 10, style=Style(width=0.5)), sheet=Sheet(scale="1:2"))
        (step,) = Eps(to_eps(doc)).steps
        self.near(box(step[1]), (0.25, 0.25, 10.25, 5.25))
        self.assertAlmostEqual(step[3], 0.5)

    def test_sheet(self):
        doc = document(RectShape((50, 50), 20, 10), sheet=Sheet("A4"))
        self.assertIn("%%BoundingBox: 0 0 842 596", Eps(to_eps(doc)).lines)

    def test_circle(self):
        (step,) = Eps(to_eps(document(CircleShape((0, 0), 50, style=Style(width=0.2))))).steps
        ((start, *curves),) = step[1]
        for a, b, c in curves[:-1]:
            for t in (0.2, 0.5, 0.8):
                u = 1 - t
                k = u**3, 3 * u * u * t, 3 * u * t * t, t**3
                p = [sum(w * q[i] for w, q in zip(k, (start, a, b, c))) for i in (0, 1)]
                self.assertAlmostEqual(math.dist(p, (50.1, 50.1)), 50, delta=0.001)
            start = c

    def test_dashes(self):
        line = LineShape((0, 0), (20, 0), style=Style(width=1, dash="dash"))
        (step,) = Eps(to_eps(document(line))).steps
        self.assertGreater(len(step[1]), 2)
        self.assertEqual((step[4], step[5]), (0, []))
        long = LineShape((0, 0), (1e6, 0), style=Style(width=0.13, dash="dot"))
        (step,) = Eps(to_eps(document(long))).steps
        self.assertEqual((len(step[1]), len(step[5])), (1, 2))

    @unittest.skipUnless(fonts(), "フォントがない")
    def test_text_is_outlined(self):
        for align, angle in (("left", 0), ("center", 0), ("right", 0), ("center", math.radians(90))):
            text = TextShape((40, 30), "EEE", 3.6, angle, align)
            frame = LineShape((0, 0), (80, 60), style=Style(width=0.2))
            step = Eps(to_eps(document(frame, text))).steps[1]
            self.assertEqual((step[0], len(step[1]), step[2]), ("fill", 3, 0))
            x0, y0, x1, y1 = box(step[1])
            width, height = (y1 - y0, x1 - x0) if angle else (x1 - x0, y1 - y0)
            self.assertAlmostEqual(height, 3.5, delta=0.02)  # 大文字の高さは、0.7倍
            self.assertAlmostEqual(width, 5 * (3 * 0.506 - 0.14), delta=0.1)
            left = {"left": x0, "center": (x0 + x1) / 2, "right": x1}[align]
            self.assertAlmostEqual(left, 40.1, delta=0.6)

    @unittest.skipUnless(fonts(), "フォントがない")
    def test_outline_is_exact(self):
        """2次から3次の曲線に直しても、囲む面積は変わらない。"""
        size = 20 / 0.72
        for char in "Oé&図あ⌀":
            step = Eps(to_eps(document(TextShape((0, 0), char, 20)))).steps[0]
            placed = layout(Text(char, (0, 0), 20))
            contours = placed.runs[0].font.outline(char)
            expected = [quadratic_area(c) * size * size * placed.squeeze for c in contours]
            drawn = [area([[p for p in path if p != "閉じる"]], 3) for path in step[1]]
            self.near(drawn, expected, 0.3)
        # 線の上の点がない輪郭
        for on in (4, 2):  # 4番はないため、すべてが線の外の点になる
            knots = tuple((x, y, i == on) for i, (x, y) in enumerate(((0, 0), (3, 0), (3, 2), (0, 2))))
            path = []
            for line in eps._contour(knots):
                *v, command = line.split()
                v = [float(x) for x in v]
                if command == "c":
                    path.append(tuple(zip(v[::2], v[1::2])))
                elif command == "m":
                    path.append(tuple(v))
            self.assertAlmostEqual(area([path], 3), quadratic_area(knots), delta=0.01)

    @unittest.skipUnless(fonts(), "フォントがない")
    def test_text_is_inside_the_page(self):
        for content in ("ÅÉgjy|", "図（ぬ", "W" * 9):
            for align in ("left", "center", "right"):
                for angle in (0, 0.5, math.pi / 2, 4):
                    doc = document(TextShape((0, 0), content, 10, angle, align))
                    page = drawing_page(doc)
                    x0, y0, x1, y1 = box(Eps(to_eps(doc)).steps[0][1])
                    self.assertGreater(min(x0, y0), -0.6, (content, align, angle))
                    self.assertLess(max(x1 - page.width, y1 - page.height), 0.6, (content, align, angle))

    @unittest.skipUnless(fonts(), "フォントがない")
    def test_same_character_is_written_once(self):
        eps_ = Eps(to_eps(document(TextShape((0, 0), "あ aあ"), SymbolShape("npn", (0, 20), label="a"))))
        self.assertEqual(len(eps_.glyphs), 3)  # あ、日本語のフォントのa、英字のフォントのa

    def test_without_fonts(self):
        original = eps.fonts
        self.addCleanup(setattr, eps, "fonts", original)
        eps.fonts = lambda: ()
        self.assertEqual(len(Eps(to_eps(document(RectShape((0, 0), 5, 5)))).steps), 1)
        with self.assertRaisesRegex(FileError, "フォント"):
            to_eps(document(TextShape((0, 0), "a")))


class PageTest(unittest.TestCase):
    def test_sharp_corner_is_inside(self):
        """線の太さでとがった角の先も、図の範囲に入る。"""
        corner = PathShape((Line((0, 0), (20, 4)), Line((20, 4), (0, 8))), style=Style(width=2))
        page = drawing_page(document(corner))
        half = math.atan2(4, 20)
        self.assertAlmostEqual(page.left + page.width, 20 + 1 / math.sin(half), delta=1e-6)
        # とがりが太さの10倍を超えると、切り落とされる
        blunt = PathShape((Line((0, 0), (20, 1)), Line((20, 1), (0, 2))), style=Style(width=2))
        page = drawing_page(document(blunt))
        self.assertAlmostEqual(page.left + page.width, 21, delta=1e-6)

    def test_quarter_circle_is_one_curve(self):
        for sweep, count in ((math.pi / 2 * (1 + 1e-12), 1), (math.pi / 2 * 1.01, 2), (-math.pi, 2)):
            curves = list(beziers(Chain((Arc((1, 2), 5, 0.3, sweep),)), math.pi / 2))
            self.assertEqual([len(c) for c in curves], [3] * count)

    def test_closed_corner_and_arrow(self):
        points_ = (20, 4), (0, 8), (0, 0)
        lines = tuple(Line(p, q) for p, q in zip(points_, points_[1:] + points_[:1]))
        page = drawing_page(document(PathShape(lines, True, style=Style(width=2))))
        self.assertGreater(page.left + page.width, 25)
        plain = drawing_page(document(LineShape((0, 0), (30, 0), style=Style(width=1))))
        arrow = drawing_page(document(LineShape((0, 0), (30, 0), style=Style(width=1, end="arrow"))))
        self.assertGreater(arrow.height, 2 * plain.height)


@unittest.skipUnless([f.family for f in fonts()][:2] == ["Segoe UI", "Yu Gothic UI"], "フォントがない")
class FontTest(unittest.TestCase):
    def test_widths(self):
        segoe = fonts()[0]
        for code, width in enumerate(WIDTHS, 32):
            self.assertAlmostEqual(segoe.advance(chr(code)), width / 100, delta=0.0051)

    def test_outlines(self):
        segoe, gothic = fonts()[:2]
        self.assertEqual([len(segoe.outline(c)) for c in " IOiBé"], [0, 1, 2, 2, 3, 3])
        self.assertTrue(gothic.has("𠮷"))
        self.assertFalse(segoe.has("図"))
        self.assertFalse(gothic.suits("é"))
        self.assertFalse(gothic.suits("\ue000"))  # 文字コードにはあるが、字形がない
        for font in fonts():
            for char, low, high, count in (("H", 0, 0.7, 1), ("É", 0, 0.92, 2), ("8", 0, 0.72, 3)):
                if font.has(char):
                    ys = [y for c in font.outline(char) for _, y, _ in c]
                    self.assertAlmostEqual(min(ys), low, delta=0.05, msg=font.family)
                    self.assertAlmostEqual(max(ys), high, delta=0.09, msg=font.family)
                    self.assertEqual(len(font.outline(char)), count, font.family)
        self.assertGreater(len(gothic.outline("図")), 3)
        # 部品を組み合わせた字形も、元の字と同じ所に重なる
        plain, accented = segoe.outline("e"), segoe.outline("é")
        self.assertTrue(set(plain) <= set(accented))
        ys = [y for c in accented for _, y, _ in c]
        self.assertTrue(0.7 < max(ys) < 0.85, max(ys))
        for x, y, _ in (k for c in gothic.outline("国") for k in c):
            self.assertTrue(-0.1 < x < 1.1 and -0.2 < y < 1)

    def test_split(self):
        def runs(content):
            return [(r.font.family, r.content) for r in split(content)]

        self.assertEqual(runs("R1 ±5"), [("Segoe UI", "R1 ±5")])
        # 「é」と「抵」の両方がある文字コードはない
        self.assertEqual(runs("抵抗 R1 é"), [("Yu Gothic UI", "抵抗"), ("Segoe UI", " R1 é")])
        # どの文字コードにもない「⌀」があっても、「Ω」は化けないフォントで書く
        self.assertEqual(runs("抵抗 10 kΩ ⌀5")[::2], [("Yu Gothic UI", "抵抗 10 kΩ "), ("Segoe UI", "5")])
        self.assertEqual([c for _, c in runs("⌀5 é抵抗")], ["⌀", "5 é", "抵抗"])
        self.assertEqual(runs("a\u200bb\ufe0f"), [("Segoe UI", "a\u200bb")])
        self.assertEqual(runs("\uffff"), [("Segoe UI", "\uffff")])  # どのフォントにもない
        self.assertEqual([r.start for r in split("")], [])
        first, second, third = split("⌀5 é抵抗")
        self.assertAlmostEqual(second.start, sum(first.advances))
        self.assertAlmostEqual(third.start, second.start + sum(second.advances))

    def test_layout(self):
        placed = layout(Text("W" * 10, (0, 0), 7.2, align="right"))
        self.assertAlmostEqual(placed.width, 10 * 0.8 * 7.2)
        self.assertAlmostEqual(placed.left, -placed.width)
        self.assertAlmostEqual(placed.squeeze, placed.width / (10 * 10 * fonts()[0].advance("W")))
        self.assertEqual(layout(Text("i", (0, 0), 7.2)).squeeze, 1)


if __name__ == "__main__":
    unittest.main()
