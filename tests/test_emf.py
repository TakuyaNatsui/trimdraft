"""EMFの書き出しと、クリップボードへのコピー。"""

import math
import struct
import subprocess
import sys
import unittest

from trimdraft.files import FileError, to_emf
from trimdraft.files.emf import _fitted
from trimdraft.files.fonts import fonts
from trimdraft.files.page import drawing_page, parted
from trimdraft.geometry import Arc, Chain, Line
from trimdraft.model import (
    ArcShape,
    Area,
    CircleShape,
    Document,
    LineShape,
    PathShape,
    RectShape,
    RegionShape,
    Sheet,
    Stroke,
    Style,
    SymbolShape,
    TextShape,
    WireShape,
)

NAMES = {
    1: "header", 5: "bezier", 6: "lines", 9: "window", 11: "viewport", 14: "eof",
    17: "mapmode", 18: "bkmode", 19: "polyfill", 22: "align", 24: "textcolor", 27: "move",
    37: "select", 39: "brush", 40: "delete", 54: "line", 59: "begin", 60: "end", 61: "close",
    62: "fill", 63: "strokefill", 64: "stroke", 70: "comment", 82: "font", 84: "text", 95: "pen",
}  # fmt: skip


FAR = 5e6


def document(*shapes, sheet=None):
    doc = Document()
    for s in shapes:
        doc = doc.add(s)
    return doc.with_sheet(sheet) if sheet else doc


class Emf:
    """EMFを読み、描く手順を取り出す。座標はmmに直す。"""

    def __init__(self, data):
        self.records = []
        at = 0
        while at < len(data):
            kind, size = struct.unpack_from("<2I", data, at)
            assert size >= 8 and size % 4 == 0 and at + size <= len(data)
            self.records.append((NAMES[kind], data[at + 8 : at + size]))
            at += size
        head = data[: struct.unpack_from("<I", data, 4)[0]]
        self.bounds = struct.unpack_from("<4i", head, 8)
        self.frame = struct.unpack_from("<4i", head, 24)
        self.signature = head[40:44]
        self.size, self.count, self.handles = struct.unpack_from("<2IH", head, 48)
        self.dots, self.millimeters = (struct.unpack_from("<2i", head, k) for k in (72, 80))
        self.micrometers = struct.unpack_from("<2i", head, 100)
        self.steps = []  # (描き方, 線の並び, ペン, ブラシの色)
        self.texts = []
        self._play()

    def _play(self):
        objects, pen, brush, font, color = {}, None, None, None, None
        extent = view = None
        at = (0, 0)
        for name, body in self.records:
            n = struct.unpack_from(f"<{len(body) // 4}i", body)
            if name == "window":
                extent = n
            elif name == "viewport":
                view = n
                # 座標の1がmmでいくつか
                sizes = zip(extent, view, self.millimeters, self.dots)
                self.unit = [m / d * v / e for e, v, m, d in sizes]
            elif name in ("pen", "brush", "font"):
                assert n[0] not in objects and 0 < n[0] < self.handles, "使用中の番号"
                objects[n[0]] = name, body[4:]
            elif name == "select":
                kind, made = objects[n[0]]
                if kind == "pen":
                    style, width, _, rgb, _, count = struct.unpack_from("<6I", made, 16)
                    dash = struct.unpack_from(f"<{count}I", made, 40)
                    pen = n[0], style, width * self.unit[0], rgb, [v * self.unit[0] for v in dash]
                elif kind == "brush":
                    brush = n[0], struct.unpack_from("<3I", made)[1]
                else:
                    font = n[0], made
            elif name == "delete":
                assert n[0] not in [o[0] for o in (pen, brush, font) if o], "使用中のものを消している"
                del objects[n[0]]
            elif name == "begin":
                paths = []
            elif name == "move":
                at = self._mm(n)
                paths.append([at])
            elif name == "line":
                paths[-1].append(self._mm(n))
            elif name in ("lines", "bezier"):
                assert n[4] == (len(n) - 5) // 2
                points = [self._mm(n[i : i + 2]) for i in range(5, len(n), 2)]
                if name == "lines":
                    paths[-1] += points
                else:
                    assert len(points) % 3 == 0
                    paths[-1] += [tuple(points[i : i + 3]) for i in range(0, len(points), 3)]
            elif name == "close":
                paths[-1].append("閉じる")
            elif name in ("fill", "stroke", "strokefill"):
                self.steps.append((name, paths, pen and pen[1:], brush and brush[1]))
            elif name == "textcolor":
                color = n[0]
            elif name == "text":
                self._text(body, font[1], color)

    def _mm(self, p):
        return p[0] * self.unit[0], p[1] * self.unit[1]

    def _text(self, body, font, color):
        count, offset, _ = struct.unpack_from("<3I", body, 36)
        content = body[offset - 8 : offset - 8 + 2 * count].decode("utf-16-le")
        gaps = struct.unpack_from(f"<{count}i", body, struct.unpack_from("<I", body, 64)[0] - 8)
        height, width, angle, turn, weight = struct.unpack_from("<5i", font)
        self.texts.append({
            "content": content,
            "at": self._mm(struct.unpack_from("<2i", body, 28)),
            "gaps": [g * self.unit[0] for g in gaps],
            "size": -height * self.unit[1],
            "width": width * self.unit[0],
            "angle": angle / 10,
            "charset": font[23],
            "face": font[28:92].decode("utf-16-le").rstrip("\0"),
            "color": color,
        })  # fmt: skip


