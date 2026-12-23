"""DXFの書き出しと読み込み。"""

import math
import random
import unittest
from collections import Counter

from trimdraft.files import FileError, from_dxf, to_dxf
from trimdraft.files.aci import color_of, nearest
from trimdraft.files.dxf_tags import parse, section
from trimdraft.geometry import Arc, Line, bbox_of, dist, nurbs, signed_area
from trimdraft.model import (
    ArcShape,
    CenterLine,
    CircleShape,
    CurveShape,
    Document,
    LinearDim,
    LineShape,
    PathShape,
    PresetShape,
    RadialDim,
    RectShape,
    RegionShape,
    Sheet,
    Style,
    SymbolShape,
    TextShape,
    WireShape,
)


def document(*shapes, sheet=None):
    doc = Document()
    for s in shapes:
        doc = doc.add(s)
    return doc.with_sheet(sheet) if sheet else doc


def written(*shapes, sheet=None):
    """書き出したモデル空間の要素。"""
    return list(section(parse(to_dxf(document(*shapes, sheet=sheet))), "ENTITIES"))


def tags(*pairs):
    return "".join(f"{code}\n{value}\n" for code, value in pairs)


def dxf(entities="", tables="", blocks="", header=""):
    """要素を並べただけの、短いDXF。"""
    parts = (("HEADER", header), ("TABLES", tables), ("BLOCKS", blocks), ("ENTITIES", entities))
    body = "".join(tags((0, "SECTION"), (2, name)) + text + tags((0, "ENDSEC")) for name, text in parts)
    return body + tags((0, "EOF"))


def entity(kind, *pairs, layer="0"):
    return tags((0, kind), (8, layer), *pairs)


def at(*points, code=10):
    """点の座標。2点目からは、グループコードを1つずつずらす。"""
    return tuple(pair for i, (x, y) in enumerate(points) for pair in ((code + i, x), (code + 10 + i, y)))


def line(p, q, *pairs, layer="0"):
    return entity("LINE", *at(p, q), *pairs, layer=layer)


def shapes(entities="", **parts):
    return from_dxf(dxf(entities, **parts).encode()).doc.shapes


