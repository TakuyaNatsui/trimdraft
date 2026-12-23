"""一覧の図形と、書式。"""

import json
import math
import random
import unittest
from dataclasses import replace

from trimdraft.editor.gallery import GROUPS, ITEMS, catalog
from trimdraft.geometry import (
    Arc,
    Chain,
    Line,
    Motion,
    bbox_of,
    combine,
    dist,
    offset_face,
    signed_area,
)
from trimdraft.model import (
    DASHES,
    PRESETS,
    CircleShape,
    CurveShape,
    Document,
    DocumentError,
    LineShape,
    PathShape,
    PresetShape,
    RectShape,
    RegionShape,
    ShapeError,
    Style,
    with_arrows,
)

SIZES = ((60, 40), (30, 80), (50, 50), (200, 8), (0.05, 0.03))
OUTSIDE = {"callout", "round_callout", "ellipse_callout"}  # しっぽが枠の外に出る


def samples(name, rng):
    values = PRESETS[name].values
    yield None
    if values:
        yield tuple(-60.0 for _ in values)
        yield tuple(60.0 for _ in values)
        yield tuple(rng.uniform(-0.2, 1.2) for _ in values)


class PresetTest(unittest.TestCase):
    def test_every_outline_is_sound(self):
        """調整値が極端でも、線がつながり、枠に収まり、自分自身と交わらない。"""
        rng = random.Random(4)
        for name in PRESETS:
            for w, h in SIZES:
                for adjust in samples(name, rng):
                    with self.subTest(name=name, size=(w, h), adjust=adjust):
                        self.check_outline(PresetShape(name, (w / 2, h / 2), w, h, adjust=adjust))

    def check_outline(self, shape):
        w, h = shape.width, shape.height
        for chain in shape.chains:
            joints = list(zip(chain.curves, chain.curves[1:]))
            if chain.closed:
                joints.append((chain.curves[-1], chain.curves[0]))
            self.assertLess(max((dist(a.p1, b.p0) for a, b in joints), default=0), 1e-6)
            self.assertGreater(min(c.length for c in chain.curves), 1e-6)
        if shape.name not in OUTSIDE:
            x0, y0, x1, y1 = shape.bbox
            slack = 2e-3 * max(w, h)
            self.assertGreaterEqual(min(x0, y0), -slack)
            self.assertLessEqual(max(x1 - w, y1 - h), slack)
            if shape.name != "pie":
                self.assertLess(max(x0, y0, w - x1, h - y1), slack)
        if shape.closed:
            area = signed_area(shape.faces[0]) - sum(abs(signed_area(c)) for c in shape.faces[1:])
            self.assertGreater(area, 0)
            if min(w, h) >= 1:
                regions = combine([shape.faces], "union").regions
                united = sum(signed_area(loop.chain) for region in regions for loop in region)
                self.assertAlmostEqual(united / area, 1, 3)

    def test_grips_stay_under_pointer(self):
        """つまみを今の位置に動かしても変わらず、枠のつまみは動かした先についてくる。"""
        for name in PRESETS:
            for angle, flip in ((0, False), (0.7, True), (-2, False)):
                shape = PresetShape(name, (10, 20), 60, 40, angle, flip)
                for i, p in enumerate(shape.grips):
                    with self.subTest(name=name, angle=angle, grip=i):
                        same = shape.with_grip(i, p)
                        self.assertAlmostEqual(same.width, 60)
                        for a, b in zip(same.grips, shape.grips):
                            self.assertLess(dist(a, b), 1e-6)
                        if i < 8:
                            q = p[0] + 1.5, p[1] - 2.5
                            moved = shape.with_grip(i, q).grips
                            opposite = {0: 2, 1: 3, 2: 0, 3: 1, 4: 6, 5: 7, 6: 4, 7: 5}[i]
                            self.assertLess(dist(moved[opposite], shape.grips[opposite]), 1e-9)
                            if i < 4:
                                self.assertLess(dist(moved[i], q), 1e-9)

    def test_adjust_grips_follow_pointer(self):
        shape = PresetShape("round_rect", (30, 20), 60, 40)
        self.assertEqual(shape.grip_kind(7), "size")
        self.assertEqual(shape.grip_kind(8), "adjust")
        wide = shape.with_grip(8, (12, 33))
        self.assertAlmostEqual(wide.grips[8][0], 12)
        radii = {round(c.radius, 9) for c in wide.curves if isinstance(c, Arc)}
        self.assertEqual(radii, {12})
        self.assertAlmostEqual(shape.with_grip(8, (500, 0)).adjust[0], 0.5)  # 上限で止まる
        callout = PresetShape("callout", (30, 20), 60, 40).with_grip(8, (-20, 55))
        self.assertIn((-20, 55), {(round(x, 6), round(y, 6)) for c in callout.curves for x, y in [c.p0]})
        pie = PresetShape("pie", (0, 0), 40, 40).with_grip(9, (0, 30))
        self.assertAlmostEqual(signed_area(pie.chains[0]), math.pi * 100, 3)

    def test_crossing_over_mirrors(self):
        shape = PresetShape("arrow", (30, 20), 60, 40)
        left = shape.with_grip(5, (-60, 20))  # 右の辺を、左の辺を越えて動かす
        self.assertTrue(left.flip)
        self.assertEqual((left.center, left.width), ((-30, 20), 60))
        tips = [c.p0 for c in left.curves]
        self.assertIn((-60, 20), [(round(x, 9), round(y, 9)) for x, y in tips])
        note = PresetShape("note", (30, 20), 60, 40)
        down = note.with_grip(6, (30, -40))
        flipped = note.transformed(Motion.about((30, 20), math.pi, True)).moved(0, -40)
        for a, b in zip(down.curves, flipped.curves):
            self.assertLess(dist(a.p0, b.p0), 1e-9)

    def test_transformed_matches_outline(self):
        rng = random.Random(8)
        shapes = [PresetShape(name, (10, 20), 60, 40, 0.4, rng.random() < 0.5) for name in PRESETS]
        shapes += [RectShape((0, 0), 30, 10), CircleShape((3, 4), 5), LineShape((0, 0), (5, 5))]
        shapes.append(CurveShape(((0, 0), (10, 10), (20, 0), (15, -10)), True))
        shapes.append(RegionShape((RectShape((0, 0), 30, 20), CircleShape((10, 10), 4))))
        for shape in shapes:
            m = Motion.about((5, 5), rng.uniform(-3, 3), rng.random() < 0.5)
            new = shape.transformed(m)
            with self.subTest(shape=shape):
                self.assertEqual(len(new.curves), len(shape.curves))
                for c in shape.curves:
                    for t in (0, 0.3, 0.7):
                        q = m(c.point(t))
                        self.assertLess(min(d.distance(q) for d in new.curves), 1e-6)

    def test_mirrored_outline_can_be_edited(self):
        """反転して輪郭の向きが逆になっても、合成とオフセットの内外は入れ替わらない。"""

        def area(regions):
            return sum(signed_area(loop.chain) for region in regions for loop in region)

        path = PathShape(PresetShape("l_shape", (30, 20), 60, 40).curves, True)
        hole = PathShape(PresetShape("heart", (30, 20), 20, 20).curves, True)
        for shape in (path, RegionShape((RectShape((0, 0), 60, 40), hole))):
            m = Motion.about(shape.pivot, 0, True)
            new, other = shape.transformed(m), RectShape((-5, -5), 30, 12)
            for distance in (-1, 1):
                a, b = (area(offset_face(s.faces, distance)) for s in (shape, new))
                self.assertAlmostEqual(a, b, 6)
            for operation in ("union", "subtract", "intersect"):
                a = area(combine([shape.faces, other.faces], operation).regions)
                b = area(combine([new.faces, other.transformed(m).faces], operation).regions)
                self.assertAlmostEqual(a, b, 6)

    def test_rect_stays_rect_when_upright(self):
        rect = RectShape((10, 20), 30, 10, id=4, style=Style(fill="#ff0000"))
        tilted = rect.transformed(Motion.about(rect.pivot, math.radians(30)))
        self.assertIsInstance(tilted, PresetShape)
        self.assertEqual((tilted.width, tilted.height, tilted.id), (30, 10, 4))
        back = tilted.transformed(Motion.about(tilted.pivot, math.radians(60)))
        self.assertIsInstance(back, RectShape)
        self.assertAlmostEqual(back.width, 10)
        self.assertEqual((back.id, back.style), (4, rect.style))
        self.assertEqual(
            rect.transformed(Motion.about((0, 0), math.pi / 2)),
            RectShape((-30, 10), 10, 30, id=4, style=rect.style),
        )

    def test_snap_points_of_smooth_outline(self):
        """楕円を表す円弧のつなぎ目には、吸着しない。"""
        kinds = [k for _, k in PresetShape("ellipse", (0, 0), 60, 40).snap_points]
        self.assertEqual(sorted(kinds), ["center", "quad", "quad", "quad", "quad"])
        for name in PRESETS:
            shape = PresetShape(name, (0, 0), 60, 40, 0.5)
            for p, kind in shape.snap_points:
                if kind != "center":
                    self.assertLess(shape.distance(p), 1e-5)

    def test_invalid(self):
        for values in (
            ("nothing", (0, 0), 5, 5),
            ("arrow", (0, 0), 5, 0),
            ("arrow", (0, 0), 0.001, 5),
            ("arrow", (0, 0), math.nan, 5),
            ("arrow", (1e9, 0), 5, 5),
            ("arrow", (0, 0), 5, 5, 0, False, (0.5,)),
            ("arrow", (0, 0), 5, 5, 0, False, (0.5, math.inf)),
        ):
            with self.subTest(values), self.assertRaises(ShapeError):
                PresetShape(*values)


