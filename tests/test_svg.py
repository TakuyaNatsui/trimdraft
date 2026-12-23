"""ハッチングの線と、SVG・印刷用ページの書き出し。"""

import cmath
import math
import re
import unittest
from xml.etree import ElementTree

from trimdraft.files import FileError, to_print_page, to_svg
from trimdraft.geometry import Arc, Chain, Line, contains, hatch_lines
from trimdraft.model import (
    ArcShape,
    CenterMark,
    CircleShape,
    Document,
    LinearDim,
    LineShape,
    PresetShape,
    RectShape,
    RegionShape,
    Sheet,
    Style,
    SymbolShape,
    TextShape,
    WireShape,
)

SVG = "{http://www.w3.org/2000/svg}"


def document(*shapes, sheet=None):
    doc = Document()
    for s in shapes:
        doc = doc.add(s)
    return doc.with_sheet(sheet) if sheet else doc


def polygon(*points):
    return Chain(tuple(Line(p, q) for p, q in zip(points, (*points[1:], points[0]))), True)


def circle(x, y, r):
    return Chain((Arc((x, y), r, 0.0, math.tau),), True)


def drawn(doc):
    """書き出したSVGの、用紙の大きさと要素。"""
    root = ElementTree.fromstring(to_svg(doc))
    items = [e for e in root.iter() if e.tag != SVG + "g"][1:]
    return root, items


def trace(d):
    """pathのdを読み、輪ごとの [(始点, 終点, 半径かNone, 向き)] にする。"""
    loops = []
    for command, body in re.findall("([MLAZ])([^MLAZ]*)", d):
        v = [float(x) for x in body.split()]
        if command == "M":
            loops.append([])
            start = at = complex(*v)
        elif command == "Z":
            if abs(at - start) > 1e-3:
                loops[-1].append((at, start, None, 0))
        else:
            end = complex(*v[-2:])
            loops[-1].append((at, end, v[0], int(v[4])) if command == "A" else (at, end, None, 0))
            at = end
    return loops


def arc_center(at, end, r, clockwise):
    """中心角が180°以下の円弧の中心。画面は下向きがy軸の正なので、clockwiseは見た目の右回り。"""
    half = (end - at) / 2
    rise = math.sqrt(max(0.0, r * r - abs(half) ** 2))
    return at + half + half / abs(half) * (1j if clockwise else -1j) * rise


class HatchLinesTest(unittest.TestCase):
    def check(self, loops, area, angle=45.0, pitch=0.05):
        lines = hatch_lines(loops, math.radians(angle), pitch)
        self.assertAlmostEqual(sum(x.length for x in lines) * pitch, area, delta=area * 1e-3 + 20 * pitch)
        for line in lines:
            self.assertTrue(contains(loops, line.point(0.5)))
            d = (line.p1[0] - line.p0[0]) + 1j * (line.p1[1] - line.p0[1])
            if abs(d) > 1e-3:
                self.assertAlmostEqual(math.sin(cmath.phase(d) - math.radians(angle)), 0, 6)

    def test_areas(self):
        square = polygon((0, 0), (20, 0), (20, 20), (0, 20))
        star = polygon((0, 10), (-6, -8), (9.5, 3), (-9.5, 3), (6, -8))
        for angle in (0, 30, 45, 90, 135):
            with self.subTest(angle):
                self.check([square], 400, angle)
                self.check([circle(3, 4, 10)], 100 * math.pi, angle)
                self.check([square, circle(10, 10, 6)], 400 - 36 * math.pi, angle)
                half = Chain((Arc((0, 0), 10, 0.0, math.pi), Line((-10, 0), (10, 0))), True)
                self.check([half], 50 * math.pi, angle)
        lines = hatch_lines([star], 0.0, 0.05)
        self.assertTrue(all(contains([star], x.point(0.5)) for x in lines))
        self.assertGreater(len(lines), 360)  # 中央の五角形は内側ではないので、左右に分かれる

    def test_lines_through_corners(self):
        """平行線が角や接点をちょうど通っても、はみ出さない。"""
        diamond = polygon((0, -10), (10, 0), (0, 10), (-10, 0))
        lines = hatch_lines([diamond, circle(0, 0, 5)], 0.0, 5.0)
        rows = {}  # 高さごとの、線の長さの合計
        for x in lines:
            y = round(x.p0[1])
            rows[y] = rows.get(y, 0) + x.length
        self.assertEqual({y: round(v, 2) for y, v in rows.items()}, {-10: 0, -5: 10, 0: 10, 5: 10})
        lines = hatch_lines([polygon((0, 0), (10, 0), (10, 10), (0, 10))], 0.0, 5.0)
        self.assertEqual({round(x.length, 6) for x in lines}, {10.0})

    def test_lines_are_shared_by_neighbors(self):
        a, b = polygon((0, 0), (10, 0), (10, 10), (0, 10)), polygon((10, 0), (30, 0), (30, 10), (10, 10))
        ends = {(round(x.p1[0], 4), round(x.p1[1], 4)) for x in hatch_lines([a], math.pi / 4, 2.5)}
        starts = {(round(x.p0[0], 4), round(x.p0[1], 4)) for x in hatch_lines([b], math.pi / 4, 2.5)}
        shared = {p for p in ends if p[0] == 10 and p[1] < 10}
        self.assertEqual(len(shared), 2)
        self.assertLessEqual(shared, starts)

    def test_too_many_lines_are_thinned_out(self):
        lines = hatch_lines([polygon((0, 0), (1e6, 0), (1e6, 1e6), (0, 1e6))], 0.0, 2.5)
        self.assertTrue(1000 <= len(lines) <= 2001)
        self.assertEqual(hatch_lines([], 0.0, 1.0), [])