class ExportTest(unittest.TestCase):
    def assertPoint(self, actual, expected, places=7):
        for a, b in zip(actual, expected, strict=True):
            self.assertAlmostEqual(a, b, places)

    def test_file_structure(self):
        doc = document(
            RectShape((0, 0), 100, 50, style=Style(fill="#ffec99", hatch="cross")),
            SymbolShape("resistor", (20, 20), label="R1"),
            SymbolShape("resistor", (60, 20), label="R2"),
            LinearDim((0, 0), (100, 0), (50, -10)),
            TextShape((0, 80), "1行目\n2行目"),
            sheet=Sheet(size="A4"),
        )
        text = to_dxf(doc).decode("cp932")
        self.assertTrue(text.endswith("0\nEOF\n"))
        entities = parse(text.encode("cp932"))
        names = [e.name(2) for e in entities if e.kind == "SECTION"]
        self.assertEqual(names, ["HEADER", "CLASSES", "TABLES", "BLOCKS", "ENTITIES", "OBJECTS"])

        # ハンドルは重ならず、持ち主はすべて実在する
        items = [e for e in entities if e.kind not in ("SECTION", "ENDSEC", "ENDTAB", "EOF")]
        handles = [e.text(105 if e.kind == "DIMSTYLE" else 5) for e in items]
        self.assertEqual((len(set(handles)), "" in handles), (len(handles), False))
        self.assertLess(max(int(h, 16) for h in handles), 0xFFFFF)
        self.assertLessEqual({e.text(330) for e in items}, {"0", *handles})

        tables = list(section(entities, "TABLES"))
        layers = {e.name(2) for e in tables if e.kind == "LAYER"}
        styles = {e.name(2) for e in tables if e.kind == "LTYPE"}
        model = next(e.text(5) for e in tables if e.kind == "BLOCK_RECORD" and e.name(2) == "*MODEL_SPACE")
        drawn = list(section(entities, "ENTITIES"))
        self.assertEqual({e.name(8) for e in drawn} - layers, set())
        self.assertEqual({e.name(6) for e in drawn} - styles, set())
        self.assertEqual({e.text(330) for e in drawn}, {model})
        # 記号は1つのブロックを、置いた数だけ使う
        blocks = [e.name(2) for e in section(entities, "BLOCKS") if e.kind == "BLOCK"]
        self.assertEqual(blocks, ["*MODEL_SPACE", "*PAPER_SPACE", "DT_RESISTOR"])
        self.assertEqual(sum(e.kind == "INSERT" for e in drawn), 2)

    def test_empty_drawing(self):
        with self.assertRaisesRegex(FileError, "図形がありません"):
            to_dxf(Document())
        self.assertTrue(to_dxf(document(sheet=Sheet(size="A4"))))

    def test_lines_keep_their_ends(self):
        (e,) = written(LineShape((1, 2), (1 / 3, 1e6), style=Style(start="arrow")))[:1]
        self.assertEqual(e.kind, "LINE")  # 矢印を付けても縮めない
        self.assertPoint((*e.point(), *e.point(11)), (1, 2, 1 / 3, 1e6), 8)

    def test_circle_and_arcs(self):
        (c,) = written(CircleShape((3, 4), 5))
        self.assertEqual((c.kind, c.point(), c.number(40)), ("CIRCLE", (3, 4), 5))
        for start, sweep, expected in ((0.5, 1.0, (0.5, 1.5)), (0.5, -1.0, (-0.5, 0.5)), (-1, 6, (-1, 5))):
            (a,) = written(ArcShape((3, 4), 5, start, sweep))
            self.assertEqual(a.kind, "ARC")
            degrees = [math.degrees(v) % 360 for v in expected]
            self.assertPoint((a.number(50), a.number(51)), degrees)

    def test_path_is_a_polyline_with_bulges(self):
        half = Arc((10, 0), 5, math.pi, -math.pi)  # 上側の半円を右回り
        big = Arc((15, 5), 5, -math.pi / 2, 1.5 * math.pi)  # 半周より長い円弧は2つに分ける
        (e,) = written(PathShape((Line((0, 0), (5, 0)), half, big), False))
        self.assertEqual((e.kind, e.integer(70), e.integer(90)), ("LWPOLYLINE", 0, 5))
        points = e.points()
        self.assertEqual(points[:3], [(0, 0), (5, 0), (15, 0)])
        self.assertPoint(points[-1], (10, 5))
        self.assertPoint(e.numbers(42), (-1, *[math.tan(1.5 * math.pi / 8)] * 2))
        (e,) = written(RectShape((0, 0), 4, 3))
        self.assertEqual((e.integer(70), len(e.points()), e.numbers(42)), (1, 4, []))

    def test_ellipse(self):
        (e,) = written(PresetShape("ellipse", (1, 2), 10, 30, 0.2))
        self.assertEqual((e.kind, e.point()), ("ELLIPSE", (1, 2)))
        self.assertAlmostEqual(e.number(40), 1 / 3, 9)
        self.assertPoint(e.point(11), (-15 * math.sin(0.2), 15 * math.cos(0.2)))

    def test_line_format(self):
        style = Style("#ff0000", 0.36, "chain2")
        (e,) = written(LineShape((0, 0), (9, 0), style=style), sheet=Sheet(scale="1:10"))
        self.assertEqual((e.integer(62), e.integer(370), e.name(6)), (1, 35, "PHANTOM"))
        self.assertAlmostEqual(e.number(48), 3.6)  # 線種は、太さと尺度に合わせて伸ばす
        self.assertNotIn(420, e)  # 色番号でちょうど表せる
        (e,) = written(LineShape((0, 0), (9, 0), style=Style("#123456")))
        self.assertEqual(e.integer(420), 0x123456)
        (e,) = written(LineShape((0, 0), (9, 0)))
        self.assertEqual((e.integer(62), 420 in e, e.name(6)), (7, False, "CONTINUOUS"))

    def test_fill_and_hatching(self):
        ring = RegionShape((RectShape((0, 0), 40, 20), CircleShape((10, 10), 5)))
        style = Style(fill="#00ff00", hatch="left")
        fill, hatch, *outline = written(ring.with_style(style), sheet=Sheet(scale="1:2"))
        self.assertEqual((fill.name(2), fill.integer(70), fill.integer(62)), ("SOLID", 1, 3))
        self.assertEqual((hatch.name(2), hatch.integer(70), hatch.number(52)), ("ANSI31", 0, 90))
        for e in (fill, hatch):  # 外周と穴
            self.assertEqual(([v for c, v in e.tags if c == 92]), ["3", "18"])
        # 模様の線は、線に垂直な向きに間隔の分だけずれる
        angle = math.radians(hatch.number(53))
        step = complex(hatch.number(45), hatch.number(46))
        self.assertAlmostEqual((step / complex(math.cos(angle), math.sin(angle))).real, 0, 9)
        self.assertAlmostEqual(abs(step), hatch.number(41) * 3.175, 7)
        self.assertEqual(sorted(e.kind for e in outline), ["CIRCLE", "LWPOLYLINE"])

    def test_polygon_fill_is_a_solid(self):
        solid, outline = written(RectShape((0, 0), 4, 3, style=Style(fill="#ff0000")))
        self.assertEqual(solid.kind, "SOLID")
        corners = [solid.point(10 + i) for i in range(4)]
        self.assertEqual(corners, [(0, 0), (4, 0), (0, 3), (4, 3)])  # 3点目と4点目は逆の順
        self.assertEqual(outline.kind, "LWPOLYLINE")

    def test_flat_outline_has_no_fill(self):
        flat = PathShape((Line((0, 0), (9, 0)), Line((9, 0), (0, 0))), True)
        flat = flat.with_style(Style(fill="#ff0000", hatch="right"))
        self.assertEqual([e.kind for e in written(flat)], ["LWPOLYLINE"])

    def test_bar_over_a_pin_name(self):
        """端子の名前の上の線は、記号のブロックの外に、回さずに書く。"""
        shape = SymbolShape("d_flip_flop", (10, 20), math.pi / 2, label="U1", style=Style("#0000ff", 0.5))
        again = from_dxf(to_dxf(document(shape))).doc.shapes
        (bar,) = shape.bars
        found = [
            s for s in again
            if s.curves and min(math.dist(s.curves[0].p0, p) for p in (bar.p0, bar.p1)) < 1e-6
        ]  # fmt: skip
        self.assertEqual([(s.style.stroke, s.style.width) for s in found], [("#0000ff", 0.5)])
        self.assertAlmostEqual(found[0].curves[0].length, bar.curves[0].length)

    def test_symbol_is_a_block(self):
        style = Style("#0000ff", 0.5)
        shape = SymbolShape("diode", (10, 20), math.radians(30), True, 2.0, "D1", style=style)
        insert, label = written(shape)
        self.assertEqual((insert.name(2), insert.point()), ("DT_DIODE", (10, 20)))
        self.assertPoint([insert.number(c) for c in (41, 42, 50)], (-2, 2, 30))
        self.assertEqual((insert.integer(62), insert.integer(370)), (5, 50))
        self.assertEqual((label.kind, label.text(1)), ("TEXT", "D1"))

    def test_text(self):
        (e,) = written(TextShape((5, 6), "幅 100%%c ^A", 3.5, 0.5, "right"), sheet=Sheet(scale="1:10"))
        self.assertEqual((e.kind, e.number(40), e.integer(72)), ("TEXT", 35, 2))
        self.assertAlmostEqual(e.number(50), math.degrees(0.5))
        self.assertNotIn("%%c", e.text(1).replace("%%%", ""))
        (e,) = written(TextShape((5, 6), "{a}\\b\n😀" + "長" * 340, align="center"))
        self.assertEqual((e.kind, e.point(), e.integer(71)), ("MTEXT", (5, 6), 5))
        content = "".join(v for c, v in e.tags if c in (1, 3))
        self.assertEqual(content, "\\{a\\}\\\\b\\P\\U+D83D\\U+DE00" + "長" * 340)
        self.assertAlmostEqual(e.number(44), 1.08)  # 行の間隔は、画面と同じ高さの1.8倍
        self.assertLessEqual(max(len(v.encode("cp932")) for c, v in e.tags if c in (1, 3)), 250)
        (e,) = written(TextShape((5, 6), "a\n%%%c"))
        self.assertNotIn("%%", e.text(1))

    def test_line_is_cut_behind_text(self):
        label = TextShape((50, 0), "AB", align="center", style=Style(fill="#ffffff"))
        first, second, text = written(LineShape((0, 0), (100, 0)), label)
        x0, _, x1, _ = bbox_of([p for c in label.curves for p in (c.p0, c.p1)])
        self.assertPoint((first.number(10), first.number(11)), (0, x0))
        self.assertPoint((second.number(10), second.number(11)), (x1, 100))
        # 文字より手前の線と、背景のない文字の線は切らない
        self.assertEqual([e.kind for e in written(label, LineShape((0, 0), (100, 0)))], ["TEXT", "LINE"])
        plain = label.with_style(Style())
        self.assertEqual([e.kind for e in written(LineShape((0, 0), (100, 0)), plain)], ["LINE", "TEXT"])
        # すっかり隠れる線は書かない
        self.assertEqual([e.kind for e in written(LineShape((49.5, 0), (50, 0)), label)], ["TEXT"])

    def test_wires_and_notes_have_layers(self):
        items = written(
            WireShape(((0, 0), (10, 0), (10, 5))),
            WireShape(((5, 0), (5, 9))),
            LinearDim((0, 0), (10, 0), (5, -8)),
            CenterLine((0, 0), (0, 9), (4, 0), (4, 9)),
        )
        layers = Counter((e.text(8), e.kind) for e in items)
        self.assertEqual(layers["配線", "HATCH"], 1)  # 接続点
        self.assertEqual(layers["寸法", "SOLID"], 2)
        self.assertEqual(layers["寸法", "TEXT"], 1)
        self.assertGreater(layers["中心線", "LINE"], 0)
        label = TextShape((0, 0), "A", style=Style(fill="#ffec99"))
        items = written(label, sheet=Sheet(size="A4"))
        last = [(e.text(8), e.kind) for e in items[-2:]]
        self.assertEqual(last, [("塗りとハッチング", "SOLID"), ("文字", "TEXT")])
        self.assertEqual({e.text(8) for e in items[:-2]}, {"図枠"})


