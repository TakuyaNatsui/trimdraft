"""配線: 経路、端の移動、部品への追従、接続点。"""

import math
import random
import unittest
from dataclasses import replace

from trimdraft.geometry import ANY, Motion, Port, heading, route, tidy, with_end, with_start
from trimdraft.geometry.route import DOWN, LEFT, RIGHT, UP
from trimdraft.model import (
    SYMBOLS,
    CircleShape,
    Document,
    LinearDim,
    LineShape,
    PathShape,
    PresetShape,
    RectShape,
    ShapeError,
    Style,
    SymbolShape,
    TextShape,
    WireShape,
    moved,
    port_at,
    reshaped,
    touches,
)


def document(*shapes):
    doc = Document()
    for s in shapes:
        doc = doc.add(s)
    return doc


def resistor(x, y, angle=0.0, **values):
    return SymbolShape("resistor", (x, y), angle, **values)


def wire(*points, **values):
    return WireShape(tuple(points), **values)


def shift(dx, dy):
    return Motion(shift=complex(dx, dy))


class TidyTest(unittest.TestCase):
    def test_removes_needless_points(self):
        for points, expected in (
            ([(0, 0), (5, 0), (5, 0), (10, 0)], [(0, 0), (10, 0)]),
            ([(0, 0), (10, 0), (4, 0), (4, 8)], [(0, 0), (4, 0), (4, 8)]),
            ([(0, 0), (0, 5), (0, 0), (8, 0)], [(0, 0), (8, 0)]),
            ([(0, 0), (5, 0), (0, 0)], [(0, 0)]),
            ([(1, 1), (1, 1)], [(1, 1)]),
        ):
            self.assertEqual(tidy(points), expected)


class RouteTest(unittest.TestCase):
    def path(self, a, b, grid=None, swap=False, **ports):
        p, q = Port(a, *ports.get("p", ())), Port(b, *ports.get("q", ()))
        return route(p, q, 5, grid, swap)

    def test_free_ends(self):
        self.assertEqual(self.path((0, 0), (30, 0)), [(0, 0), (30, 0)])
        self.assertEqual(self.path((0, 0), (0, -30)), [(0, 0), (0, -30)])
        self.assertEqual(self.path((0, 0), (30, 20)), [(0, 0), (30, 0), (30, 20)])
        self.assertEqual(self.path((0, 0), (30, 20), swap=True), [(0, 0), (0, 20), (30, 20)])
        self.assertEqual(self.path((3, 4), (3, 4)), [(3, 4)])

    def test_goes_ahead_first(self):
        ahead = {"p": (ANY - {DOWN}, UP)}
        self.assertEqual(self.path((0, 0), (30, 20), **ahead), [(0, 0), (0, 20), (30, 20)])

    def test_between_boxes(self):
        """箱の右から、次の箱の左へ。真ん中で折れる。"""
        ports = {"p": (frozenset({RIGHT}), RIGHT), "q": (frozenset({LEFT}), LEFT)}
        self.assertEqual(self.path((0, 0), (30, 20), **ports), [(0, 0), (15, 0), (15, 20), (30, 20)])
        path = self.path((0, 0), (25, 20), grid=5, **ports)
        self.assertEqual(path, [(0, 0), (10, 0), (10, 20), (25, 20)])

    def test_loops_around(self):
        """後ろにある箱へは、両方から離れてから回り込む。"""
        ports = {"p": (frozenset({RIGHT}), RIGHT), "q": (frozenset({LEFT}), LEFT)}
        path = self.path((50, 0), (0, 20), **ports)
        self.assertEqual(path, [(50, 0), (55, 0), (55, 10), (-5, 10), (-5, 20), (0, 20)])
        path = self.path((50, 0), (0, 0), **ports)
        self.assertEqual((heading(*path[:2]), heading(path[-1], path[-2])), (RIGHT, LEFT))

    def test_any_pair_of_ports(self):
        """どの向きの組み合わせでも、出てよい向きから出る直角の経路になる。"""
        rng = random.Random(1)
        for _ in range(300):
            p, q = ((rng.randint(-4, 4) * 10, rng.randint(-4, 4) * 10) for _ in range(2))
            a, b = (Port(x, frozenset(rng.sample(sorted(ANY), rng.randint(1, 4)))) for x in (p, q))
            path = route(a, b, 5, 5, rng.random() < 0.3)
            if p == q:
                self.assertEqual(path, [p])
                continue
            self.assertEqual((path[0], path[-1]), (p, q))
            WireShape(tuple(path))
            self.assertIn(heading(path[0], path[1]), a.exits)
            self.assertIn(heading(path[-1], path[-2]), b.exits)
            self.assertTrue(all(x % 5 == 0 for point in path for x in point), path)