class CurveShapeTest(unittest.TestCase):
    def test_grip_moves_one_point(self):
        curve = CurveShape(((0, 0), (10, 10), (20, 0)))
        self.assertEqual(curve.with_grip(1, (10, 5)).points, ((0, 0), (10, 5), (20, 0)))
        self.assertFalse(curve.closed)

    def test_invalid(self):
        for points in (((0, 0), (1, 1)), ((0, 0), (5, 5), (5, 5)), ((0, 0), (5, 5), (1e9, 0))):
            with self.subTest(points), self.assertRaises(ShapeError):
                CurveShape(points)
        with self.assertRaises(ShapeError):
            CurveShape(((0, 0), (5, 5), (0, 0)), True)


class SmoothPathTest(unittest.TestCase):
    """楕円を切ってできた曲線は、1本の線として編集する。"""

    def setUp(self):
        top = PresetShape("ellipse", (0, 0), 60, 40).curves
        n = len(top) // 2
        self.half = PathShape((*top[:n], Line((-30, 0), (30, 0))), True)

    def test_grips_only_at_ends(self):
        self.assertEqual(len(self.half.grips), 2)
        self.assertIn("2本", self.half.describe())
        whole = PathShape(PresetShape("ellipse", (0, 0), 60, 40).curves, True)
        self.assertEqual(whole.grips, ())

    def test_moving_end_keeps_curve_smooth(self):
        i = min(range(2), key=lambda i: dist(self.half.grips[i], (30, 0)))
        new = self.half.with_grip(i, (40, 10))
        self.assertEqual(len(new.chains[0].curves), len(self.half.segments))
        self.assertEqual(len(new.grips), 2)
        ends = {(round(x, 6), round(y, 6)) for x, y in new.grips}
        self.assertEqual(ends, {(40, 10), (-30, 0)})
        with self.assertRaises(ShapeError):
            self.half.with_grip(i, (-30, 0))

    def test_only_corner_moves_whole(self):
        heart = PresetShape("ellipse_callout", (0, 0), 60, 40)
        arcs = heart.curves[:-2]
        drop = PathShape((*arcs, Line(arcs[-1].p1, arcs[0].p0)), True)
        self.assertEqual(len(drop.grips), 2)