class RoundTripTest(unittest.TestCase):
    """書き出したものを読み込むと、同じ位置に同じ形が戻る。"""

    def read(self, *shapes, sheet=None):
        return from_dxf(to_dxf(document(*shapes, sheet=sheet))).doc

    def test_shapes(self):
        style = Style("#1971c2", 0.5, "dash")
        for shape in (
            LineShape((0, 0), (9, 4), style=style),
            CircleShape((3, 4), 5, style=style),
            ArcShape((3, 4), 5, 0.5, 2, style=style),
            RectShape((1, 2), 30, 20, style=style),
            PresetShape("ellipse", (1, 2), 30, 20, 0.5, style=style),
        ):
            with self.subTest(shape.kind):
                (back,) = self.read(shape).shapes
                self.assertEqual((type(back), back.style), (type(shape), style))
                for a, b in zip(shape.curves, back.curves, strict=True):
                    for t in (0, 0.3, 1):
                        self.assertLess(dist(a.point(t), b.point(t)), 1e-6)

    def test_text(self):
        for content in ("100%%c %d ^J \\P {x} 幅±0.1", "一行目\n{x} \\b %%c\n三行目 ^J", "🙂é　全角"):
            for align in TextShape.ALIGNS:
                for scale in ("1:1", "1:10"):
                    # A3に収まる尺度に戻るように、大きさを決める四角を添える
                    size = 400 if scale == "1:1" else 4000
                    box = RectShape((0, 0), size, size / 2)
                    shape = TextShape((size / 2, size / 4), content, 3.5, 0.5, align, style=Style("#e03131"))
                    doc = self.read(box, shape, sheet=Sheet(scale=scale))
                    back = doc.shapes[-1]
                    self.assertEqual((doc.sheet.scale, back.content), (scale, content))
                    self.assertEqual((back.unit, Document.from_json(doc.to_json())), (doc.sheet.unit, doc))
                    self.assertEqual((back.align, back.style.stroke), (align, "#e03131"))
                    self.assertLess(dist(back.at, shape.at), 1e-6)
                    self.assertAlmostEqual(back.height, 3.5)
                    self.assertAlmostEqual(back.angle, 0.5)

    def test_symbol(self):
        for flip in (False, True):
            shape = SymbolShape("npn", (10, 20), 0.7, flip, 1.5, "Q1", "2SC", style=Style("#0000ff", 0.35))
            doc = self.read(shape)
            texts = sorted(s.content for s in doc.shapes if isinstance(s, TextShape))
            self.assertEqual(texts, ["2SC", "Q1"])
            drawn = [s for s in doc.shapes if not isinstance(s, TextShape)]
            curves = [c for s in drawn for c in s.curves]
            self.assertEqual({s.style.stroke or s.style.fill for s in drawn}, {"#0000ff"})
            for c in shape.curves:
                for t in (0.1, 0.5, 0.9):
                    self.assertLess(min(b.distance(c.point(t)) for b in curves), 1e-6)

    def test_random_drawings(self):
        for seed in range(40):
            r = random.Random(seed)

            def p():
                return r.uniform(-100, 100), r.uniform(-60, 60)

            items = []
            for _ in range(6):
                style = Style(r.choice(("#000000", "#ff0000", "#123456")), r.choice((0.25, 0.5)))
                a, b = p(), p()
                path = (Line(a, b), Arc(b, 4, 0, -5)) if r.random() < 0.5 else (Line(a, b),)
                path = (path[0], Line(b, (b[0] + 4, b[1])), *path[1:])
                items.append(r.choice((
                    LineShape(a, b, style=style),
                    ArcShape(a, r.uniform(1, 30), r.uniform(-9, 9), r.uniform(-6.2, 6.2), style=style),
                    PathShape(path, False, style=style),
                    CurveShape((a, b, p(), p()), style=style),
                    CurveShape((a, b, p(), p()), True, style=style),
                )))  # fmt: skip
            back = self.read(*items).shapes
            with self.subTest(seed=seed):
                self.assertEqual([s.style for s in back], [s.style for s in items])
                for s, t in zip(items, back, strict=True):
                    lengths = (sum(c.length for c in shape.curves) for shape in (s, t))
                    self.assertAlmostEqual(*lengths, 4)
                    for a, b in ((s, t), (t, s)):
                        for c in a.curves:
                            for k in range(5):
                                q = c.point(k / 4)
                                self.assertLess(min(d.distance(q) for d in b.curves), 1e-5)