class EndTest(unittest.TestCase):
    def test_straight_line_gets_a_step(self):
        line = [(0, 0), (30, 0)]
        self.assertEqual(with_end(line, (50, 0)), [(0, 0), (50, 0)])
        self.assertEqual(with_end(line, (30, 10)), [(0, 0), (15, 0), (15, 10), (30, 10)])
        self.assertEqual(with_end(line, (35, 10), 5), [(0, 0), (15, 0), (15, 10), (35, 10)][:1] + [
            (20, 0), (20, 10), (35, 10)
        ])  # fmt: skip
        self.assertEqual(with_end([(0, 0), (0, 30)], (10, 30)), [(0, 0), (0, 15), (10, 15), (10, 30)])
        self.assertEqual(with_end(line, (0, 10)), [(0, 0), (0, 10)])

    def test_corner_follows(self):
        bent = [(0, 0), (30, 0), (30, 20)]
        self.assertEqual(with_end(bent, (40, 25)), [(0, 0), (40, 0), (40, 25)])
        self.assertEqual(with_start(bent, (0, 5)), [(0, 5), (30, 5), (30, 20)])
        self.assertEqual(with_end(bent, (30, 0)), [(0, 0), (30, 0)])

    def test_step_stays_between_the_ends(self):
        step = [(0, 0), (10, 0), (10, 20), (30, 20)]
        self.assertEqual(with_end(step, (40, 5)), [(0, 0), (10, 0), (10, 5), (40, 5)])
        self.assertEqual(with_end(step, (6, 20)), [(0, 0), (3, 0), (3, 20), (6, 20)])
        self.assertEqual(with_end(step, (30, 0)), [(0, 0), (30, 0)])
        # コの字は、段違いではないので、折れる位置を変えない
        hook = [(0, 0), (40, 0), (40, 20), (10, 20)]
        self.assertEqual(with_end(hook, (20, 25)), [(0, 0), (40, 0), (40, 25), (20, 25)])


class WireShapeTest(unittest.TestCase):
    bent = wire((0, 0), (20, 0), (20, 10), (50, 10))

    def test_must_be_orthogonal(self):
        for points in ([(0, 0)], [(0, 0), (0, 0)], [(0, 0), (5, 5)], [(0, 0), (1e9, 0)], []):
            with self.assertRaises(ShapeError):
                WireShape(tuple(points))

    def test_grips(self):
        self.assertEqual(self.bent.grips, ((0, 0), (50, 10), (20, 5)))
        self.assertEqual(self.bent.with_grip(2, (30, 99)).points, ((0, 0), (30, 0), (30, 10), (50, 10)))
        self.assertEqual(self.bent.with_grip(0, (0, 5)).points, ((0, 5), (20, 5), (20, 10), (50, 10)))
        self.assertEqual(self.bent.with_grip(1, (50, 0)).points, ((0, 0), (50, 0)))
        flat = wire((0, 0), (0, 10), (20, 10), (20, 0))
        self.assertEqual(flat.with_grip(2, (99, 15)).points, ((0, 0), (0, 15), (20, 15), (20, 0)))
        with self.assertRaises(ShapeError):
            wire((0, 0), (20, 0)).with_grip(0, (20, 0))

    def test_with_ends(self):
        self.assertIs(self.bent.with_ends((0, 0), (50, 10)), self.bent)
        self.assertEqual(self.bent.with_ends((1, 2), (51, 12)), self.bent.moved(1, 2))
        self.assertIsNone(wire((0, 0), (20, 0)).with_ends((20, 0), (20, 0)))
        ends = wire((0, 0), (20, 0)).with_ends((20, 0), (30, 5)).ends
        self.assertEqual(ends, ((20, 0), (30, 5)))

    def test_turning(self):
        self.assertEqual(self.bent.transformed(Motion.about((0, 0), math.pi / 2)).points[-1], (-10, 50))
        styled = replace(self.bent, id=3, style=Style(end="arrow"))
        slanted = styled.transformed(Motion.about((0, 0), 1))
        self.assertIsInstance(slanted, PathShape)
        self.assertEqual((slanted.id, slanted.style), (3, styled.style))

    def test_kept(self):
        line = LineShape((0, 0), (10, 0))
        self.assertEqual(self.bent.kept(line), wire((0, 0), (10, 0)))
        for other in (LineShape((0, 0), (10, 5)), CircleShape((0, 0), 5), RectShape((0, 0), 5, 5)):
            self.assertIs(self.bent.kept(other), other)
        self.assertIs(line.kept(line), line)

    def test_saved(self):
        doc = document(replace(self.bent, style=Style(stroke="#ff0000", end="arrow")))
        self.assertEqual(Document.from_json(doc.to_json()).shapes, doc.shapes)