class StyleTest(unittest.TestCase):
    def test_fit(self):
        style = Style("#ff0000", end="arrow", fill="#00ff00")
        self.assertEqual(style.fit(True), Style("#ff0000", fill="#00ff00"))
        self.assertEqual(style.fit(False), Style("#ff0000", end="arrow"))
        bare = Style(stroke=None, fill="#00ff00")
        self.assertEqual(bare.fit(True), bare)
        self.assertEqual(bare.fit(False), Style())  # 開いた線は、塗れないので線を出す

    def test_invalid(self):
        for values in (
            {"stroke": "red"}, {"stroke": "#FFF"}, {"stroke": 5}, {"fill": ["#ffffff"]},
            {"width": 0}, {"width": 1000}, {"width": "1"}, {"width": True}, {"width": math.nan},
            {"dash": "wavy"}, {"dash": ["solid"]}, {"start": "x"}, {"end": None}, {"end": ["arrow"]},
        ):  # fmt: skip
            with self.subTest(values), self.assertRaises(ValueError):
                Style(**values)

    def test_arrow_replaces_end_of_line(self):
        chain = Chain((Line((0, 0), (100, 0)),))
        for width in (0.13, 0.35, 2, 5):
            line, (head,) = with_arrows(chain, Style(width=width, end="arrow"))
            x0, y0, x1, y1 = bbox_of([c.p0 for c in head.outline.curves])
            self.assertEqual((x1, line.p0), (100, (0, 0)))
            # 線の先は矢印の中に隠れ、その位置で矢印は線より太い
            self.assertLess(x0, line.p1[0])
            self.assertGreater((100 - line.p1[0]) / (100 - x0) * (y1 - y0), width)

    def test_heads(self):
        chain = Chain((Arc((0, 0), 20, 0, math.pi),))
        for kind in ("arrow", "open", "diamond", "dot"):
            line, heads = with_arrows(chain, Style(start=kind, end=kind))
            self.assertEqual(len(heads), 2)
            self.assertEqual([h.filled for h in heads], [kind != "open"] * 2)
            for h, tip in zip(heads, ((20, 0), (-20, 0))):
                self.assertLess(min(c.distance(tip) for c in h.outline.curves), 2)
        # 曲線では、矢印の軸が線に沿う
        _, (head,) = with_arrows(chain, Style(width=1, end="arrow"))
        a, tip, b = (c.p0 for c in head.outline.curves)
        self.assertAlmostEqual(math.hypot((a[0] + b[0]) / 2, (a[1] + b[1]) / 2), 20, 1)

    def test_short_line_shrinks_heads(self):
        chain = Chain((Line((0, 0), (1, 0)),))
        line, heads = with_arrows(chain, Style(width=2, start="arrow", end="arrow"))
        self.assertGreater(line.length, 0)
        for h in heads:
            self.assertGreaterEqual(min(c.p0[0] for c in h.outline.curves), 0)
            self.assertLessEqual(max(c.p0[0] for c in h.outline.curves), 1)

    def test_loop_line(self):
        ring = Chain((Line((0, 0), (10, 0)), Line((10, 0), (0, 0))))
        self.assertEqual(len(with_arrows(ring, Style(start="arrow", end="open"))[1]), 2)
        # 終点から矢印の長さだけ戻ると、ちょうど終点に重なる線
        style = Style(end="arrow")
        _, (head,) = with_arrows(Chain((Line((0, 0), (90, 0)),)), style)
        half = (90 - head.outline.curves[0].p0[0]) / 2
        back = Line((-50, 0), (0, 0)), Line((0, 0), (half, 0)), Line((half, 0), (0, 0))
        _, (head,) = with_arrows(Chain(back), style)
        self.assertGreater(head.outline.curves[0].p0[0], 0)

    def test_dash_patterns(self):
        self.assertTrue(all(len(p) % 2 == 0 for p in DASHES.values()))