LAYERS = "".join(
    entity("LAYER", (2, name), (70, flags), (62, color), (6, dash), (370, weight))
    for name, flags, color, dash, weight in (
        ("0", 0, 7, "CONTINUOUS", -3),
        ("Center", 0, 1, "鎖線", 13),
        ("OFF", 0, -3, "CONTINUOUS", -3),
        ("FROZEN", 1, 3, "CONTINUOUS", -3),
    )
) + "".join(
    tags((0, "LTYPE"), (2, name), *((49, v) for v in lengths))
    for name, lengths in (
        ("鎖線", (12, -3, 2, -3)),
        ("HIDDEN", (6, -3)),
        ("DOTS", (0, -2)),
        ("PHANTOM2", (12, -3, 2, -3, 2, -3)),
    )
)


class ImportTest(unittest.TestCase):
    def assertCurves(self, shape, *expected):
        """形が、点の並びのとおりか。"""
        for c, points in zip(shape.curves, expected, strict=True):
            for i, p in enumerate(points):
                self.assertLess(dist(c.point(i / (len(points) - 1)), p), 1e-6)

    def assertRefused(self, data, message):
        with self.assertRaisesRegex(FileError, message):
            from_dxf(data if isinstance(data, bytes) else data.encode())

    def test_format_of_layers(self):
        items = shapes(
            line((0, 0), (9, 0), layer="center")
            + line((0, 1), (9, 1), (62, 5), (6, "hidden"), (370, 50), layer="CENTER")
            + line((0, 2), (9, 2), (420, 0x102030), (6, "Dots"))
            + line((0, 3), (9, 3), (62, 7), (6, "PHANTOM2"), layer="Center")
            + line((0, 4), (9, 4), (62, 255), layer="無い画層")
            + line((0, 5), (9, 5), layer="真の色"),
            tables=LAYERS + entity("LAYER", (2, "真の色"), (70, 0), (62, 1), (420, 0xABCDEF)),
        )
        self.assertEqual([s.style for s in items], [
            Style("#ff0000", 0.13, "chain"),
            Style("#0000ff", 0.5, "dash"),
            Style("#102030", 0.25, "dot"),
            Style("#000000", 0.13, "chain2"),
            Style("#000000", 0.25),  # 白い線は、白い紙でも見えるように黒くする
            Style("#abcdef", 0.25),
        ])  # fmt: skip

    def test_hidden_entities(self):
        data = dxf(
            line((0, 0), (9, 0))
            + line((0, 1), (9, 1), layer="OFF")
            + line((0, 2), (9, 2), layer="Frozen")
            + line((0, 3), (9, 3), (60, 1))
            + entity("POINT", *at((0, 0)), layer="Defpoints"),
            tables=LAYERS,
        )
        result = from_dxf(data.encode())
        self.assertEqual(len(result.doc.shapes), 1)
        self.assertEqual(result.note, "1個の図形を読み込みました。非表示の要素 3個は除きました")

    def test_curves(self):
        full, arc, across, round_ = shapes(
            entity("CIRCLE", *at((1, 2)), (40, 3))
            + entity("ARC", *at((0, 0)), (40, 5), (50, 90), (51, 180))
            + entity("ARC", *at((0, 0)), (40, 5), (50, 270), (51, 90))
            + entity("ARC", *at((0, 0)), (40, 5), (50, 0), (51, 360))
        )
        self.assertEqual((full.center, full.radius), ((1, 2), 3))
        self.assertCurves(arc, [(0, 5), (-5, 0)])
        self.assertCurves(across, [(0, -5), (5, 0), (0, 5)])
        self.assertIsInstance(round_, CircleShape)
        for kind in ("CIRCLE", "ARC"):
            self.assertRefused(dxf(entity(kind, *at((0, 0)), (40, -5), (50, 0), (51, 90))), f"{kind} 1個")

    def test_mirrored_plane(self):
        back = (210, 0), (220, 0), (230, -1)
        arc, path = shapes(
            entity("ARC", *at((10, 0)), (40, 5), (50, 0), (51, 90), *back)
            + entity("LWPOLYLINE", (70, 0), *at((0, 0)), (42, 1), *at((4, 0)), *back)
        )
        self.assertCurves(arc, [(-15, 0), (-10, 5)])
        self.assertCurves(path, [(0, 0), (-2, -2), (-4, 0)])
        tilted = entity("CIRCLE", *at((0, 0)), (40, 5), (210, 1), (220, 0), (230, 0))
        self.assertRefused(dxf(tilted), "読めなかった要素: CIRCLE 1個")

    def test_polylines(self):
        old = entity("POLYLINE", (70, 1)) + "".join(
            entity("VERTEX", *at(p), (42, bulge)) for p, bulge in (((0, 0), 0), ((10, 0), 1), ((10, 6), 0))
        ) + tags((0, "SEQEND"))  # fmt: skip
        new = entity("LWPOLYLINE", (90, 2), (70, 0), (43, 2), *at((0, 0)), (42, -0.5), *at((8, 0)))
        rect = entity("LWPOLYLINE", (70, 1), *at((0, 0)), *at((9, 0)), *at((9, 5)), *at((0, 5)))
        # 最後の点が最初の点と同じなら、閉じた形になる
        same = entity("LWPOLYLINE", (70, 0), *at((0, 0)), *at((9, 0)), *at((4, 5)), *at((0, 0)))
        a, b, c, d = shapes(old + new + rect + same)
        self.assertTrue(a.closed)
        self.assertCurves(a, [(0, 0), (10, 0)], [(10, 0), (13, 3), (10, 6)], [(10, 6), (0, 0)])
        self.assertCurves(b, [(0, 0), (4, 2), (8, 0)])
        self.assertEqual(b.style.width, 2)
        self.assertIsInstance(c, RectShape)
        self.assertEqual((d.closed, len(d.curves)), (True, 3))
        # 曲線にしたポリラインの、制御点は読まない
        extra = entity("VERTEX", *at((99, 99)), (70, 16))
        ends = entity("VERTEX", *at((0, 0)), (70, 8)) + entity("VERTEX", *at((9, 0)), (70, 8))
        (s,) = shapes(entity("POLYLINE", (70, 4)) + extra + ends + tags((0, "SEQEND")))
        self.assertCurves(s, [(0, 0), (9, 0)])
        self.assertRefused(dxf(entity("POLYLINE", (70, 16)) + ends), "POLYLINE 1個")
        (s,) = shapes(entity("LWPOLYLINE", (70, 1), *at((0, 0)), *at((9, 0))))  # 往復するだけの線
        self.assertFalse(s.closed)

    def test_ellipses(self):
        head = (*at((10, 20), (6, 0)), (40, 0.5))
        full, part = shapes(
            entity("ELLIPSE", *head, (41, 0), (42, math.tau))
            + entity("ELLIPSE", *head, (41, 0), (42, math.pi / 2))
        )
        self.assertEqual((full.name, full.center, full.width, full.height), ("ellipse", (10, 20), 12, 6))
        self.assertLess(dist(part.curves[0].p0, (16, 20)), 1e-6)
        self.assertLess(dist(part.curves[-1].p1, (10, 23)), 1e-6)
        back, across = shapes(
            entity("ELLIPSE", *head, (41, 0), (42, math.pi / 2), (210, 0), (220, 0), (230, -1))
            + entity("ELLIPSE", *head, (41, 1.5 * math.pi), (42, 0.5 * math.pi))
        )
        self.assertLess(dist(back.curves[-1].p1, (10, 17)), 1e-6)
        for a, b in zip(across.bbox, (10, 17, 16, 23), strict=True):
            self.assertAlmostEqual(a, b)
        middle = 10 + 6 * math.cos(math.pi / 4), 20 + 3 * math.sin(math.pi / 4)
        self.assertLess(min(c.distance(middle) for c in part.curves), 0.01)

    def test_splines(self):
        w = math.sqrt(0.5)
        quarter = entity(
            "SPLINE", (70, 12), (71, 2), *((40, k) for k in (0, 0, 0, 1, 1, 1)), (41, 1), (41, w), (41, 1),
            *at((5, 0)), *at((5, 5)), *at((0, 5)),
        )  # fmt: skip
        points = (0, 0), (5, 5), (9, 0)
        through = entity("SPLINE", (70, 0), (71, 3), *(pair for p in points for pair in at(p, code=11)))
        through += tags(*at((9, 0), code=11))  # 同じ点が続いていてもよい
        exact, passing = shapes(quarter + through)
        for c in exact.curves:  # 重みの付いた曲線は、円弧をちょうど表せる
            self.assertAlmostEqual(abs(complex(*c.center)), 0, 3)
            self.assertAlmostEqual(c.radius, 5, 3)
        self.assertEqual((type(passing), passing.points), (CurveShape, points))
        broken = entity("SPLINE", (71, 3), (40, 0), *at((0, 0)), *at((5, 5)))
        self.assertRefused(dxf(broken), "スプライン 1個")

    def test_blocks(self):
        block = tags((0, "BLOCK"), (8, 0), (2, "Part"), *at((1, 0)))
        body = line((1, 0), (3, 0)) + line((1, 0), (1, 1), (62, 0), (6, "BYBLOCK"), (370, -2))
        body += entity("CIRCLE", *at((1, 0)), (40, 1), (62, 2))
        blocks = block + body + tags((0, "ENDBLK"))
        insert = entity(
            "INSERT", (2, "PART"), *at((10, 20)), (41, 2), (42, 2), (50, 90),
            (62, 3), (370, 35), (6, "HIDDEN"), layer="Center",
        )  # fmt: skip
        first, second, third = shapes(insert, tables=LAYERS, blocks=blocks)
        self.assertCurves(first, [(10, 20), (10, 24)])
        self.assertCurves(second, [(10, 20), (8, 20)])
        self.assertEqual((third.center, third.radius), ((10, 20), 2))
        # 画層0の要素は置いた画層の書式、ByBlockの要素はブロックの書式になる
        self.assertEqual(first.style, Style("#ff0000", 0.13, "chain"))
        self.assertEqual(second.style, Style("#00ff00", 0.35, "dash"))
        self.assertEqual(third.style.stroke, "#ffff00")

        flat = entity("INSERT", (2, "PART"), *at((0, 0)), (41, 3), (42, 1))
        self.assertEqual(shapes(flat, blocks=blocks)[2].name, "ellipse")
        arc = tags((0, "BLOCK"), (2, "ARC")) + entity("ARC", *at((0, 0)), (40, 5), (50, 0), (51, 90))
        turned = entity("INSERT", (2, "ARC"), *at((0, 0)), (41, -2), (42, 2), (50, 90))
        (s,) = shapes(turned, blocks=arc + tags((0, "ENDBLK")))
        self.assertIsInstance(s, ArcShape)  # 裏返しても、円弧は円弧のまま
        self.assertCurves(s, [(0, -10), (-10, 0)])
        grid = entity("INSERT", (2, "PART"), *at((0, 0)), (70, 3), (71, 2), (44, 10), (45, 7), (50, 90))
        centers = {(round(s.center[0]), round(s.center[1])) for s in shapes(grid, blocks=blocks)[2::3]}
        self.assertEqual(centers, {(-y, x) for x in (0, 10, 20) for y in (0, 7)})

    def test_nested_blocks(self):
        def block(name, body):
            return tags((0, "BLOCK"), (2, name), *at((0, 0))) + body + tags((0, "ENDBLK"))

        inner = block("A", line((0, 0), (1, 0)))
        outer = block("B", entity("INSERT", (2, "A"), *at((5, 0)), (41, -1), (50, 90)))
        (s,) = shapes(entity("INSERT", (2, "B"), *at((10, 10)), (42, 2)), blocks=inner + outer)
        self.assertCurves(s, [(15, 10), (15, 8)])
        # 自分自身を含むブロックでも終わる
        loop = block("A", line((0, 0), (1, 0)) + entity("INSERT", (2, "A"), *at((5, 0))))
        result = from_dxf(dxf(entity("INSERT", (2, "A"), *at((0, 0))), blocks=loop).encode())
        self.assertEqual(result.note, "1個の図形を読み込みました。読めなかった要素: ブロック 1個")
        self.assertRefused(dxf(entity("INSERT", (2, "無い"), *at((0, 0)))), "ブロック 1個")

    def test_attributes(self):
        insert = entity("INSERT", (2, "A"), *at((0, 0)), (66, 1))
        shown = entity("ATTRIB", *at((5, 5)), (40, 3), (1, "R1"), (2, "名前"), (70, 0))
        secret = entity("ATTRIB", *at((5, 9)), (40, 3), (1, "型番"), (2, "型番"), (70, 1))
        blocks = tags((0, "BLOCK"), (2, "A")) + line((0, 0), (1, 0)) + tags((0, "ENDBLK"))
        items = shapes(insert + shown + secret + tags((0, "SEQEND")), blocks=blocks)
        self.assertEqual([s.content for s in items if isinstance(s, TextShape)], ["R1"])

    def test_text_positions(self):
        cases = (  # 72と73の値、基準点から見た文字の真ん中の高さ、左右の位置
            ((0, 0), 2, "left"), ((1, 0), 2, "center"), ((2, 0), 2, "right"), ((4, 0), 0, "center"),
            ((0, 2), 0, "left"), ((1, 3), -2, "center"), ((2, 1), 3.2, "right"),
        )  # fmt: skip
        for (across, along), rise, align in cases:
            text = entity(
                "TEXT", *at((10, 20), (30, 40)), (40, 4), (1, "a"), (50, 90), (72, across), (73, along)
            )  # fmt: skip
            (s,) = shapes(text)
            x, y = (30, 40) if across or along else (10, 20)
            self.assertEqual((s.align, s.height), (align, 4))
            self.assertLess(dist(s.at, (x - rise, y)), 1e-9)
            self.assertAlmostEqual(s.angle, math.pi / 2)
        for across in (3, 5):  # 2点の間に収める文字
            (s,) = shapes(entity("TEXT", *at((0, 0), (0, 40)), (40, 4), (1, "a"), (72, across)))
            self.assertEqual(s.align, "center")
            self.assertLess(dist(s.at, (-2, 20)), 1e-9)
            self.assertAlmostEqual(s.angle, math.pi / 2)

    def test_special_characters(self):
        for value, expected in (
            ("%%C5 %%d%%p%%%", "φ5 °±%"),
            ("%%065%%u下線%%u", "A下線"),
            ("\\U+8868\\M+1835C", "表ソ"),
            ("a^Ib^ c", "a b^c"),
        ):
            (s,) = shapes(entity("TEXT", *at((0, 0)), (40, 4), (1, value)))
            self.assertEqual(s.content, expected)

    def test_paragraph(self):
        def paragraph(*pairs):
            (s,) = shapes(entity("MTEXT", *at((0, 0)), (40, 5), *pairs))
            return s

        s = paragraph((71, 9), (3, "{\\fArial|b0;\\H1.5x;一}\\P\\C1;"), (1, "\\S+0.1^-0.2; %%c5\\~x"))
        self.assertEqual((s.content, s.align), ("一\n+0.1/-0.2 φ5 x", "right"))
        self.assertAlmostEqual(s.at[1], (5 * 1.8 + 5) / 2)
        self.assertEqual(paragraph((71, 5), (1, "a\\Pb")).at, (0, 0))
        turned = paragraph((71, 1), (1, "a"), (11, 0), (21, 1))
        self.assertAlmostEqual(turned.angle, math.pi / 2)
        self.assertLess(dist(turned.at, (2.5, 0)), 1e-9)
        # 幅を超える文字は折り返し、少し超えるだけなら折り返さない
        self.assertEqual(paragraph((41, 40), (1, "one two three four")).content, "one two\nthree four")
        self.assertEqual(paragraph((41, 12), (1, "漢字")).content, "漢字")
        # 後ろに埋め込まれた別のデータは使わない
        self.assertEqual(paragraph((1, "a"), (101, "Embedded Object"), (11, 0), (21, 1)).angle, 0)
        self.assertEqual(paragraph((41, 21), (1, "漢字漢字漢字")).content, "漢字漢\n字漢字")

    def test_mirrored_text_stays_readable(self):
        blocks = tags((0, "BLOCK"), (2, "A"))
        blocks += entity("TEXT", *at((5, 0)), (40, 3), (1, "abc")) + tags((0, "ENDBLK"))
        (s,) = shapes(entity("INSERT", (2, "A"), *at((0, 0)), (41, -1)), blocks=blocks)
        self.assertEqual((s.align, math.cos(s.angle) > 0), ("right", True))
        self.assertLess(dist(s.at, (-5, 1.5)), 1e-9)

    def test_dimensions(self):
        blocks = tags((0, "BLOCK"), (2, "*D1")) + line((0, 5), (30, 5))
        blocks += entity("MTEXT", *at((15, 7)), (40, 3), (71, 5), (1, "30±0.1")) + tags((0, "ENDBLK"))
        drawn = entity("DIMENSION", (2, "*D1"), (70, 32), *at((30, 5)))
        self.assertEqual([s.kind for s in shapes(drawn, blocks=blocks)], ["line", "text"])

        points = *at((30, 9)), *at((0, 0), (30, 4), code=13)
        flat = entity("DIMENSION", (2, "*D2"), (70, 32), *points, (50, 0), (1, "幅 <>"))
        slant = entity("DIMENSION", (70, 33), *points)
        round_ = entity("DIMENSION", (70, 4), *at((0, 0)), (15, 5), (25, 0), (11, 20), (21, 0))
        across = entity("DIMENSION", (70, 3), *at((-5, 0)), (15, 5), (25, 0), (11, 20), (21, 0))
        (s,) = shapes(entity("DIMENSION", (70, 33), *points, (1, "<>")))
        self.assertEqual(s.text, "")
        a, b, c, d = shapes(flat + slant + round_ + across)
        self.assertEqual((type(a), a.value, a.text), (LinearDim, 30, "幅 <>"))
        self.assertAlmostEqual(b.value, math.hypot(30, 4))
        self.assertEqual((type(c), c.center, c.radius, c.diameter), (RadialDim, (0, 0), 5, False))
        self.assertEqual((d.center, d.radius, d.diameter), ((0, 0), 5, True))

    def test_solid_and_leader(self):
        solid, bow = shapes(
            entity("SOLID", *at((0, 0), (4, 0), (0, 3), (4, 3)), (62, 1))
            + entity("LEADER", (71, 1), *at((0, 0)), *at((5, 5)), *at((9, 5)))
        )
        self.assertIsInstance(solid, RectShape)
        self.assertEqual((solid.style.stroke, solid.style.fill), (None, "#ff0000"))
        self.assertEqual((bow.style.start, len(bow.curves)), ("arrow", 2))

    def hatch(self, *loops, solid=1, angles=(), style=0):
        """loopsは、境界の種類と中身の組。"""
        body = [pair for flags, pairs in loops for pair in ((92, flags), *pairs, (97, 0))]
        return entity(
            "HATCH", *at((0, 0)), (2, "X"), (70, solid), (91, len(loops)), *body, (75, style), (76, 1),
            *((53, a) for a in angles), (98, 1), *at((99, 99)),
        )  # fmt: skip

    def box(self, x, y, w, h):
        corners = (x, y), (x + w, y), (x + w, y + h), (x, y + h)
        return (72, 0), (73, 1), (93, 4), *(v for p in corners for v in at(p))

    def area(self, shape):
        outer, *holes = (abs(signed_area(c)) for c in shape.chains)
        return outer - sum(holes)

    def test_hatch(self):
        loops = (3, self.box(0, 0, 10, 10)), (18, self.box(2, 2, 3, 3)), (18, self.box(3, 3, 1, 1))
        ring, island = sorted(shapes(self.hatch(*loops)), key=lambda s: -self.area(s))
        self.assertAlmostEqual(self.area(ring), 91)
        self.assertAlmostEqual(self.area(island), 1)
        self.assertEqual((ring.style.stroke, ring.style.fill), (None, "#000000"))
        (whole,) = shapes(self.hatch(*loops, style=2))  # 中の島を無視する設定
        self.assertAlmostEqual(self.area(whole), 100)
        cases = ((0,), "right"), ((45, 45), "right"), ((135,), "left"), ((0, 90), "cross")
        for angles, name in cases:
            (s,) = shapes(self.hatch(loops[0], solid=0, angles=angles))
            self.assertEqual((s.style.hatch, s.style.fill), (name, None), angles)

    def test_hatch_edges(self):
        side = (72, 1), *at((5, 0), (-5, 0))
        for way, start, end in ((1, 180, 360), (0, 180, 360)):
            # 時計回りの円弧の角度は、符号を逆にして書いてある
            arc = (72, 2), *at((0, 0)), (40, 5), (50, start), (51, end), (73, way)
            ends = side if way else ((72, 1), *at((5, 0), (-5, 0)))
            (s,) = shapes(self.hatch((1, ((93, 2), *arc, *ends))))
            x0, y0, x1, y1 = s.bbox
            self.assertAlmostEqual(abs(self.area(s)), 12.5 * math.pi, 6)
            self.assertAlmostEqual(y0 if way else y1, -5 if way else 5, 6)
        oval = (72, 3), *at((0, 0), (6, 0)), (40, 0.5), (50, 0), (51, 360), (73, 1)
        (s,) = shapes(self.hatch((1, ((93, 1), *oval))))
        self.assertAlmostEqual(self.area(s), 18 * math.pi, 1)
        part = (72, 3), *at((0, 0), (6, 0)), (40, 0.5), (50, 0), (51, 45), (73, 1)  # 中心から見て45°まで
        (s,) = shapes(self.hatch((1, ((93, 1), *part))))
        x = 6 / math.sqrt(5)
        self.assertLess(min(dist(c.p1, (x, x)) for c in s.curves), 1e-6)
        disc = (72, 2), *at((3, 4)), (40, 5), (50, 0), (51, 360), (73, 1)
        self.assertIsInstance(shapes(self.hatch((1, ((93, 1), *disc))))[0], CircleShape)
        bulged = (72, 1), (73, 1), (93, 2), *at((0, 0)), (42, 1), *at((4, 0)), (42, 1)
        self.assertIsInstance(shapes(self.hatch((3, bulged)))[0], CircleShape)
        # 向きがそろっていない辺や、最後の辺が欠けた境界
        a, b, c, d = (0, 0), (9, 0), (9, 5), (0, 5)
        sides = [(72, 1), *at(a, b), (72, 1), *at(c, b), (72, 1), *at(c, d)]
        for edges in (sides, [*sides, (72, 1), *at(a, d)]):
            (s,) = shapes(self.hatch((1, ((93, 4), *edges))))
            self.assertEqual((type(s), s.width, s.height), (RectShape, 9, 5))
        line_only = (72, 0), (73, 1), (93, 2), *at((0, 0)), *at((4, 0))
        self.assertRefused(dxf(self.hatch((3, line_only))), "ハッチング 1個")
        gap = (93, 1), (72, 4), (94, 3), (73, 0), (74, 0), (95, 0), (96, 0)
        self.assertRefused(dxf(self.hatch((1, gap))), "ハッチング 1個")

    def test_units_and_scale(self):
        def read(size, unit):
            entities = line((0, 0), (size, 0)) + entity("TEXT", *at((0, 0)), (40, size / 100), (1, "a"))
            return from_dxf(dxf(entities, header=tags((9, "$INSUNITS"), (70, unit))).encode())

        for unit, factor in ((0, 1), (4, 1), (1, 25.4), (5, 10), (6, 1000)):
            result = read(0.3, unit)
            self.assertAlmostEqual(result.doc.shapes[0].p1[0], 0.3 * factor)
            self.assertEqual("mmに換算" in result.note, factor != 1)
        cases = (420, "1:1", 4.2), (421, "1:2", 2.105), (3000, "1:10", 3), (1e6, "1:100", 100)
        for size, scale, height in cases:
            result = read(size, 4)
            self.assertEqual(result.doc.sheet.scale, scale)
            self.assertAlmostEqual(result.doc.shapes[1].height, height)
            self.assertEqual("尺度" in result.note, scale != "1:1")
        # 縦にも横にも収まる尺度にする。幅のある線は、実際の幅が変わらない太さになる
        wide = entity("LWPOLYLINE", (70, 1), (43, 5), *at((0, 0)), *at((400, 0)), *at((400, 400)))
        doc = from_dxf(dxf(wide).encode()).doc
        self.assertEqual((doc.sheet.scale, doc.shapes[0].style.width), ("1:2", 2.5))

    def test_layout_is_used_when_model_is_empty(self):
        data = dxf(line((0, 0), (9, 0), (67, 1)))
        self.assertIn("レイアウトから", from_dxf(data.encode()).note)
        both = dxf(line((0, 0), (9, 0), (67, 1)) + line((0, 0), (5, 0)))
        (s,) = from_dxf(both.encode()).doc.shapes
        self.assertEqual(s.p1, (5, 0))

    def test_unreadable_entities_are_reported(self):
        bad = line((0, 0), (0, 0)) + line((0, 0), ("x", 1)) + line((0, 0), ("nan", 1))
        bad += entity("CIRCLE", *at((0, 0)), (40, -1))
        result = from_dxf(dxf(line((0, 0), (9, 0)) + entity("3DSOLID") + entity("IMAGE") * 2 + bad).encode())
        self.assertEqual(len(result.doc.shapes), 1)
        note = "読めなかった要素: 画像 2個、LINE 2個、3次元の立体 1個、CIRCLE 1個"
        self.assertIn(note, result.note)

    def test_other_files_are_refused(self):
        self.assertRefused(b"AutoCAD Binary DXF\r\n\x1a\x00", "バイナリ形式")
        self.assertRefused(b"AC1032\x00\x00", "DWG")
        for data in (b"", b"{}", b"\x89PNG\r\n\x1a\n", b"0\nSECTION\n", b"hello\nworld\n"):
            self.assertRefused(data, "読み取れないファイル")
        self.assertRefused(dxf(), "図形がありません")

    def test_encodings(self):
        def read(version, page, encoding, newline="\n", content="表面ソ"):
            header = tags((9, "$ACADVER"), (1, version), (9, "$DWGCODEPAGE"), (3, page))
            text = dxf(entity("TEXT", *at((0, 0)), (40, 3), (1, content)), header=header)
            (s,) = from_dxf(text.replace("\n", newline).encode(encoding)).doc.shapes
            return s.content

        for case in (
            ("AC1032", "ANSI_1252", "utf-8"),
            ("AC1032", "ANSI_932", "utf-8-sig"),
            ("AC1015", "ANSI_932", "cp932"),
            ("AC1009", "なし", "cp932"),  # 文字コードが書かれていないファイル
            ("AC1009", "なし", "utf-8"),
        ):
            self.assertEqual(read(*case), "表面ソ")
            self.assertEqual(read(*case, newline="\r\n"), "表面ソ")
        for version, encoding in (("AC1015", "cp1252"), ("AC1032", "utf-8")):
            self.assertEqual(read(version, "ANSI_1252", encoding, content="Ø10 é"), "Ø10 é")


