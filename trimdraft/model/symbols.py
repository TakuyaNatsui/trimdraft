"""電気回路の記号。

形は、中心を原点とする大きさ20 mm前後の座標で定義する。端子は5 mmの倍数の位置に置き、
5 mmの格子の上で配線とつながるようにする。
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, replace
from functools import cached_property

from ..geometry import (
    ANY,
    Arc,
    BBox,
    Chain,
    Curve,
    Line,
    Motion,
    Point,
    Port,
    bbox_of,
    heading,
    opposite,
)
from ..geometry.route import DOWN, LEFT, RIGHT, UP
from .notes import TEXT, Marks, Text, is_plain
from .shapes import (
    LIMIT,
    SHAPE_TYPES,
    Shape,
    ShapeError,
    _number,
    _point,
    _replaced,
    _shift,
    _spun,
    shape_from_chain,
)
from .style import Arrowhead, Style
from .texts import TextShape

MAX_LABEL = 100
LABEL_GAP = 1.5  # 記号と名前のすき間
PIN_TEXT = 2.5  # 端子の名前の高さ
PIN_GAP = 1.0  # 箱の辺と、端子の名前のすき間
BAR = 0.3  # 名前の上端から、否定を表す線までの高さ。文字の高さとの比


@dataclass(frozen=True)
class Pin:
    """記号の中に書く端子の名前。記号を回しても、文字は起きたままにする。"""

    text: str
    at: Point
    inward: Point = (0.0, 0.0)  # atから文字を寄せる向き。(0, 0)なら、atが文字の中心
    inverted: bool = False  # 上に、否定を表す線を引く


@dataclass(frozen=True)
class Symbol:
    title: str
    prefix: str  # 名前の頭文字。R1、R2…と番号を付ける
    terminals: tuple[tuple[Point, Point], ...]  # (位置, 線が出る向き)
    lines: tuple[Chain, ...]
    solids: tuple[Chain, ...] = ()  # 塗りつぶす部分
    letter: str = ""  # 中央に書く文字
    pins: tuple[Pin, ...] = ()
    badge: str = ""  # 一覧のアイコンにだけ書く文字


# --- 記号の形 ---------------------------------------------------------------


def _line(*points: Point) -> Chain:
    return Chain(tuple(Line(p, q) for p, q in zip(points, points[1:])))


def _polygon(*points: Point) -> Chain:
    return Chain(tuple(Line(p, q) for p, q in zip(points, (*points[1:], points[0]))), True)


def _box(x: float, y: float) -> Chain:
    return _polygon((-x, -y), (x, -y), (x, y), (-x, y))


def _circle(radius: float, center: Point = (0.0, 0.0)) -> Chain:
    return Chain((Arc(center, radius, 0.0, math.tau),), True)


def _tip(p: Point, q: Point, size: float = 2.0) -> Chain:
    """pからqへ向かう矢印の、先の三角。"""
    n = math.dist(p, q)
    ux, uy = (q[0] - p[0]) / n * size, (q[1] - p[1]) / n * size
    x, y = q[0] - ux, q[1] - uy
    return _polygon(q, (x - uy * 0.35, y + ux * 0.35), (x + uy * 0.35, y - ux * 0.35))


def _bumps(p: Point, q: Point, count: int) -> list[Curve]:
    """pからqへ並ぶ、コイルの半円。進む向きの左側にふくらむ。"""
    dx, dy = (q[0] - p[0]) / count, (q[1] - p[1]) / count
    start = math.atan2(-dy, -dx)
    return [
        Arc((p[0] + dx * (i + 0.5), p[1] + dy * (i + 0.5)), math.hypot(dx, dy) / 2, start, -math.pi)
        for i in range(count)
    ]


def _leads(x: float) -> tuple[Chain, Chain]:
    """左右の端子から、本体の端までの線。"""
    return _line((-10, 0), (-x, 0)), _line((x, 0), (10, 0))


_SIDES = (((-10.0, 0.0), LEFT), ((10.0, 0.0), RIGHT))
_THROUGH = _line((-10, 0), (10, 0))
_DIODE = (_THROUGH, _polygon((-2.5, 3), (-2.5, -3), (2.5, 0)), _line((2.5, -3), (2.5, 3)))
_RAYS = (((0.0, 4.0), (3.0, 7.0)), ((3.0, 3.5), (6.0, 6.5)))  # LEDの光
_SLANT = (-5.0, -5.0), (5.0, 5.0)
_THREE = (((-10.0, 0.0), LEFT), ((5.0, 10.0), UP), ((5.0, -10.0), DOWN))
_EMITTER = (-2.0, -1.5), (5.0, -6.0)
_TRANSISTOR = (
    _circle(7.5, (1.0, 0.0)),
    _line((-10, 0), (-2, 0)),
    _line((-2, -4), (-2, 4)),
    _line((-2, 1.5), (5, 6), (5, 10)),
    _line((-2, -1.5), (5, -6), (5, -10)),
)


_LIGHT = ((-11.0, 5.0), (-7.5, 1.5)), ((-9.5, 8.0), (-6.0, 4.5))  # 受ける光
_MOSFET = (
    _circle(7.5, (1.0, 0.0)),
    _line((-10, 0), (-3.5, 0)), _line((-3.5, -3.5), (-3.5, 3.5)),
    *(_line((-2, y - 1), (-2, y + 1)) for y in (-3, 0, 3)),
    _line((-2, 3), (5, 3), (5, 10)), _line((-2, 0), (5, 0), (5, -3)),
    _line((-2, -3), (5, -3), (5, -10)),
)  # fmt: skip


def _on(p: Point, q: Point, t: float) -> Point:
    return p[0] + (q[0] - p[0]) * t, p[1] + (q[1] - p[1]) * t


def _inward(ray: tuple[Point, Point]) -> tuple[Point, Point]:
    return ray[1], ray[0]


def _bridge_arm(p: Point, q: Point) -> tuple[Chain, ...]:
    """pからqへ電流を流す、整流器の1辺。"""
    n = math.dist(p, q)
    m = Motion(complex(q[0] - p[0], q[1] - p[1]) / n, complex(*_on(p, q, 0.5)), False)
    return (
        _line(p, q),
        _polygon(m((-1.4, 1.6)), m((-1.4, -1.6)), m((1.4, 0))),
        _line(m((1.4, 1.6)), m((1.4, -1.6))),
    )


def _gate(title: str, body: tuple[Chain, ...], back: float, invert: bool = False) -> Symbol:
    """2入力の論理回路。backは、入力の線が届く位置。"""
    return Symbol(
        title, "U", (((-10, 5), LEFT), ((-10, -5), LEFT), ((10, 0), RIGHT)),
        (
            *body, _line((-10, 5), (back, 5)), _line((-10, -5), (back, -5)),
            *((_circle(1, (7, 0)),) if invert else ()), _line((8 if invert else 6, 0), (10, 0)),
        ),
    )  # fmt: skip


_AND = (
    Chain((
        Line((-1, 7), (-6, 7)), Line((-6, 7), (-6, -7)), Line((-6, -7), (-1, -7)),
        Arc((-1, 0), 7, -math.pi / 2, math.pi),
    ), True),
)  # fmt: skip
_BACK = 13.25  # OR回路の、入力側のへこみの半径。中央で2へこむ
_BACK_HALF = math.asin(7 / _BACK)
_NOSE = 113 / 14  # OR回路の、出力側の丸みの半径。上下の辺になめらかにつながる
_NOSE_TILT = math.atan2(_NOSE - 7, 8)
_OR = (
    Chain((
        Arc((-4 - _BACK, 0), _BACK, _BACK_HALF, -2 * _BACK_HALF),
        Line((-6, -7), (-2, -7)),
        Arc((-2, _NOSE - 7), _NOSE, -math.pi / 2, math.pi / 2 - _NOSE_TILT),
        Arc((-2, 7 - _NOSE), _NOSE, _NOSE_TILT, math.pi / 2 - _NOSE_TILT),
        Line((-2, 7), (-6, 7)),
    ), True),
)  # fmt: skip
_OR_BACK = -4 - _BACK + math.sqrt(_BACK**2 - 25)
_XOR = (*_OR, Chain((Arc((-6 - _BACK, 0), _BACK, -_BACK_HALF, 2 * _BACK_HALF),)))
_AMPLIFIER = _line((-10, 0), (-5, 0)), _polygon((-5, 5), (-5, -5), (5, 0))
_BUTTON = (
    *(_circle(0.8, (x, 0)) for x in (-4, 4)), _line((-10, 0), (-4.8, 0)), _line((4.8, 0), (10, 0)),
    _line((-2, 6), (2, 6)),
)  # fmt: skip
_COUPLED = (2.5, -0.8), (5.0, -3.0)  # フォトカプラの、受ける側のエミッタ


def _meter(title: str, prefix: str, letter: str) -> Symbol:
    return Symbol(title, prefix, _SIDES, (*_leads(5), _circle(5)), letter=letter)


def _flip_flop(title: str, badge: str, inputs: dict[float, str]) -> Symbol:
    """フリップフロップ。inputsは、入力の端子の高さと名前。"""
    marks, pins = [], [Pin("Q", (7 - PIN_GAP, 5), LEFT), Pin("Q", (7 - PIN_GAP, -5), LEFT, True)]
    for y, name in inputs.items():
        clock = name == "CK"
        if clock:
            marks.append(_line((-7, y + 1.3), (-4.8, y), (-7, y - 1.3)))
        pins.append(Pin(name, ((-4.3 if clock else PIN_GAP - 7), y), RIGHT))
    return Symbol(
        title, "U", (*(((-10, y), LEFT) for y in inputs), ((10, 5), RIGHT), ((10, -5), RIGHT)),
        (
            _box(7, 9), *(_line((-10, y), (-7, y)) for y in inputs),
            *(_line((7, y), (10, y)) for y in (5, -5)), *marks,
        ),
        pins=tuple(pins), badge=badge,
    )  # fmt: skip


def _connector(count: int) -> Symbol:
    """端子が片側に5 mm間隔で並ぶコネクタ。1番が上。"""
    ys = [5 * (count // 2 - i) for i in range(count)]
    top, bottom = ys[0] + 3, ys[-1] - 3
    return Symbol(
        f"コネクタ ({count}ピン)", "CN", tuple(((-10, y), LEFT) for y in ys),
        (
            _polygon((-4, bottom), (4, bottom), (4, top), (-4, top)),
            *(_line((-10, y), (-4, y)) for y in ys),
        ),
        pins=tuple(Pin(str(i), (0, y)) for i, y in enumerate(ys, 1)), badge=str(count),
    )  # fmt: skip


SYMBOLS: dict[str, Symbol] = {
    "resistor": Symbol("抵抗", "R", _SIDES, (*_leads(5), _box(5, 1.8))),
    "variable_resistor": Symbol(
        "可変抵抗", "VR", _SIDES, (*_leads(5), _box(5, 1.8), _line(*_SLANT)), (_tip(*_SLANT),)
    ),
    "capacitor": Symbol(
        "コンデンサ", "C", _SIDES, (*_leads(1), _line((-1, -4), (-1, 4)), _line((1, -4), (1, 4)))
    ),
    "electrolytic": Symbol(
        "電解コンデンサ", "C", _SIDES,
        (
            *_leads(1), _line((-1, -4), (-1, 4)), _line((1, -4), (1, 4)),
            _line((-5, 2.5), (-2.5, 2.5)), _line((-3.75, 1.25), (-3.75, 3.75)),
        ),
    ),
    "coil": Symbol(
        "コイル", "L", _SIDES,
        (Chain((Line((-10, 0), (-6, 0)), *_bumps((-6, 0), (6, 0), 4), Line((6, 0), (10, 0)))),),
    ),
    "transformer": Symbol(
        "変圧器", "T",
        (((-10, 5), LEFT), ((-10, -5), LEFT), ((10, 5), RIGHT), ((10, -5), RIGHT)),
        (
            Chain((
                Line((-10, 5), (-3.5, 5)), *_bumps((-3.5, 5), (-3.5, -5), 4),
                Line((-3.5, -5), (-10, -5)),
            )),
            Chain((
                Line((10, -5), (3.5, -5)), *_bumps((3.5, -5), (3.5, 5), 4),
                Line((3.5, 5), (10, 5)),
            )),
            _line((-0.75, -5), (-0.75, 5)), _line((0.75, -5), (0.75, 5)),
        ),
    ),
    "diode": Symbol("ダイオード", "D", _SIDES, _DIODE),
    "led": Symbol(
        "発光ダイオード (LED)", "D", _SIDES,
        (*_DIODE, *(_line(*ray) for ray in _RAYS)), tuple(_tip(*ray, 1.6) for ray in _RAYS),
    ),
    "npn": Symbol(
        "トランジスタ (NPN)", "Q", _THREE, _TRANSISTOR, (_tip(_EMITTER[0], _on(*_EMITTER, 0.75)),)
    ),
    "pnp": Symbol(
        "トランジスタ (PNP)", "Q", _THREE, _TRANSISTOR, (_tip(_EMITTER[1], _on(*_EMITTER, 0.15)),)
    ),
    "nmos": Symbol(
        "MOSFET (Nチャネル)", "Q", _THREE,
        _MOSFET,
        (_tip((5, 0), (-2, 0)),),
    ),
    "pmos": Symbol(
        "MOSFET (Pチャネル)", "Q", _THREE, _MOSFET, (_tip((-2, 0), (3, 0)),)
    ),
    "opamp": Symbol(
        "オペアンプ", "U", (((-10, 5), LEFT), ((-10, -5), LEFT), ((10, 0), RIGHT)),
        (
            _polygon((-6, 9), (-6, -9), (8, 0)),
            _line((-10, 5), (-6, 5)), _line((-10, -5), (-6, -5)), _line((8, 0), (10, 0)),
            _line((-5, 4.5), (-3, 4.5)), _line((-5, -4.5), (-3, -4.5)), _line((-4, -5.5), (-4, -3.5)),
        ),
    ),
    "battery": Symbol(
        "電池", "E", _SIDES, (*_leads(0.8), _line((-0.8, -4), (-0.8, 4)), _line((0.8, -2), (0.8, 2)))
    ),
    "ac_source": Symbol(
        "交流電源", "V", _SIDES,
        (
            *_leads(5), _circle(5),
            Chain((
                Arc((-1.5, 0.0), 1.5, math.pi, -math.pi), Arc((1.5, 0.0), 1.5, math.pi, math.pi)
            )),
        ),
    ),
    "ground": Symbol(
        "接地", "", (((0, 0), UP),),
        (
            _line((0, 0), (0, -3)), _line((-4, -3), (4, -3)),
            _line((-2.5, -4.5), (2.5, -4.5)), _line((-1, -6), (1, -6)),
        ),
    ),
    "switch": Symbol("スイッチ", "S", _SIDES, (*_leads(4), _line((-4, 0), (3.5, 4)))),
    "fuse": Symbol("ヒューズ", "F", _SIDES, (_THROUGH, _box(5, 1.8))),
    "lamp": Symbol(
        "ランプ", "PL", _SIDES,
        (*_leads(5), _circle(5), *(
            _line(_on((0, 0), p, -1), p)
            for p in ((5 * math.sqrt(0.5), 5 * math.sqrt(0.5)), (5 * math.sqrt(0.5), -5 * math.sqrt(0.5)))
        )),
    ),
    "motor": _meter("モーター", "M", "M"),
    "ammeter": _meter("電流計", "A", "A"),
    "voltmeter": _meter("電圧計", "V", "V"),
    "potentiometer": Symbol(
        "ポテンショメータ", "VR", (*_SIDES, ((0, 5), UP)),
        (*_leads(5), _box(5, 1.8), _line((0, 5), (0, 1.8))), (_tip((0, 5), (0, 1.8)),),
    ),
    "thermistor": Symbol(
        "サーミスタ", "TH", _SIDES, (*_leads(5), _box(5, 1.8), _line((-7, -4), (-4.5, -4), (4.5, 4)))
    ),
    "core_coil": Symbol(
        "コイル (鉄心入り)", "L", _SIDES,
        (
            Chain((Line((-10, 0), (-6, 0)), *_bumps((-6, 0), (6, 0), 4), Line((6, 0), (10, 0)))),
            _line((-6, 2.5), (6, 2.5)), _line((-6, 3.5), (6, 3.5)),
        ),
    ),
    "crystal": Symbol(
        "水晶振動子", "X", _SIDES,
        (*_leads(2.5), _box(1.2, 4), _line((-2.5, -3), (-2.5, 3)), _line((2.5, -3), (2.5, 3))),
    ),
    "zener": Symbol(
        "ツェナーダイオード", "D", _SIDES, (*_DIODE[:2], _line((1.2, -3), (2.5, -3), (2.5, 3), (3.8, 3)))
    ),
    "schottky": Symbol(
        "ショットキーバリアダイオード", "D", _SIDES,
        (*_DIODE[:2], _line((1.2, -2), (1.2, -3), (2.5, -3), (2.5, 3), (3.8, 3), (3.8, 2))),
    ),
    "photodiode": Symbol(
        "フォトダイオード", "D", _SIDES,
        (*_DIODE, *(_line(*ray) for ray in _RAYS)), tuple(_tip(*_inward(ray), 1.6) for ray in _RAYS),
    ),
    "bridge": Symbol(
        "ブリッジ整流器", "D", (*_SIDES, ((0, 10), UP), ((0, -10), DOWN)),
        (
            *_leads(7), _line((0, 7), (0, 10)), _line((0, -7), (0, -10)),
            *(
                chain
                for p, q in (((-7, 0), (0, 7)), ((7, 0), (0, 7)), ((0, -7), (-7, 0)), ((0, -7), (7, 0)))
                for chain in _bridge_arm(p, q)
            ),
        ),
    ),
    "thyristor": Symbol(
        "サイリスタ", "Q", (*_SIDES, ((5, -5), DOWN)), (*_DIODE, _line((2.5, 0), (5, -2.5), (5, -5)))
    ),
    "igbt": Symbol(
        "IGBT", "Q", _THREE,
        (_TRANSISTOR[0], _line((-10, 0), (-3.5, 0)), _line((-3.5, -3.5), (-3.5, 3.5)), *_TRANSISTOR[2:]),
        (_tip(_EMITTER[0], _on(*_EMITTER, 0.75)),),
    ),
    "phototransistor": Symbol(
        "フォトトランジスタ", "Q", _THREE[1:],
        (_TRANSISTOR[0], *_TRANSISTOR[2:], *(_line(*ray) for ray in _LIGHT)),
        (_tip(_EMITTER[0], _on(*_EMITTER, 0.75)), *(_tip(*ray, 1.6) for ray in _LIGHT)),
    ),
    "photocoupler": Symbol(
        "フォトカプラ", "U",
        (((-10, 5), LEFT), ((-10, -5), LEFT), ((10, 5), RIGHT), ((10, -5), RIGHT)),
        (
            _box(7, 7), _line((-10, 5), (-3.5, 5), (-3.5, -5), (-10, -5)),
            _polygon((-5, 1.3), (-2, 1.3), (-3.5, -1.2)), _line((-5, -1.2), (-2, -1.2)),
            _line((-1.2, 0.9), (1.6, 0.9)), _line((-1.2, -0.7), (1.6, -0.7)),
            _line((2.5, -2.5), (2.5, 2.5)),
            _line((2.5, 0.8), (5, 3), (5, 5), (10, 5)), _line((2.5, -0.8), (5, -3), (5, -5), (10, -5)),
        ),
        (
            _tip((-1.2, 0.9), (1.6, 0.9), 1.2), _tip((-1.2, -0.7), (1.6, -0.7), 1.2),
            _tip(_COUPLED[0], _on(*_COUPLED, 0.9), 1.6),
        ),
    ),
    "regulator": Symbol(
        "三端子レギュレータ", "U", (*_SIDES, ((0, -5), DOWN)),
        (*_leads(7), _box(7, 5)), letter="REG",
    ),
    "dc_source": Symbol(
        "直流電源", "V", _SIDES,
        (
            *_leads(5), _circle(5), _line((-3.5, 0), (-1.5, 0)), _line((-2.5, -1), (-2.5, 1)),
            _line((1.5, 0), (3.5, 0)),
        ),
    ),
    "current_source": Symbol(
        "電流源", "I", _SIDES,
        (*_leads(5), _circle(5), _line((-3.5, 0), (3.5, 0))), (_tip((-3.5, 0), (3.5, 0)),),
    ),
    "supply": Symbol(
        "電源 (VCC)", "", (((0, 0), DOWN),), (_line((0, 0), (0, 5)), _line((-1.8, 2.5), (0, 5), (1.8, 2.5)))
    ),
    "signal_ground": Symbol(
        "信号用の接地", "", (((0, 0), UP),), (_line((0, 0), (0, -3)), _polygon((-3, -3), (3, -3), (0, -6.5)))
    ),
    "frame_ground": Symbol(
        "フレーム接地", "", (((0, 0), UP),),
        (
            _line((0, 0), (0, -3)), _line((-4, -3), (4, -3)),
            *(_line((x, -3), (x - 2, -6)) for x in (-4, 0, 4)),
        ),
    ),
    "buffer": Symbol("バッファ", "U", _SIDES, (*_AMPLIFIER, _line((5, 0), (10, 0)))),
    "not_gate": Symbol(
        "NOT (インバータ)", "U", _SIDES, (*_AMPLIFIER, _circle(1, (6, 0)), _line((7, 0), (10, 0)))
    ),
    "and_gate": _gate("AND", _AND, -6),
    "or_gate": _gate("OR", _OR, _OR_BACK),
    "xor_gate": _gate("XOR", _XOR, _OR_BACK - 2),
    "nand_gate": _gate("NAND", _AND, -6, True),
    "nor_gate": _gate("NOR", _OR, _OR_BACK, True),
    "xnor_gate": _gate("XNOR", _XOR, _OR_BACK - 2, True),
    "push_open": Symbol(
        "押しボタン (押すとつながる)", "S", _SIDES,
        (*_BUTTON, _line((-5, 2.5), (5, 2.5)), _line((0, 2.5), (0, 6))),
    ),
    "push_closed": Symbol(
        "押しボタン (押すと切れる)", "S", _SIDES,
        (*_BUTTON, _line((-5, -0.8), (5, -0.8)), _line((0, -0.8), (0, 6))),
    ),
    "changeover": Symbol(
        "切り替えスイッチ", "S", (((-10, 0), LEFT), ((10, 5), RIGHT), ((10, -5), RIGHT)),
        (_line((-10, 0), (-4, 0), (4, 5), (10, 5)), _line((4, -5), (10, -5))),
    ),
    "relay_coil": Symbol("リレーのコイル", "K", _SIDES, (*_leads(3), _box(3, 5))),
    "generator": _meter("発電機", "G", "G"),
    "speaker": Symbol(
        "スピーカー", "SP", (((-10, 5), LEFT), ((-10, -5), LEFT)),
        (
            _polygon((-2, 3), (-2, -3), (1, -3), (1, 3)), _line((1, 3), (5, 7), (5, -7), (1, -3)),
            _line((-10, 5), (-0.5, 5), (-0.5, 3)), _line((-10, -5), (-0.5, -5), (-0.5, -3)),
        ),
    ),
    "buzzer": Symbol(
        "ブザー", "BZ", (((-5, -5), DOWN), ((5, -5), DOWN)),
        (
            Chain((Arc((0, 0), 5, 0.0, math.pi), Line((-5, 0), (5, 0))), True),
            _line((-2.5, 0), (-2.5, -2.5), (-5, -2.5), (-5, -5)),
            _line((2.5, 0), (2.5, -2.5), (5, -2.5), (5, -5)),
        ),
    ),
    "antenna": Symbol(
        "アンテナ", "ANT", (((0, 0), DOWN),), (_line((0, 0), (0, 10)), _line((-4, 10), (0, 5), (4, 10)))
    ),
    "terminal": Symbol("端子", "", (((0, 0), RIGHT),), (_circle(1, (-1.0, 0.0)),)),
    "d_flip_flop": _flip_flop("Dフリップフロップ", "D", {5: "D", -5: "CK"}),
    "jk_flip_flop": _flip_flop("JKフリップフロップ", "JK", {5: "J", 0: "CK", -5: "K"}),
    "t_flip_flop": _flip_flop("Tフリップフロップ", "T", {5: "T", -5: "CK"}),
    "rs_flip_flop": _flip_flop("RSフリップフロップ", "RS", {5: "S", -5: "R"}),
    **{f"connector{n}": _connector(n) for n in (2, 3, 4, 6, 8)},
}  # fmt: skip


# --- 図面に置いた記号 ----------------------------------------------------------


@dataclass(frozen=True)
class SymbolShape(Shape):
    """図面に置いた記号。名前と値は、回しても読める向きで横に添える。"""

    kind = "symbol"
    is_outline = False

    name: str
    center: Point
    angle: float = 0.0
    flip: bool = False  # 回す前に左右を反転しているか
    scale: float = 1.0
    label: str = ""  # 名前。R1など
    value: str = ""  # 値。10 kΩなど

    def __post_init__(self) -> None:
        if self.name not in SYMBOLS:
            raise ShapeError(f"未対応の記号です: {self.name!r}")
        if not all(-LIMIT <= v <= LIMIT for v in (*self.center, self.angle)):
            raise ShapeError("座標または寸法が扱える範囲を超えています")
        if not 0.01 <= self.scale <= 1000:
            raise ShapeError("記号の倍率は0.01～1000にしてください")
        for text in (self.label, self.value):
            if len(text) > MAX_LABEL or not is_plain(text):
                raise ShapeError(f"記号の名前と値は、改行のない{MAX_LABEL}字以内にしてください")

    @property
    def symbol(self) -> Symbol:
        return SYMBOLS[self.name]

    @property
    def pivot(self):
        return self.center

    @cached_property
    def _placing(self) -> Motion:
        """定義の座標を、図面の座標に写す。"""
        turn = Motion.about((0.0, 0.0), self.angle, self.flip).turn
        return Motion(turn * self.scale, complex(*self.center), self.flip)

    def _placed(self, chains: Sequence[Chain]) -> tuple[Chain, ...]:
        m = self._placing
        return tuple(Chain(tuple(c.transformed(m) for c in o.curves), o.closed) for o in chains)

    @cached_property
    def chains(self):
        return self._placed(self.symbol.lines)

    @cached_property
    def solids(self) -> tuple[Chain, ...]:
        return self._placed(self.symbol.solids)

    @property
    def faces(self):
        return ()

    @cached_property
    def curves(self) -> tuple[Curve, ...]:
        return tuple(c for chain in (*self.chains, *self.solids) for c in chain.curves)

    @cached_property
    def frame(self) -> BBox:
        """名前と値を除いた範囲。"""
        boxes = [c.bbox for c in self.curves]
        return bbox_of([b[:2] for b in boxes] + [b[2:] for b in boxes])

    @cached_property
    def bbox(self):
        x0, y0, x1, y1 = self.frame
        return bbox_of([(x0, y0), (x1, y1), *(p for t in self.marks.texts for p in t.corners)])

    @cached_property
    def ports(self) -> tuple[Port, ...]:
        m = self._placing
        origin = m((0.0, 0.0))
        result = []
        for p, u in self.symbol.terminals:
            ahead = heading(origin, m(u))
            result.append(Port(m(p), ANY - {opposite(ahead)}, ahead))
        return tuple(result)

    @cached_property
    def snap_points(self):
        return tuple((port.point, "port") for port in self.ports)

    grips = ()

    @cached_property
    def marks(self) -> Marks:
        heads = tuple(Arrowhead(chain, True) for chain in self.solids)
        return Marks((*self.chains, *self.bars), heads, (*self._pin_texts, *self._texts()))

    @cached_property
    def _pin_texts(self) -> tuple[Text, ...]:
        m, h, result = self._placing, PIN_TEXT * self.scale, []
        origin = m((0.0, 0.0))
        # 上の辺から下げて書くときは、否定を表す線の分も空ける。隣の名前とも高さをそろえる
        room = (1 + BAR) * h if any(pin.inverted for pin in self.symbol.pins) else h
        for pin in self.symbol.pins:
            text = Text(pin.text, (0.0, 0.0), h)
            (x, y), u = m(pin.at), m(pin.inward)
            x += (u[0] - origin[0]) / self.scale * text.width / 2
            up = (u[1] - origin[1]) / self.scale
            y += up * h / 2 if up > 0 else up * (room - h / 2)
            result.append(replace(text, at=(x, y - h / 2)))
        return tuple(result)

    @cached_property
    def bars(self) -> tuple[Chain, ...]:
        """端子の名前の上に引く、否定を表す線。文字と同じく、記号を回しても回らない。"""
        result = []
        for pin, text in zip(self.symbol.pins, self._pin_texts):
            if pin.inverted:
                (x, y), half = text.at, text.width / 2
                y += (1 + BAR) * text.height
                result.append(_line((x - half, y), (x + half, y)))
        return tuple(result)

    def _texts(self) -> tuple[Text, ...]:
        """名前と値を、端子のない側に置く。"""
        k = self.scale
        h, gap = TEXT * k, LABEL_GAP * k
        x0, y0, x1, y1 = self.frame
        cx, cy = self.center
        used = {port.ahead for port in self.ports}
        result = []
        if self.symbol.letter:
            size = 1.2 * h
            result.append(Text(self.symbol.letter, (cx, cy - size / 2), size))
        if not used & {UP, DOWN}:
            above, below = (cx, y1 + gap), (cx, y0 - gap - h)
            spots = [(self.label, above), (self.value, below)]
            return (*result, *(Text(text, at, h) for text, at in spots if text))
        lines = [text for text in (self.label, self.value) if text]
        if {LEFT, RIGHT} <= {u for _, u in self.symbol.terminals} and len(used & {UP, DOWN}) == 1:
            # 左右に端子のある向きに置いたときは、上下の空いている側の中央に並べる
            if {LEFT, RIGHT} <= used:
                top = y0 - gap - h if UP in used else y1 + gap + (len(lines) - 1) * 1.6 * h
                return (*result, *(Text(t, (cx, top - 1.6 * h * i), h) for i, t in enumerate(lines)))
        x, align = (x0 - gap, "right") if RIGHT in used and LEFT not in used else (x1 + gap, "left")
        # 4方に端子があれば右上、そうでなければ横の真ん中に並べる
        top = y1 + gap + h if {LEFT, RIGHT} <= used else cy + (len(lines) - 1) * 0.8 * h + h / 2
        spots = [(text, (x, top - h - 1.6 * h * i)) for i, text in enumerate(lines)]
        return (*result, *(Text(text, at, h, align=align) for text, at in spots))

    def distance(self, p):
        return min(x.distance(p) for x in (*self.curves, *self.marks.texts))

    def covers(self, p):
        x0, y0, x1, y1 = self.frame
        return x0 <= p[0] <= x1 and y0 <= p[1] <= y1

    def with_style(self, style: Style) -> SymbolShape:
        return replace(self, style=replace(style.fit(False), start="none", end="none"))

    def moved(self, dx, dy):
        return replace(self, center=_shift(self.center, dx, dy))

    def transformed(self, m):
        angle, flip = _spun(self.angle, self.flip, m)
        return replace(self, center=m(self.center), angle=angle, flip=flip)

    @property
    def measures(self):
        return (
            ("名前", "", self.label),
            ("値", "", self.value),
            ("角度", "°", math.degrees(self.angle)),
            ("倍率", "倍", self.scale),
        )

    def with_measure(self, index, value):
        if index < 2:
            return replace(self, **{("label", "value")[index]: str(value).strip()})
        turn, scale = _replaced(self.measures, index, value)[2:]
        return replace(self, angle=math.radians(turn) if index == 2 else self.angle, scale=scale)

    def pieces(self, unit: float) -> list[Shape]:
        """1つずつの線と文字に分けたもの。unitは、用紙の1mmに当たる図面上の長さ。"""
        lines = [shape_from_chain(c).with_style(self.style) for c in (*self.chains, *self.bars)]
        solid = Style(stroke=None, fill=self.style.stroke)
        solids = [shape_from_chain(c).with_style(solid) for c in self.solids]
        texts = [
            TextShape((t.at[0], t.at[1] + t.height / 2), t.content, t.height / unit, align=t.align, unit=unit)
            for t in self.marks.texts
        ]
        return [*lines, *solids, *(t.with_style(self.style) for t in texts)]

    def describe(self):
        return "  ".join(text for text in (self.symbol.title, self.label, self.value) if text)

    @classmethod
    def from_dict(cls, data, id):
        texts = {key: data.get(key) for key in ("name", "label", "value")}
        flip = data.get("flip")
        if not all(isinstance(v, str) for v in texts.values()) or not isinstance(flip, bool):
            raise ShapeError("symbolのname、label、value、flipのいずれかが正しくありません")
        angle, scale = (_number(data.get(key), f"symbolの{key}") for key in ("angle", "scale"))
        center = _point(data.get("center"), "symbolのcenter")
        return cls(center=center, angle=angle, flip=flip, scale=scale, id=id, **texts)


SHAPE_TYPES[SymbolShape.kind] = SymbolShape