class DashTest(unittest.TestCase):
    def test_line(self):
        parts = list(Chain((Line((0, 0), (10, 0)),)).dashes((3, 1)))
        self.assertEqual([(p.p0[0], p.p1[0]) for p in parts], [(0, 3), (4, 7), (8, 10)])
        parts = list(Chain((Line((0, 0), (8, 0)),)).dashes((3, 1)))
        self.assertEqual([(p.p0[0], p.p1[0]) for p in parts], [(0, 3), (4, 7)])
        parts = list(Chain((Line((0, 0), (12, 0)),)).dashes((5, 1, 2, 1)))
        self.assertEqual([(p.p0[0], p.p1[0]) for p in parts], [(0, 5), (6, 8), (9, 12)])

    def test_corners(self):
        """角をまたぐ線はつなげたままにする。角で切れるときに、長さのない線を残さない。"""
        square = polygon((0, 0), (6, 0), (6, 6), (0, 6))
        self.assertEqual([len(p.curves) for p in square.dashes((4, 1))], [1, 2, 2, 2, 1])
        for size in (6, 0.6, 1 / 3, 7.7):
            square = polygon((0, 0), (size, 0), (size, size), (0, size))
            for count in (1, 2, 3, 7):
                parts = list(square.dashes((size / count / 2, size / count / 2)))
                self.assertEqual(len(parts), 4 * count)
                for p in parts:
                    self.assertAlmostEqual(p.length, size / count / 2)

    def test_arc(self):
        parts = list(circle(1, 2, 10).dashes((math.pi, math.pi)))
        self.assertEqual(len(parts), 10)
        for p in parts:
            self.assertAlmostEqual(p.length, math.pi)
            self.assertAlmostEqual(math.dist(p.p1, (1, 2)), 10)