class PortTest(unittest.TestCase):
    def test_sides_of_a_box(self):
        box = RectShape((0, 0), 40, 20)
        for p, u in (((40, 5), RIGHT), ((20, 20), UP), ((0, 10), LEFT), ((3, 0), DOWN)):
            self.assertEqual(port_at([box], p), Port(p, frozenset({u}), u))
        self.assertEqual(port_at([box], (0, 0)), Port((0, 0)))
        self.assertEqual(port_at([], (0, 0)), Port((0, 0)))
        diamond = PresetShape("diamond", (0, 0), 20, 10)
        self.assertEqual(port_at([diamond], (-10, 0)).ahead, LEFT)

    def test_symbol(self):
        s = resistor(0, 0, math.pi / 2)
        self.assertEqual(port_at([s], (0, 10)), Port((0, 10), ANY - {DOWN}, UP))
        self.assertEqual(port_at([s], (0, -10)).ahead, DOWN)

    def test_along_a_wire(self):
        w = wire((0, 0), (20, 0), (20, 30))
        self.assertEqual(port_at([w], (10, 0)).exits, {UP, DOWN})
        self.assertEqual(port_at([w], (20, 10)).exits, {LEFT, RIGHT})
        self.assertEqual(port_at([w], (20, 0)).exits, {RIGHT, DOWN})
        self.assertEqual(port_at([w], (0, 0)).exits, ANY - {RIGHT})
        crossing = wire((0, 0), (20, 0), (20, 10), (10, 10), (10, -10))
        self.assertEqual(port_at([crossing], (10, 0)).exits, ANY)