class PartsTest(unittest.TestCase):
    def test_color_numbers(self):
        for index, color in ((1, "#ff0000"), (5, "#0000ff"), (7, "#ffffff"), (30, "#ff7f00")):
            self.assertEqual(color_of(index), color)
        self.assertEqual(nearest("#000000"), 7)
        for index in range(1, 256):
            if color_of(index) != "#000000":
                self.assertEqual(color_of(nearest(color_of(index))), color_of(index))

    def test_nurbs_matches_a_bezier_curve(self):
        points = (0, 0), (3, 9), (8, -4), (10, 5)
        curves = nurbs(3, [0, 0, 0, 0, 2, 2, 2, 2], points)
        self.assertLess(dist(curves[0].p0, points[0]) + dist(curves[-1].p1, points[-1]), 1e-6)
        for i in range(21):
            t = i / 20
            weights = (1 - t) ** 3, 3 * t * (1 - t) ** 2, 3 * t * t * (1 - t), t**3
            p = tuple(sum(w * q[k] for w, q in zip(weights, points)) for k in (0, 1))
            self.assertLess(min(c.distance(p) for c in curves), 0.01)
        # 節点が重なっていても、つながった曲線になる
        curves = nurbs(3, [0, 0, 0, 0, 1, 1, 2, 2, 2, 2], (*points, (14, 9), (20, 0)))
        for a, b in zip(curves, curves[1:]):
            self.assertLess(dist(a.p1, b.p0), 1e-6)
        self.assertLess(dist(curves[-1].p1, (20, 0)), 1e-6)
        for args in ((3, [0, 1], points), (1, [0, 0, 1, 0.5, 1, 1], points), (0, [0] * 5, points)):
            with self.assertRaises(ValueError):
                nurbs(*args)
        with self.assertRaises(ValueError):
            nurbs(3, [0, 0, 0, 0, 2, 2, 2, 2], points, (1, 1, 0, 1))


if __name__ == "__main__":
    unittest.main()