class SvgTest(unittest.TestCase):
    def test_page_around_shapes(self):
        root, (item,) = drawn(document(LineShape((10, 10), (60, 40), style=Style(width=2))))
        # 余白5mmと、線の太さの半分
        self.assertEqual((root.get("width"), root.get("height")), ("62mm", "42mm"))
        self.assertEqual(root.get("viewBox"), "0 0 62 42")
        self.assertEqual(item.get("d"), "M6 36L56 6")
        self.assertEqual((item.get("stroke-width"), item.get("stroke")), ("2", "#000000"))
        self.assertEqual(item.get("fill"), "none")

    def test_sheet_page_and_scale(self):
        sheet = Sheet(size="A3", landscape=False, scale="1:2", x=-100, y=-50)
        root, items = drawn(document(RectShape((0, 0), 100, 50, style=Style(width=0.5)), sheet=sheet))
        self.assertEqual((root.get("width"), root.get("height")), ("297mm", "420mm"))
        rect = [e for e in items if e.get("d") == "M50 395L100 395L100 370L50 370L50 395Z"]
        self.assertEqual([e.get("stroke-width") for e in rect], ["0.5"])  # 太さは尺度によらない
        texts = {e.text for e in items if e.tag == SVG + "text"}
        self.assertLessEqual({"図名", "尺度", "1:2"}, texts)

    def test_empty_drawing(self):
        with self.assertRaises(FileError):
            to_svg(Document())
        with self.assertRaises(FileError):
            to_print_page(Document())
        self.assertIn("297mm", to_svg(Document().with_sheet(Sheet(size="A4"))))

    def test_arcs(self):
        shapes = [
            CircleShape((50, 50), 20),
            *(
                ArcShape((50, 50), 20, angle, sweep)
                for angle in (0.0, 2.0)
                for sweep in (0.1, 2.5, -2.5, 6.2, -6.2, math.tau)
            ),
        ]
        for shape in shapes:
            with self.subTest(shape):
                # 用紙の左上が図面の(0, 100)になるようにする
                doc = document(shape, sheet=Sheet(size="A4", x=0, y=-110))
                d = [e.get("d") for e in drawn(doc)[1] if "A" in e.get("d", "")][-1]
                (loop,) = trace(d)
                (curve,) = shape.curves
                self.assertAlmostEqual(abs(loop[0][0] - complex(curve.p0[0], 100 - curve.p0[1])), 0, 3)
                self.assertAlmostEqual(abs(loop[-1][1] - complex(curve.p1[0], 100 - curve.p1[1])), 0, 3)
                turned = 0
                for at, end, r, clockwise in loop:
                    self.assertEqual(r, 20)
                    self.assertAlmostEqual(abs(arc_center(at, end, r, clockwise) - (50 + 50j)), 0, 2)
                    self.assertEqual(clockwise, curve.sweep < 0)
                    turned += 2 * math.asin(min(1.0, abs(end - at) / 2 / r))
                self.assertAlmostEqual(turned, abs(curve.sweep), 3)

    def test_styles(self):
        style = Style("#ff0000", 0.5, "dash", fill="#ffff00", hatch="cross")
        holed = RegionShape((RectShape((0, 0), 40, 40), CircleShape((20, 20), 10)), style=style)
        face, hatch, outline = drawn(document(holed))[1]
        self.assertEqual((face.get("fill"), face.get("fill-rule")), ("#ffff00", "evenodd"))
        self.assertEqual(len(trace(face.get("d"))), 2)
        self.assertEqual((hatch.get("stroke"), hatch.get("stroke-width")), ("#ff0000", "0.18"))
        self.assertGreater(len(trace(hatch.get("d"))), 40)
        self.assertEqual((outline.get("stroke-dasharray"), outline.get("fill")), ("3 1.5", "none"))
        no_line = RectShape((0, 0), 40, 40, style=Style(stroke=None, fill="#00ff00"))
        self.assertEqual([e.get("fill") for e in drawn(document(no_line))[1]], ["#00ff00"])

    def test_arrows(self):
        style = Style("#ff0000", start="open", end="arrow")
        line, solid, opened = drawn(document(LineShape((0, 0), (50, 0), style=style)))[1]
        ((_, end, _, _),) = trace(line.get("d"))[0]
        ((tail, tip, _, _), *_) = trace(solid.get("d"))[0]
        self.assertLess(end.real, tip.real)  # 線は、矢印の先より手前で終わる
        self.assertAlmostEqual(tip.real - trace(line.get("d"))[0][0][0].real, 50, 3)
        self.assertEqual((solid.get("fill"), solid.get("stroke")), ("#ff0000", None))
        self.assertEqual((opened.get("fill"), opened.get("stroke")), ("none", "#ff0000"))

    def test_decorated_preset(self):
        doc = document(PresetShape("cylinder", (0, 0), 30, 40, style=Style(fill="#ffff00")))
        face, outline = drawn(doc)[1]
        self.assertGreater(len(trace(outline.get("d"))), len(trace(face.get("d"))))

    def test_texts(self):
        style = Style("#0000ff", fill="#ffff00")
        text = TextShape((0, 0), "a<b> & \"c\"\n  字下げ", 3.6, math.radians(90), "right", style=style)
        frame, first, second = drawn(document(text))[1]
        self.assertEqual((frame.get("fill"), len(trace(frame.get("d"))[0])), ("#ffff00", 4))
        self.assertEqual((first.text, second.text), ("a<b> & \"c\"", "  字下げ"))
        self.assertEqual((first.get("font-size"), first.get("text-anchor")), ("5", "end"))
        self.assertEqual(first.get("fill"), "#0000ff")
        self.assertTrue(first.get("transform").startswith("rotate(-90 "))
        self.assertIsNone(first.get("textLength"))
        (wide,) = drawn(document(TextShape((0, 0), "MWMW", 3.6)))[1]
        self.assertAlmostEqual(float(wide.get("textLength")), 0.8 * 4 * 3.6)

    def test_notes_symbols_and_dots(self):
        doc = document(
            LinearDim((0, 0), (50, 0), (25, -10)), CenterMark((0, 0), (10, 0)),
            SymbolShape("resistor", (0, 50), label="R1"),
            WireShape(((10, 50), (40, 50))), WireShape(((40, 50), (60, 50))), WireShape(((40, 50), (40, 80))),
        )  # fmt: skip
        items = drawn(doc)[1]
        self.assertEqual([e.text for e in items if e.tag == SVG + "text"], ["50", "R1"])
        dot = items[-1]  # 接続点は、いちばん手前に描く
        self.assertEqual((dot.get("fill"), trace(dot.get("d"))[0][0][2]), ("#000000", 0.8))