class SaveTest(unittest.TestCase):
    def setUp(self):
        self.style = Style("#ff0000", 1.4, "chain", fill="#00ff00")
        self.doc = Document()
        for name in PRESETS:
            self.doc = self.doc.add(PresetShape(name, (1, 2), 30, 20, 0.5, True).with_style(self.style))
        self.doc = self.doc.add(CurveShape(((0, 0), (10, 10), (20, 0))).with_style(Style(end="dot")))
        self.doc = self.doc.add(LineShape((0, 0), (1, 1)))

    def test_round_trip(self):
        self.assertEqual(Document.from_json(self.doc.to_json()), self.doc)

    def test_default_style_is_omitted(self):
        *_, curve, line = json.loads(self.doc.to_json())["shapes"]
        self.assertEqual(curve["style"], {"end": "dot"})
        self.assertNotIn("style", line)

    def test_rejects_broken(self):
        def text(**changes):
            shape = {
                "id": 1, "type": "preset", "name": "arrow", "center": [0, 0], "width": 5,
                "height": 5, "angle": 0, "flip": False, "adjust": [0.5, 0.5], **changes,
            }  # fmt: skip
            return json.dumps({"format": "trimdraft", "version": 1, "shapes": [shape]})

        Document.from_json(text())
        curve = {"type": "curve", "closed": False, "points": [[0, 0], [5, 5], [9, 0]]}
        Document.from_json(text(**curve))
        for changes in (
            {"name": "x"}, {"name": None}, {"name": ["arrow"]}, {"center": [0]}, {"width": "5"},
            {"height": 0}, {"angle": None}, {"flip": 1}, {"adjust": [0.5]}, {"adjust": None},
            {"adjust": [0.5, None]}, {"style": 5}, {"style": {"stroke": "red"}},
            {"style": {"width": None}}, {"style": {"dash": {}}},
            {**curve, "points": None}, {**curve, "points": [[0, 0], [5, 5]]}, {**curve, "closed": None},
            {**curve, "points": [[0, 0], [5, 5], [9]]},
        ):  # fmt: skip
            with self.subTest(changes), self.assertRaises(DocumentError):
                Document.from_json(text(**changes))

    def test_region_with_several_loops_inside_is_rejected(self):
        with self.assertRaises(ShapeError):
            RegionShape((RectShape((0, 0), 90, 90), PresetShape("donut", (40, 40), 30, 30)))