class FollowTest(unittest.TestCase):
    def points(self, doc, id):
        return doc.get(id).points

    def move(self, doc, ids, dx, dy, grid=5):
        return moved(doc, ids, shift(dx, dy), grid).apply(doc)

    def test_part_pulls_the_wire(self):
        doc = document(resistor(0, 0), resistor(60, 0), wire((10, 0), (50, 0)))
        self.assertEqual(self.points(self.move(doc, {2}, 20, 0), 3), ((10, 0), (70, 0)))
        new = self.move(doc, {2}, 0, 20)
        self.assertEqual(self.points(new, 3), ((10, 0), (30, 0), (30, 20), (50, 20)))
        self.assertEqual(self.points(self.move(new, {2}, 0, -20), 3), ((10, 0), (50, 0)))
        self.assertEqual(self.points(self.move(doc, {1, 2}, 5, 5), 3), ((15, 5), (55, 5)))

    def test_only_touching_wires_follow(self):
        doc = document(resistor(0, 0), wire((10, 0), (30, 0)), wire((10, 1), (30, 1)))
        self.assertEqual(moved(doc, {1}, shift(0, 10)).ids, {1, 2})

    def test_wire_with_its_part(self):
        """部品と配線を一緒に選んでも、選んでいない部品とのつながりは切れない。"""
        doc = document(resistor(0, 0), resistor(60, 0), wire((10, 0), (50, 0)), wire((70, 0), (90, 0)))
        new = self.move(doc, {2, 3, 4}, 0, 20)
        self.assertEqual(self.points(new, 3), ((10, 0), (30, 0), (30, 20), (50, 20)))
        self.assertEqual(self.points(new, 4), ((70, 20), (90, 20)))
        doc = document(resistor(0, 0), wire((10, 0), (50, 0)), RectShape((100, 0), 20, 20))
        new = self.move(doc, {2, 3}, 0, 20)  # 選んだ部品とは、つながっていない配線
        self.assertEqual(self.points(new, 2), ((10, 0), (30, 0), (30, 20), (50, 20)))

    def test_wire_between_touching_parts(self):
        """端子どうしが触れた2つの部品の片方と配線を選ぶと、配線は選んだ部品に付いて動く。"""
        doc = document(resistor(0, 0), resistor(20, 0), wire((10, 0), (10, 30)))
        self.assertEqual(self.points(self.move(doc, {2, 3}, 5, 0), 3), ((15, 0), (15, 30)))
        self.assertEqual(self.points(self.move(doc, {2}, 5, 0), 3), ((10, 0), (10, 30)))

    def test_wire_alone_is_detached(self):
        doc = document(resistor(0, 0), wire((10, 0), (50, 0)), wire((30, 0), (30, 20)))
        new = self.move(doc, {2}, 0, 5)
        self.assertEqual(self.points(new, 2), ((10, 5), (50, 5)))
        self.assertEqual(self.points(new, 3), ((30, 5), (30, 20)))  # 枝分かれした先は、つながったまま

    def test_branches_follow(self):
        doc = document(
            resistor(0, 0), wire((10, 0), (50, 0)), wire((30, 0), (30, -20)), wire((30, -10), (60, -10)),
            resistor(40, -20),
        )  # fmt: skip
        new = self.move(doc, {1}, 0, 30)
        self.assertEqual(self.points(new, 2), ((10, 30), (30, 30), (30, 0), (50, 0)))
        self.assertTrue(touches(new.get(2), self.points(new, 3)[0]))
        self.assertTrue(touches(new.get(3), self.points(new, 4)[0]))
        self.assertEqual(self.points(new, 3)[-1], (30, -20))

    def test_branch_stays_when_the_wire_gets_longer(self):
        """配線の真ん中で枝分かれしていても、配線が延びただけなら、枝は動かない。"""
        doc = document(resistor(0, 0), wire((10, 0), (50, 0)), wire((30, 0), (30, -20)))
        self.assertEqual(moved(doc, {1}, shift(-20, 0), 5).ids, {1, 2})
        self.assertEqual(self.points(self.move(doc, {1}, 30, 0), 3)[0], (40, 0))
        bent = document(resistor(0, 0), wire((10, 0), (50, 0), (50, 40)), wire((50, 0), (70, 0)))
        self.assertEqual(self.points(self.move(bent, {1}, 0, 5), 3)[0], (50, 5))  # 角には付いて動く

    def test_long_chain_of_corners(self):
        """角から角へと次々につないだ配線も、端まで付いて動く。"""
        doc = document(resistor(0, 0), wire((10, 0), (30, 0), (30, -40)))
        for i in range(1, 30):
            doc = doc.add(wire((10 + 20 * i, 0), (30 + 20 * i, 0), (30 + 20 * i, -40)))
        new = self.move(doc, {1}, 0, 5)
        self.assertEqual({w.points[0][1] for w in new.wires}, {5})
        self.assertEqual({w.points[-1][1] for w in new.wires}, {-40})

    def test_chain_of_branches(self):
        """枝分かれの枝分かれも、順にたどって付いて動く。"""
        doc = document(resistor(0, 0), resistor(100, 0), wire((10, 0), (90, 0)), *(
            wire((20 * i, -20 * i + 20), (20 * i, -20 * i), (20 * i + 40, -20 * i)) for i in range(1, 4)
        ))  # fmt: skip
        new = self.move(doc, {1, 2}, 5, 5)
        self.assertEqual(self.points(new, 4)[0][1], 5)
        self.assertEqual(self.points(new, 5), self.points(doc, 5))

    def test_node_of_wire_ends(self):
        """端どうしでつながった配線は、離れない。"""
        doc = document(
            resistor(0, 0), resistor(60, 20), wire((10, 0), (30, 0)), wire((30, 0), (30, 20), (50, 20))
        )
        for ids in ({1}, {1, 3}):
            new = self.move(doc, ids, 0, 5)
            self.assertEqual(self.points(new, 3), ((10, 5), (20, 5), (20, 0), (30, 0)))
            self.assertEqual(self.points(new, 4), self.points(doc, 4))
        new = self.move(doc, {1, 3, 4}, 0, 5)
        self.assertEqual(self.points(new, 3), ((10, 5), (30, 5)))
        self.assertEqual(self.points(new, 4), ((30, 5), (30, 20), (50, 20)))
        new = self.move(doc, {3}, 0, 5)
        self.assertEqual(self.points(new, 4), ((30, 5), (30, 20), (50, 20)))

    def test_vanishing_wire(self):
        doc = document(resistor(0, 0), resistor(60, 0), wire((10, 0), (50, 0)), wire((30, 0), (30, 20)))
        change = moved(doc, {2}, shift(-40, 0), 5)
        self.assertEqual((change.gone, change.ids), ({3}, {2, 3, 4}))
        new = change.apply(doc)
        self.assertEqual([s.id for s in new.shapes], [1, 2, 4])
        self.assertEqual(self.points(new, 4)[0], (10, 0))  # 縮んだ先に付いたまま

    def test_goes_around_the_part(self):
        """端子の後ろへ回った配線は、部品を通り抜けないように引き直す。"""
        doc = document(RectShape((0, 0), 20, 20), RectShape((60, 0), 20, 20), wire((20, 10), (60, 10)))
        new = self.move(doc, {2}, -100, 60)
        path = self.points(new, 3)
        self.assertEqual((path[0], path[-1]), ((20, 10), (-40, 70)))
        self.assertEqual((heading(*path[:2]), heading(path[-1], path[-2])), (RIGHT, LEFT))

    def test_deliberate_path_is_kept(self):
        """わざと部品の中を通した配線は、ほかの端が動いても引き直さない。"""
        doc = document(resistor(0, 0), wire((10, 0), (5, 0), (5, 30), (50, 30)), resistor(60, 30))
        new = self.move(doc, {3}, 0, 10)
        self.assertEqual(self.points(new, 2), ((10, 0), (5, 0), (5, 40), (50, 40)))

    def test_box_sides(self):
        """箱の辺の、どの位置につないだ配線も付いて動く。"""
        doc = document(RectShape((0, 0), 40, 30), wire((40, 5), (80, 5)), wire((40, 25), (80, 25)))
        new = self.move(doc, {1}, -10, 3)
        self.assertEqual((self.points(new, 2)[0], self.points(new, 3)[0]), ((30, 8), (30, 28)))
        wide = reshaped(doc, doc.get(1).with_measure(0, 50)).apply(doc)
        self.assertEqual((self.points(wide, 2)[0], self.points(wide, 3)[0]), ((50, 5), (50, 25)))
        self.assertEqual(self.points(reshaped(doc, doc.get(1).with_measure(1, 40)).apply(doc), 2)[0], (40, 5))

    def test_middle_of_a_side_stays_the_middle(self):
        doc = document(RectShape((0, 0), 40, 30), wire((40, 15), (80, 15)))
        new = reshaped(doc, doc.get(1).with_measure(1, 50), 5).apply(doc)
        self.assertEqual(self.points(new, 2)[0], (40, 25))

    def test_turning_a_part(self):
        doc = document(resistor(0, 0), wire((10, 0), (40, 0)), wire((-10, 0), (-40, 0)))
        turned = moved(doc, {1}, Motion.about((0, 0), math.pi / 2), 5).apply(doc)
        self.assertEqual((self.points(turned, 2)[0], self.points(turned, 3)[0]), ((0, 10), (0, -10)))
        self.assertEqual((self.points(turned, 2)[-1], self.points(turned, 3)[-1]), ((40, 0), (-40, 0)))
        by_field = reshaped(doc, doc.get(1).with_measure(2, 90), 5).apply(doc)
        self.assertEqual(by_field.shapes, turned.shapes)

    def test_turning_wires_and_parts(self):
        doc = document(resistor(0, 0), resistor(60, 0), wire((10, 0), (50, 0)), resistor(120, 0),
                       wire((70, 0), (110, 0)))  # fmt: skip
        new = moved(doc, {1, 2, 3, 5}, Motion.about((30, 0), math.pi / 2), 5).apply(doc)
        self.assertEqual(self.points(new, 3), ((30, -20), (30, 20)))
        self.assertEqual((self.points(new, 5)[0], self.points(new, 5)[-1]), ((30, 40), (110, 0)))
        slanted = moved(doc, {1, 3}, Motion.about((0, 0), 1), 5).apply(doc)
        self.assertIsInstance(slanted.get(3), LineShape)

    def test_dragging_the_end_of_a_wire(self):
        doc = document(wire((0, 0), (40, 0)), wire((40, 0), (40, 20)), wire((20, 0), (20, 20)))
        new = reshaped(doc, doc.get(1).with_grip(1, (40, 10)), 5).apply(doc)
        self.assertEqual(self.points(new, 2), self.points(doc, 2))  # 端どうしは離れる
        self.assertTrue(touches(new.get(1), self.points(new, 3)[0]))

    def test_notes_on_a_rerouted_wire(self):
        """引き直した配線の角に付けた寸法と、線の途中に添えた文字も付いて動く。"""
        doc = document(
            resistor(0, 0), wire((10, 0), (30, 0), (30, 40)), LinearDim((30, 0), (30, 40), (45, 20))
        )
        self.assertEqual(self.move(doc, {1}, 0, 5).get(3).p0, (30, 5))
        step = wire((40, 10), (70, 10), (70, 50), (100, 50))
        label = TextShape((70, 30), "a")
        doc = document(RectShape((0, 0), 40, 20), RectShape((100, 40), 40, 20), step, label)
        new = self.move(doc, {2}, 270, -35)
        self.assertEqual(self.points(new, 3)[1:3], ((70, 10), (70, 15)))
        self.assertEqual(new.get(4).at, (70, 12.5))

    def test_notes_and_texts_follow_too(self):
        doc = document(RectShape((0, 0), 40, 20), TextShape((20, 10), "開始", align="center"),
                       wire((40, 10), (80, 10)))  # fmt: skip
        new = self.move(doc, {1}, 0, 10)
        self.assertEqual((new.get(2).at, self.points(new, 3)[0]), ((20, 20), (40, 20)))
        self.assertEqual(moved(doc, {2}, shift(1, 0)).ids, {2})

    def test_random_circuits(self):
        """部品をどう動かしても、つながっていた端は、つながったまま。"""
        count = 0
        for seed in range(60):
            rng = random.Random(seed)
            doc = Document()
            for _ in range(5):
                at = rng.randint(-6, 6) * 10, rng.randint(-6, 6) * 10
                turn = rng.randint(0, 3) * math.pi / 2
                doc = doc.add(SymbolShape(rng.choice(sorted(SYMBOLS)), at, turn, rng.random() < 0.5))
            doc = doc.add(RectShape((80, -20), 40, 40))
            for _ in range(7):
                spots = [port.point for s in doc.figures if isinstance(s, SymbolShape) for port in s.ports]
                spots += [c.point(0.5) for w in doc.wires for c in w.curves] + [(80, 0), (120, 10)]
                ends = rng.sample(spots, 2)
                ports = [port_at([s for s in doc.figures if touches(s, p)], p) for p in ends]
                path = route(*ports, 5, 5)
                if len(path) > 1:
                    doc = doc.add(WireShape(tuple(path)))
            for _ in range(6):
                ids = set(rng.sample(range(1, 7), rng.randint(1, 2)))
                if rng.random() < 0.3:
                    ids |= {rng.choice(doc.wires).id}
                if rng.random() < 0.3:
                    at = doc.get(min(ids)).pivot
                    motion = Motion.about(at, rng.randint(1, 3) * math.pi / 2, rng.random() < 0.5)
                else:
                    motion = shift(rng.randint(-8, 8) * 5, rng.randint(-8, 8) * 5)
                change = moved(doc, ids, motion, 5)
                new = change.apply(doc)
                for w in doc.wires:
                    if w.id in change.gone:
                        continue
                    for k in (0, 1):
                        parts = [i for i in doc.wire_contacts[w.id][k] if i not in doc.wire_contacts]
                        stay = [i for i in parts if i not in ids]
                        if parts and (not stay or w.id not in ids):
                            count += 1
                            p = new.get(w.id).ends[k]
                            self.assertTrue(any(touches(new.get(i), p) for i in parts), (seed, w.id, k))
                doc = new
        self.assertGreater(count, 2000)