class PrintPageTest(unittest.TestCase):
    def page(self, *shapes, sheet=None):
        html = to_print_page(document(*shapes, sheet=sheet))
        width, height = re.search(r"@page { size: (\S+)mm (\S+)mm; margin: 0; }", html).groups()
        self.assertIn(f' width="{width}mm" height="{height}mm" viewBox="0 0 {width} {height}"', html)
        note, d = (re.search(f' {name}="(.*?)"', html)[1] for name in ("data-note", "d"))
        return (float(width), float(height)), note, d

    def test_sheet(self):
        for size, landscape, expected in (("A4", True, (297, 210)), ("A3", False, (297, 420))):
            sheet = Sheet(size=size, landscape=landscape, scale="1:10")
            self.assertEqual(self.page(RectShape((0, 0), 9000, 10), sheet=sheet)[:2], (expected, ""))

    def test_a4_at_full_size(self):
        size, note, d = self.page(RectShape((1000, 1000), 100, 50, style=Style(width=1)))
        self.assertEqual((size, note), ((297, 210), ""))
        self.assertEqual(d, "M98.5 130L198.5 130L198.5 80L98.5 80L98.5 130Z")  # 中央に置く
        self.assertEqual(self.page(RectShape((0, 0), 50, 100))[0], (210, 297))
        self.assertEqual(self.page(LineShape((0, 0), (0, 100)))[0], (210, 297))
        self.assertEqual(self.page(RectShape((0, 0), 185, 250))[:2], ((210, 297), ""))

    def test_large_drawing_is_reduced(self):
        size, note, d = self.page(RectShape((0, 0), 553.65, 100, style=Style(width=0.35)))
        self.assertEqual(size, (297, 210))
        self.assertEqual(note, "A4に収まるように、50%に縮小しています")
        shape = RectShape((0, 0), 1107.3, 100, style=Style(width=0.35))
        note = self.page(shape, sheet=Sheet(scale="1:2"))[1]
        self.assertEqual(note, "A4に収まるように、尺度1:2からさらに50%に縮小しています")
        (sides,) = trace(d)
        self.assertAlmostEqual(sides[0][0].real, 10.0875, 3)
        self.assertAlmostEqual(sides[0][1].real, 297 - 10.0875, 3)


if __name__ == "__main__":
    unittest.main()