class GalleryTest(unittest.TestCase):
    def test_items(self):
        for key, item in ITEMS.items():
            with self.subTest(key):
                shape = item.shape((30, 40), (0, 0))
                if "callout" not in key:
                    for a, b in zip(shape.bbox, (0, 0, 30, 40)):
                        self.assertAlmostEqual(a, b, 1)

    def test_directions(self):
        tips = {"right_arrow": (40, 10), "left_arrow": (0, 10), "up_arrow": (20, 20), "down_arrow": (20, 0)}
        for key, tip in tips.items():
            shape = ITEMS[key].shape((0, 0), (40, 20))
            found = {(round(c.p0[0], 6), round(c.p0[1], 6)) for c in shape.curves}
            self.assertIn(tip, found)
            self.assertNotIn((40 - tip[0], 20 - tip[1]), found)  # 反対側は、軸の端の辺の途中になる

    def test_catalog(self):
        groups = catalog()
        self.assertEqual([g["title"] for g in groups], [title for title, _ in GROUPS])
        for item in (i for g in groups for i in g["items"]):
            self.assertTrue(item["label"] and item["face"] + item["lines"])
        self.assertTrue(json.dumps(groups))

    def test_default_adjust_kept(self):
        self.assertEqual(ITEMS["terminator"].shape((0, 0), (40, 20)).adjust, (0.5,))
        self.assertEqual(replace(PresetShape("arrow", (0, 0), 5, 5)).adjust, (0.5, 0.5))


if __name__ == "__main__":
    unittest.main()