class JunctionTest(unittest.TestCase):
    def spots(self, *shapes):
        return sorted(p for p, _ in document(*shapes).junctions)

    def test_branch(self):
        self.assertEqual(self.spots(wire((0, 0), (40, 0)), wire((20, 0), (20, 20))), [(20, 0)])
        self.assertEqual(self.spots(wire((0, 0), (40, 0)), wire((20, -20), (20, 20))), [])  # 交差
        self.assertEqual(self.spots(wire((0, 0), (40, 0)), wire((40, 0), (40, 20))), [])  # 角

    def test_corner_of_another_wire(self):
        self.assertEqual(self.spots(wire((0, 0), (40, 0), (40, 20)), wire((40, 0), (60, 0))), [(40, 0)])

    def test_terminals(self):
        r = resistor(0, 0)
        self.assertEqual(self.spots(r, wire((10, 0), (40, 0))), [])
        self.assertEqual(self.spots(r, wire((10, 0), (40, 0)), wire((10, 0), (10, 20))), [(10, 0)])
        self.assertEqual(self.spots(r, resistor(20, 0), wire((10, 0), (10, 20))), [(10, 0)])
        self.assertEqual(self.spots(r, wire((10, -20), (10, 20))), [(10, 0)])

    def test_arrows_do_not_make_a_dot(self):
        flow = wire((20, 0), (20, 20), style=Style(start="arrow"))
        self.assertEqual(self.spots(wire((0, 0), (40, 0)), flow), [])
        self.assertEqual(self.spots(wire((0, 0), (20, 0)), wire((20, 0), (40, 0)), flow), [])

    def test_color(self):
        red = Style(stroke="#ff0000")
        doc = document(wire((0, 0), (40, 0), style=red), wire((20, 0), (20, 20), style=red))
        self.assertEqual(doc.junctions, [((20, 0), "#ff0000")])

    def test_other_shapes_are_ignored(self):
        self.assertEqual(self.spots(LineShape((0, 0), (40, 0)), LineShape((20, 0), (20, 20))), [])
        self.assertEqual(self.spots(RectShape((0, 0), 40, 40), wire((20, 0), (20, -20))), [])


class CellsTest(unittest.TestCase):
    def test_finds_every_contact(self):
        """升目で探しても、すべての図形を調べた結果と変わらない。"""
        rng = random.Random(3)
        doc = document(RectShape((-1000, -1000), 2000, 2000), wire((-1000, 510), (-500, 510)))
        for _ in range(60):
            p = rng.randint(-40, 40) * 25, rng.randint(-40, 40) * 25
            doc = doc.add(resistor(*p) if rng.random() < 0.5 else wire(p, (p[0] + 1000, p[1])))
            doc = doc.add(wire(p, (p[0], p[1] - 50)))
        for w in doc.wires:
            for p, found in zip(w.ends, doc.wire_contacts[w.id]):
                expected = {s.id for s in doc.figures if s is not w and touches(s, p)}
                self.assertEqual(set(found), expected)
        self.assertEqual(doc.wire_contacts[2], ([1], []))


if __name__ == "__main__":
    unittest.main()