class EmfPlus:
    """併記したEMF+を読み、Emfと同じ形で、描く手順を取り出す。"""

    def __init__(self, emf):
        self.unit = [d / m for d, m in zip(emf.dots, emf.millimeters)]  # 1mmの点の数
        self.records = []
        for name, body in emf.records:
            if name != "comment":
                continue
            size, sign = struct.unpack_from("<I4s", body)
            assert (size, sign) == (len(body) - 4, b"EMF+")
            at = 8
            while at < len(body):
                kind, flags, size, length = struct.unpack_from("<2H2I", body, at)
                assert size % 4 == 0 and size == length + 12 and at + size <= len(body)
                self.records.append((kind, flags, body[at + 12 : at + size]))
                at += size
        self.steps, self.texts = [], []
        self._play()

    def _play(self):
        objects, matrix = {}, None
        for kind, flags, body in self.records:
            if kind == 0x402A:
                matrix = struct.unpack("<6f", body)
            elif kind == 0x4008:
                assert body[:4] == b"\x02\x10\xc0\xdb"
                objects[flags & 0xFF] = flags >> 8, body[4:]
            elif kind == 0x4014:
                assert flags & 0x8000
                self.steps.append(("fill", self._path(objects[flags & 0xFF], matrix), None, self._rgb(body)))
            elif kind == 0x4015:
                pen = self._pen(objects[struct.unpack("<I", body)[0]])
                self.steps.append(("stroke", self._path(objects[flags & 0xFF], matrix), pen, None))
            elif kind == 0x4036:
                assert flags & 0x8000
                self._text(body, objects[flags & 0xFF], matrix)

    def _rgb(self, body):
        value = struct.unpack("<I", body)[0]
        assert value >> 24 == 255
        return (value & 0xFF) << 16 | value & 0xFF00 | value >> 16 & 0xFF

    def _mm(self, m, x, y):
        a, b, c, d, e, f = m
        return (a * x + c * y + e) / self.unit[0], (b * x + d * y + f) / self.unit[1]

    def _path(self, made, matrix):
        kind, body = made
        assert kind == 3
        count, flags = struct.unpack_from("<2I", body)
        assert flags == 0 and len(body) == 8 + 8 * count + -(-count // 4) * 4
        values = struct.unpack_from(f"<{2 * count}f", body, 8)
        paths, curve = [], []
        for x, y, k in zip(values[::2], values[1::2], body[8 + 8 * count :]):
            p = self._mm(matrix, x, y)
            if k == 0:
                paths.append([p])
            elif k & 7 == 1:
                paths[-1].append(p)
            else:
                assert k & 7 == 3
                curve.append(p)
                if len(curve) == 3:
                    paths[-1].append(tuple(curve))
                    curve = []
            if k & 0x80:
                assert not curve
                paths[-1].append("閉じる")
        assert not curve
        return paths

    def _pen(self, made):
        """端が丸いか、太さ、色、破線。"""
        kind, body = made
        assert kind == 2
        _, used, unit, width, start, end, join, miter = struct.unpack_from("<3If3If", body)
        assert (unit, start, join, miter) == (0, end, 3, 10)
        at, dash = 32, ()
        if used != 0x1E:
            assert used == 0x13E
            style, count = struct.unpack_from("<2I", body, at)
            assert style == 5
            dash = struct.unpack_from(f"<{count}f", body, at + 8)
            at += 8 + 4 * count
        assert body[at : at + 8] == b"\x02\x10\xc0\xdb" + bytes(4) and len(body) == at + 12
        return start == 2, width, self._rgb(body[at + 8 :]), [v * width for v in dash]

    def _text(self, body, made, matrix):
        kind, font = made
        assert kind == 6
        size, unit, style, _, length = struct.unpack_from("<f4I", font)
        assert (unit, style) == (0, 0)
        cmap, turned, count = struct.unpack_from("<3I", body, 4)
        assert turned == 0
        places = struct.unpack_from(f"<{2 * count}f", body, 16 + 2 * count)
        assert 0 <= len(body) - 16 - 10 * count < 4
        points = [self._mm(matrix, x, y) for x, y in zip(places[::2], places[1::2])]
        origin, up = self._mm(matrix, 0, 0), self._mm(matrix, 0, -size)
        self.texts.append({
            "codes": struct.unpack_from(f"<{count}H", body, 16),
            "characters": cmap == 1,
            "points": points,
            "size": math.dist(origin, up),
            "angle": math.degrees(math.atan2(origin[0] - up[0], origin[1] - up[1])) % 360,
            "face": font[20 : 20 + 2 * length].decode("utf-16-le"),
            "color": self._rgb(body[:4]),
        })  # fmt: skip


class EmfTest(unittest.TestCase):
    def close(self, a, b, delta=0.0011):
        self.assertEqual(len(a), len(b))
        for p, q in zip(a, b):
            self.assertLess(math.dist(p, q), delta, (a, b))

    def test_header(self):
        for shapes in ([RectShape((0, 0), 10, 7)], [RectShape((0, 0), 10, 7), SymbolShape("npn", (30, 5))]):
            data = to_emf(document(*shapes))
            emf = Emf(data)
            self.assertEqual((emf.signature, emf.size, emf.count), (b" EMF", len(data), len(emf.records)))
            self.assertEqual((emf.records[0][0], emf.records[-1][0]), ("header", "eof"))
            self.assertEqual(emf.records[-1][1][-4:], struct.pack("<I", 20))
            self.assertEqual(emf.micrometers, tuple(1000 * v for v in emf.millimeters))

    def test_empty_or_enormous_drawing(self):
        with self.assertRaisesRegex(FileError, "図形がありません"):
            to_emf(Document())
        with self.assertRaisesRegex(FileError, "大きすぎます"):
            to_emf(document(LineShape((-FAR, 0), (FAR, 0)), sheet=Sheet(scale="10:1")))
        emf = Emf(to_emf(document(RectShape((-FAR, 0), 2 * FAR, 10))))  # 座標は粗くなるが、書ける
        self.assertAlmostEqual(emf.steps[0][1][0][1][0], 2 * FAR, delta=1)

    def test_size_without_text(self):
        """文字がなければ、図の大きさは線の太さも含めた実寸になる。"""
        emf = Emf(to_emf(document(RectShape((5, 5), 10, 7, style=Style(width=0.35)))))
        self.assertEqual(emf.frame, (0, 0, 1035, 735))
        self.assertEqual(emf.bounds, (0, 0, 1034, 734))
        self.assertEqual([d / m for d, m in zip(emf.dots, emf.millimeters)], [100, 100])

    def test_size_with_text(self):
        """PowerPointが足す1点の分だけ、点を減らしておく。点の数は、図の大きさから決まる。"""
        shapes = RectShape((0, 0), 40, 30, style=Style(width=0.35)), TextShape((15, 15), "R1")
        for sheet in (None, Sheet(scale="1:2")):
            emf = Emf(to_emf(document(*shapes, sheet=sheet)))
            scale = 0.5 if sheet else 1
            for size, frame, dots, mm in zip((40, 30), emf.frame[2:], emf.dots, emf.millimeters):
                count = frame / 100 / (25.4 / 96)
                self.assertAlmostEqual(count, round(count), delta=0.02)
                self.assertAlmostEqual(frame / 100 * dots / mm, round(count) - 1, delta=0.1)
                self.assertTrue(0 <= frame / 100 - size * scale - 0.35 < 0.27, frame)
            corners = [p for p in emf.steps[0][1][0] if p != "閉じる"]
            self.assertAlmostEqual(math.dist(*corners[:2]), 40 * scale, delta=0.002)
            self.assertAlmostEqual(math.dist(*corners[1:3]), 30 * scale, delta=0.002)
            self.assertAlmostEqual(emf.steps[0][2][1], 0.35, delta=0.001)
            for i in (0, 1):  # 広げた分は、両側に分ける
                values = [p[i] for p in corners]
                self.assertAlmostEqual(min(values) + max(values), emf.frame[2 + i] / 100, delta=0.02)
        tiny = Emf(to_emf(document(TextShape((0, 0), ".", 0.1))))
        self.assertGreater(min(tiny.dots), 0)

    def test_rectangle(self):
        style = Style(stroke="#c08000", width=0.5, fill="#ffe699")
        emf = Emf(to_emf(document(RectShape((100, 50), 20, 10, style=style))))
        ((kind, (path,), (pen, width, color, dash), brush),) = emf.steps
        self.assertEqual((kind, color, brush, dash), ("strokefill", 0x0080C0, 0x99E6FF, []))
        self.assertEqual(pen & 0xF00, 0)  # 端は丸い
        self.assertAlmostEqual(width, 0.5)
        self.assertEqual(path[-1], "閉じる")
        self.assertEqual(
            {(round(x, 3), round(y, 3)) for x, y in path[:-1]},
            {(0.25, 0.25), (20.25, 0.25), (20.25, 10.25), (0.25, 10.25)},
        )

    def test_arc_is_drawn_as_curves(self):
        emf = Emf(to_emf(document(ArcShape((0, 0), 20, 0.3, 4.0, style=Style(width=0.2)))))
        ((_, ((start, *curves),), _, _),) = emf.steps
        page = drawing_page(document(ArcShape((0, 0), 20, 0.3, 4.0, style=Style(width=0.2))))
        center = page((0, 0))
        self.assertEqual(len(curves), 3)
        self.assertEqual(len(Emf(to_emf(document(CircleShape((0, 0), 9)))).steps[0][1][0]), 1 + 4 + 1)
        self.close([start, curves[-1][-1]], [page((20 * math.cos(a), 20 * math.sin(a))) for a in (0.3, 4.3)])
        for a, b, c in curves:
            for t in (0.25, 0.5, 0.75, 1):
                u = 1 - t
                k = u**3, 3 * u * u * t, 3 * u * t * t, t**3
                p = [sum(w * q[i] for w, q in zip(k, (start, a, b, c))) for i in (0, 1)]
                self.assertAlmostEqual(math.dist(p, center), 20, delta=0.01)
            start = c

    def test_hole_and_hatch(self):
        rect, hole = RectShape((0, 0), 30, 20), CircleShape((15, 10), 5)
        region = RegionShape((rect, hole), style=Style(fill="#ffffff", hatch="right"))
        emf = Emf(to_emf(document(region)))
        self.assertEqual([s[0] for s in emf.steps], ["fill", "stroke", "stroke"])
        self.assertEqual([len(s[1]) for s in (emf.steps[0], emf.steps[2])], [2, 2])
        self.assertIn(("polyfill", struct.pack("<I", 1)), emf.records)

    def test_dashes_become_short_lines(self):
        """破線のペンを使うと、PowerPointでグループ解除ができない。"""
        style = Style(width=1, dash="dash", fill="#ffff00")
        for shape in (RectShape((0, 0), 30, 20, style=style), CircleShape((0, 0), 12, style=style)):
            emf = Emf(to_emf(document(shape)))
            self.assertEqual([s[0] for s in emf.steps], ["fill", "stroke"])
            _, paths, (pen, _, _, dash), _ = emf.steps[1]
            self.assertEqual((pen & 0xF, pen & 0xF00, dash), (0, 0x200, []))
            self.assertGreater(len(paths), 5)
            for path in paths:
                self.assertNotIn("閉じる", path)
                self.assertGreater(len(path), 1)
        # 数が多すぎるときは、ペンに任せる
        emf = Emf(to_emf(document(LineShape((0, 0), (1e6, 0), style=Style(width=0.13, dash="dot")))))
        ((_, paths, (pen, _, _, dash), _),) = emf.steps
        self.assertEqual((len(paths), pen & 0xF, len(dash)), (1, 7, 2))

    def test_lines_without_length_are_dropped(self):
        """長さが0の線が残ると、PowerPointでグループ解除ができない。"""
        tiny = LineShape((0, 0), (0.0002, 0))
        bent = PathShape((Line((0, 5), (10, 5)), Line((10, 5), (10.0002, 5.0)), Line((10.0002, 5), (10, 9))))
        emf = Emf(to_emf(document(tiny, bent)))
        self.assertEqual([len(p) for s in emf.steps for p in s[1]], [3])

    def test_line_is_parted_where_a_curve_turns_back(self):
        """分けないと、Windowsでは、くびれから長いとげが出る。"""
        coil = SymbolShape("coil", (0, 0))
        ((_, paths, _, _),) = Emf(to_emf(document(coil))).steps
        self.assertEqual(len(paths), 4)  # 山は4つ、くびれは3つ
        for a, b in zip(paths, paths[1:]):
            self.close([a[-1][-1]], [b[0]])

        def stroke(*curves, closed=False):
            return Stroke((Chain(curves, closed),), "#000000", 0.35, (), True)

        # 閉じた線は、どこから始まっていても、同じ所で分ける
        outer, inner = Arc((0, 0), 10, 0.0, math.pi), Arc((5, 0), 5, math.pi, -math.pi)
        sides = (Line(p, q) for p, q in (((-10, 0), (-10, -5)), ((-10, -5), (0, -5)), ((0, -5), (0, 0))))
        once = outer, *sides, inner  # 折り返しは(10, 0)だけ
        thrice = outer, Arc((-5, 0), 5, math.pi, -math.pi), inner
        for curves, count in ((once, 1), (thrice, 3)):
            for i in range(len(curves)):
                parts = parted(stroke(*curves[i:], *curves[:i], closed=True)).chains
                self.assertEqual(len(parts), count)
                self.assertEqual(sum(len(c.curves) for c in parts), len(curves))
                self.assertFalse(any(c.closed for c in parts))
                self.assertIn(outer, [c.curves[0] for c in parts])
        two = Arc((0, 0), 5, 0.0, math.pi), Arc((-10, 0), 5, 0.0, math.pi)
        self.assertEqual([len(c.curves) for c in parted(stroke(*two)).chains], [1, 1])
        # なめらかな所、ふつうの角、直線どうしの折り返しは、分けない
        smooth = stroke(Arc((0, 0), 5, 0.0, math.pi), Line((-5, 0), (-5, -9)), Line((-5, -9), (3, -9)))
        sharp = stroke(Line((0, 0), (10, 0)), Line((10, 0), (0, 0.2)))
        for step in (smooth, sharp, Area((Chain(two),), "#000000")):
            self.assertEqual(parted(step), step)

    def test_pens_are_reused(self):
        lines = [LineShape((0, i), (10, i), style=Style(width=w)) for i, w in enumerate((1, 1, 2, 2, 1, 1))]
        emf = Emf(to_emf(document(*lines)))
        self.assertEqual([round(s[2][1], 3) for s in emf.steps], [1, 1, 2, 2, 1, 1])
        self.assertEqual([n for n, _ in emf.records].count("pen"), 3)

    def test_junction_dot(self):
        wires = WireShape(((0, 0), (20, 0))), WireShape(((10, 0), (10, 10)))
        self.assertEqual(Emf(to_emf(document(*wires))).steps[-1][0], "fill")

    @unittest.skipUnless(fonts(), "フォントがない")
    def test_text(self):
        def text(content, height=3.6, angle=0.0, align="left", color="#0060c0"):
            doc = document(TextShape((10, 20), content, height, angle, align, style=Style(stroke=color)))
            return _fitted(drawing_page(doc), True)[0], Emf(to_emf(doc)).texts

        _, (t,) = text("Ag 12")
        self.assertEqual((t["content"], t["face"], t["charset"]), ("Ag 12", "Segoe UI", 0))
        self.assertEqual((t["color"], t["angle"], t["width"]), (0xC06000, 0, 0))
        self.assertAlmostEqual(t["size"], 5, delta=0.002)  # 数字の高さは、文字の大きさの0.72倍
        left = t["at"][0]
        total = sum(t["gaps"])

        _, (t,) = text("Ag 12", align="right")
        self.assertAlmostEqual(sum(t["gaps"]), total, delta=0.002)
        self.assertLess(left, 0.3)
        self.assertLess(t["at"][0], 0.3)  # 右ぞろえでも、書き始めは左端

        page, (t,) = text("Ag 12", angle=math.radians(30), align="right")
        self.assertEqual(t["angle"], 30)
        end = 10 + 1.8 * math.sin(math.radians(30)), 20 - 1.8 * math.cos(math.radians(30))  # 文字の下端
        self.close([page(end)], [(t["at"][0] + total * math.cos(math.radians(30)),
                                  t["at"][1] - total * math.sin(math.radians(30)))], 0.01)  # fmt: skip
        _, (t,) = text("Ag 12", angle=math.radians(-90))
        self.assertEqual(t["angle"], 270)

    @unittest.skipUnless(fonts(), "フォントがない")
    def test_squeezed_text(self):
        shape = TextShape((0, 0), "W" * 12, 3.6)
        emf = Emf(to_emf(document(shape)))
        (t,) = emf.texts
        self.assertAlmostEqual(sum(t["gaps"]), 12 * 0.8 * 3.6, delta=0.01)
        self.assertGreater(t["width"], 0)
        self.assertLess(t["width"], fonts()[0].average * 5)

    @unittest.skipUnless([f.family for f in fonts()][:2] == ["Segoe UI", "Yu Gothic UI"], "フォントがない")
    def test_characters_survive_ungrouping(self):
        """PowerPointでグループ解除をしても「?」にならない、フォントと文字セットを選ぶ。"""
        for content in ("30° ±0.05 ×2", "10 kΩ", "φ20 μm", "A→B ≦5", "抵抗 R1", "これはテスト。"):
            (t,) = Emf(to_emf(document(TextShape((0, 0), content)))).texts
            t["content"].encode({0: "cp1252", 128: "cp932"}[t["charset"]])
            self.assertEqual(t["content"], content)
            self.assertEqual(t["charset"] == 128, t["face"] != "Segoe UI")

    @unittest.skipUnless(fonts(), "フォントがない")
    def test_mixed_fonts(self):
        """1つのフォントで書けない文字列は、続けて置く。"""
        texts = Emf(to_emf(document(TextShape((0, 0), "⌀5 抵抗", 10)))).texts
        self.assertGreater(len(texts), 1)
        for a, b in zip(texts, texts[1:]):
            self.assertAlmostEqual(a["at"][0] + sum(a["gaps"]), b["at"][0], delta=0.01)

    @unittest.skipUnless(fonts(), "フォントがない")
    def test_characters_outside_the_basic_plane(self):
        texts = Emf(to_emf(document(TextShape((0, 0), "a𠮷b")))).texts
        self.assertEqual("".join(t["content"] for t in texts), "a𠮷b")
        self.assertIn(0, [g for t in texts for g in t["gaps"]])


class EmfPlusTest(unittest.TestCase):
    """文字があっても線を滑らかに描くための、EMF+の併記。"""

    def same(self, a, b, delta=0.0015):
        """線の並びが同じか。"""
        self.assertEqual([len(p) for p in a], [len(p) for p in b])
        for p, q in zip((v for path in a for v in path), (v for path in b for v in path)):
            if isinstance(p, str) or isinstance(q, str):
                self.assertEqual(p, q)
                continue
            p, q = (v if isinstance(v[0], tuple) else (v,) for v in (p, q))
            self.assertEqual(len(p), len(q))
            for v, w in zip(p, q):
                self.assertLess(math.dist(v, w), delta)

    def test_only_with_text(self):
        """文字のない図は、EMFだけでも滑らかに描かれる。"""
        plain, lettered = RectShape((0, 0), 10, 7), SymbolShape("npn", (30, 5), label="Q1")
        self.assertNotIn("comment", [n for n, _ in Emf(to_emf(document(plain))).records])
        emf = Emf(to_emf(document(plain, lettered)))
        names = [n for n, _ in emf.records]
        self.assertEqual((names[1], names[-2:]), ("comment", ["comment", "eof"]))
        records = EmfPlus(emf).records
        kinds = [k for k, _, _ in records]
        self.assertEqual((kinds[0], kinds[-1]), (0x4001, 0x4002))
        self.assertEqual((kinds.count(0x4001), kinds.count(0x4002)), (1, 1))
        self.assertEqual(records[0][1:], (1, struct.pack("<4I", 0xDBC01002, 1, 96, 96)))  # 1はEMFとの併記
        self.assertIn((0x401E, 2 << 1 | 1, b""), records)  # 線を滑らかに
        self.assertIn((0x401F, 4, b""), records)  # 文字を滑らかに
        self.assertIn((0x4030, 2, struct.pack("<f", 1)), records)

    def test_same_picture_as_emf(self):
        """グループ解除をすると、EMFの方が使われる。前後で絵が変わらないこと。"""
        fill = Style(fill="#ffe699", stroke="#c08000", width=0.5)
        shapes = (
            RectShape((0, 0), 30, 20, style=fill),
            CircleShape((50, 10), 9, style=Style(width=1, dash="chain", fill="#112233")),
            RegionShape((RectShape((70, 0), 30, 20), CircleShape((85, 10), 5)), style=Style(hatch="cross")),
            LineShape((0, 30), (40, 45), style=Style(width=1, start="open", end="arrow", stroke="#0060c0")),
            ArcShape((60, 35), 8, 0.3, 4.0),
            LineShape((0, 50), (1e6, 50), style=Style(width=0.13, dash="dot")),
            SymbolShape("coil", (90, 40), label="L1", value="10 μH"),  # 文字の後にも、ほかの図形がある
            RectShape((110, 0), 5, 5),
        )
        for sheet in (None, Sheet(scale="1:2")):
            emf = Emf(to_emf(document(*shapes[:5], *shapes[6:], sheet=sheet)))
            plus = EmfPlus(emf)
            # 塗りと線が同じ形なら、形は1度だけ書く
            shared = [s[0] for s in emf.steps].count("strokefill")
            count = sum(k == 0x4008 and f >> 8 == 3 for k, f, _ in plus.records)
            self.assertTrue(0 < shared and count <= len(plus.steps) - shared)
            steps = []
            for kind, paths, pen, brush in emf.steps:
                pen = pen and (pen[0] & 0xF00 == 0, *pen[1:])
                steps += [("fill", paths, None, brush)] if "fill" in kind else []
                steps += [("stroke", paths, pen, None)] if "stroke" in kind else []
            self.assertEqual([(s[0], s[3]) for s in plus.steps], [(s[0], s[3]) for s in steps])
            for (_, a, p, _), (_, b, q, _) in zip(plus.steps, steps):
                self.same(a, b)
                self.assertEqual(p is None, q is None)
                if p:
                    self.assertEqual((p[0], p[2], p[3]), (q[0], q[2], q[3]))
                    self.assertAlmostEqual(p[1], q[1], delta=0.001)
        # 多すぎてペンに任せる破線
        emf = Emf(to_emf(document(shapes[5], shapes[6])))
        (_, _, pen, _), (_, _, plus, _) = emf.steps[0], EmfPlus(emf).steps[0]
        self.assertEqual((len(pen[3]), len(plus[3]), plus[0]), (2, 2, False))
        for a, b in zip(pen[3], plus[3]):
            self.assertAlmostEqual(a, b, delta=0.05)  # 大きな図面なので、EMFの座標は粗い

    @unittest.skipUnless(fonts(), "フォントがない")
    def test_same_text_as_emf(self):
        shapes = (
            TextShape((0, 0), "Ag 12", 3.6, style=Style(stroke="#0060c0")),
            TextShape((5, 20), "φ20", 5, math.radians(30), "right"),
            TextShape((40, 20), "抵抗 10 kΩ ⌀5", 4, math.pi / 2, "center"),
            TextShape((0, 40), "W" * 12, 3.6),
            TextShape((0, 50), "a𠮷b"),
            TextShape((0, 60), "WWWWWWWW⌀WWWWWWWW", 3.6, math.pi / 6),  # 横に縮めて、フォントも分ける
        )
        for sheet in (None, Sheet(scale="1:2")):
            emf = Emf(to_emf(document(*shapes, sheet=sheet)))
            plus = EmfPlus(emf).texts
            self.assertEqual(len(plus), len(emf.texts))
            for a, b in zip(plus, emf.texts):
                self.assertEqual((a["face"], a["color"]), (b["face"], b["color"]))
                self.assertAlmostEqual(a["size"], b["size"], delta=0.003)
                self.assertAlmostEqual((a["angle"] - b["angle"] + 180) % 360, 180, delta=0.06)
                font = next(f for f in fonts() if f.family == a["face"])
                wanted = [ord(c) if a["characters"] else font.glyphs[ord(c)] for c in b["content"]]
                self.assertEqual(list(a["codes"]), wanted)
                self.assertEqual(a["characters"], max(map(ord, b["content"])) < 0x10000)
                turn, x = math.radians(b["angle"]), 0.0
                gaps = [g for g in b["gaps"] if g]
                self.assertEqual(len(gaps), len(a["points"]))
                for p, gap in zip(a["points"], gaps):
                    q = b["at"][0] + x * math.cos(turn), b["at"][1] - x * math.sin(turn)
                    self.assertLess(math.dist(p, q), 0.004, b["content"])
                    x += gap


# ユーザーのクリップボードに触れないように、別のウィンドウ ステーションで試す
ISOLATED = """
import ctypes, sys
from trimdraft import clipboard
from trimdraft.files import to_emf
from trimdraft.model import Document, RectShape, TextShape
user, gdi = ctypes.WinDLL("user32"), ctypes.WinDLL("gdi32")
handle = ctypes.c_void_p
for f in (user.CreateWindowStationW, user.CreateDesktopW, user.GetClipboardData):
    f.restype = handle
station = user.CreateWindowStationW(None, 0, 0x37F, None)
if not station or not user.SetProcessWindowStation(handle(station)):
    sys.exit(3)
desktop = user.CreateDesktopW("test", None, None, 0, 0x1FF, None)
if not desktop or not user.SetThreadDesktop(handle(desktop)):
    sys.exit(3)
name = ctypes.create_unicode_buffer(256)
user.GetUserObjectInformationW(handle(station), 2, name, 512, None)
if name.value in ("", "WinSta0"):
    sys.exit(3)
assert user.OpenClipboard(None) and user.EmptyClipboard() and user.CloseClipboard()
data = to_emf(Document().add(RectShape((0, 0), 10, 7)).add(TextShape((2, 2), "R1 抵抗")))
for _ in range(3):
    clipboard.put_emf(data)
assert user.IsClipboardFormatAvailable(14)
assert user.OpenClipboard(None)
picture = handle(user.GetClipboardData(14))
size = gdi.GetEnhMetaFileBits(picture, 0, None)
copied = ctypes.create_string_buffer(size)
gdi.GetEnhMetaFileBits(picture, size, copied)
assert copied.raw == data
try:
    clipboard.put_emf(data)  # 開いたままなので、使用中になる
except clipboard.ClipboardError as e:
    assert "使っています" in str(e), e
else:
    raise AssertionError
user.CloseClipboard()
for broken in (b"", b"x" * 200, data[:200]):
    try:
        clipboard.put_emf(broken)
    except clipboard.ClipboardError as e:
        assert "形式" in str(e), e
    else:
        raise AssertionError
"""


@unittest.skipUnless(sys.platform == "win32", "Windowsだけの機能")
class ClipboardTest(unittest.TestCase):
    def test_put_emf(self):
        result = subprocess.run([sys.executable, "-c", ISOLATED], capture_output=True, timeout=60)
        if result.returncode == 3:
            self.skipTest("別のウィンドウ ステーションを作れない")
        self.assertEqual(result.returncode, 0, result.stderr.decode(errors="replace"))


if __name__ == "__main__":
    unittest.main()
