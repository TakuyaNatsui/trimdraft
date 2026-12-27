"""「図形」ボタンと「記号」ボタンで開く一覧の内容。"""

from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from ..geometry import Chain, Line, Motion, Point, bbox_of
from ..model import SYMBOLS, PresetShape

ICON = 28.0  # 一覧のアイコンの大きさ
ICON_BODY = 22.0


@dataclass(frozen=True)
class Item:
    label: str
    preset: str
    quarters: int = 0  # 反時計回りに90°回す回数
    flip: bool = False
    adjust: tuple[float, ...] | None = None
    ratio: float = 1.4  # アイコンの縦横比（幅/高さ）
    directed: bool = False  # aからbへ向かうように、描いた方向で向きを変えるか。元の形は左上から右下へ向かう

    def shape(self, a: Point, b: Point) -> PresetShape:
        """aとbを対角とする範囲に描いた図形。"""
        w, h = abs(b[0] - a[0]), abs(b[1] - a[1])
        if self.quarters % 2:
            w, h = h, w
        center = (a[0] + b[0]) / 2, (a[1] + b[1]) / 2
        angle, flip = math.remainder(self.quarters * math.pi / 2, math.tau), self.flip
        if self.directed:  # 上下の反転は、左右を反転して180°回すのと同じ
            up = b[1] > a[1]
            angle, flip = math.pi if up else 0.0, (b[0] < a[0]) ^ up
        return PresetShape(self.preset, center, w, h, angle, flip, self.adjust)


@dataclass(frozen=True)
class LineItem:
    """一覧から選べる、線を描くツール。"""

    label: str
    tool: str
    icon: str


_LINES: dict[str, Item | LineItem] = {
    "line": LineItem("直線 (L)", "line", "M4 23 24 5"),
    "arrow_line": LineItem("矢印 (W)", "arrow", "M4 23 24 5M24 5l-8 2.5M24 5l-3 7.8"),
    "double_arrow_line": LineItem(
        "両矢印", "double_arrow", "M4 23 24 5M24 5l-8 2.5M24 5l-3 7.8M4 23l8-2.5M4 23l3-7.8"
    ),
    "arc_line": LineItem("円弧 (A)", "arc", "M4 22A18 18 0 0 1 24 8"),
    "center_arc_line": LineItem(
        "中心から描く円弧 (Shift+A)", "center_arc", "M24 20A16 16 0 0 0 8 4M6.500 20h3M8 18.500v3"
    ),
    "quarter_ellipse": Item("1/4楕円", "quarter_ellipse", directed=True),
    "sine": Item("サインカーブ（1周期）", "sine", ratio=1.6),
    "polyline": LineItem("折れ線・多角形 (P)", "polyline", "M4 21 11 7l6 11 7-11"),
    "curve": LineItem("点を通る曲線 (S)", "curve", "M4 20C10 2 17 28 24 8"),
    "bezier": LineItem(
        "ベジェ曲線 (Shift+S)",
        "bezier",
        "M4 23C4 12 12 7 21 7M9 7H21M21 5.500h3v3h-3zM6 7a1.500 1.500 0 1 0 3 0 1.500 1.500 0 1 0-3 0",
    ),
}

GROUPS: list[tuple[str, dict[str, Item | LineItem]]] = [
    ("線", _LINES),
    (
        "基本図形",
        {
            "round_rect": Item("角丸四角形", "round_rect"),
            "ellipse": Item("楕円", "ellipse"),
            "triangle": Item("三角形", "triangle", ratio=1.15),
            "right_triangle": Item("直角三角形", "right_triangle", ratio=1.15),
            "diamond": Item("ひし形", "diamond"),
            "parallelogram": Item("平行四辺形", "parallelogram"),
            "trapezoid": Item("台形", "trapezoid"),
            "pentagon": Item("五角形", "pentagon", ratio=1.05),
            "hexagon": Item("六角形", "hexagon", ratio=1.15),
            "octagon": Item("八角形", "octagon", ratio=1),
            "cross": Item("十字形", "cross", ratio=1),
            "l_shape": Item("L字形", "l_shape", ratio=1),
            "donut": Item("ドーナツ", "donut", ratio=1),
            "pie": Item("扇形", "pie", ratio=1),
            "arch": Item("アーチ", "arch", ratio=1.8),
            "cylinder": Item("円柱", "cylinder", ratio=0.8),
            "cube": Item("直方体", "cube", ratio=1.1),
            "note": Item("メモ", "note", ratio=1),
            "heart": Item("ハート", "heart", ratio=1.05),
            "cloud": Item("雲", "cloud", ratio=1.5),
            "moon": Item("月", "moon", ratio=0.5),
            "lightning": Item("稲妻", "lightning", ratio=1),
            "left_brace": Item("左中かっこ", "brace", ratio=0.35),
            "right_brace": Item("右中かっこ", "brace", flip=True, ratio=0.35),
            "left_bracket": Item("左大かっこ", "bracket", ratio=0.3),
            "right_bracket": Item("右大かっこ", "bracket", flip=True, ratio=0.3),
        },
    ),
    (
        "ブロック矢印",
        {
            "right_arrow": Item("右矢印", "arrow"),
            "left_arrow": Item("左矢印", "arrow", flip=True),
            "up_arrow": Item("上矢印", "arrow", 1, ratio=0.7),
            "down_arrow": Item("下矢印", "arrow", 3, ratio=0.7),
            "left_right_arrow": Item("左右矢印", "double_arrow", ratio=1.7),
            "up_down_arrow": Item("上下矢印", "double_arrow", 1, ratio=0.6),
            "bent_arrow": Item("曲がる矢印", "bent_arrow", ratio=1.1),
            "home_plate": Item("ホームベース", "home_plate"),
            "chevron": Item("山形", "chevron"),
        },
    ),
    (
        "フローチャート",
        {
            "process": Item("処理", "rect"),
            "decision": Item("判断", "diamond"),
            "terminator": Item("端子（開始・終了）", "round_rect", adjust=(0.5,), ratio=2),
            "data": Item("データ", "parallelogram"),
            "document": Item("書類", "document"),
            "subroutine": Item("定義済み処理", "subroutine"),
            "manual_input": Item("手操作入力", "manual_input"),
            "preparation": Item("準備", "hexagon", ratio=1.6),
            "database": Item("データベース", "cylinder", ratio=0.8),
        },
    ),
    (
        "星と波",
        {
            "star4": Item("星 4", "star4", ratio=1),
            "star5": Item("星 5", "star5", ratio=1.05),
            "star6": Item("星 6", "star6", ratio=0.9),
            "star8": Item("星 8", "star8", ratio=1),
            "star12": Item("星 12", "star12", ratio=1),
            "burst": Item("爆発", "burst", ratio=1.1),
            "wave": Item("波", "wave"),
        },
    ),
    (
        "吹き出し",
        {
            "callout": Item("四角の吹き出し", "callout"),
            "round_callout": Item("角丸の吹き出し", "round_callout"),
            "ellipse_callout": Item("円形の吹き出し", "ellipse_callout"),
        },
    ),
]

ITEMS: dict[str, Item] = {
    key: item for _, group in GROUPS for key, item in group.items() if isinstance(item, Item)
}


def catalog() -> list[dict[str, Any]]:
    """画面へ送る一覧。アイコンも図形の定義から作る。"""
    result = []
    for title, group in GROUPS:
        items = []
        for key, item in group.items():
            if isinstance(item, Item):
                entry = {"tool": "shape", "item": key, **_icon(item)}
            else:
                entry = {"tool": item.tool, "face": "", "lines": item.icon}
            items.append({"label": item.label, **entry})
        result.append({"title": title, "items": items})
    return result


SYMBOL_GROUPS: list[tuple[str, tuple[str, ...]]] = [
    (
        "抵抗・コンデンサ・コイル",
        (
            "resistor",
            "variable_resistor",
            "potentiometer",
            "thermistor",
            "capacitor",
            "electrolytic",
            "coil",
            "core_coil",
            "transformer",
            "crystal",
        ),
    ),
    (
        "ダイオード",
        (
            "diode",
            "zener",
            "schottky",
            "led",
            "photodiode",
            "bridge",
            "thyristor",
        ),
    ),
    (
        "トランジスタとIC",
        (
            "npn",
            "pnp",
            "nmos",
            "pmos",
            "igbt",
            "phototransistor",
            "photocoupler",
            "opamp",
            "regulator",
        ),
    ),
    (
        "電源と接地",
        (
            "battery",
            "dc_source",
            "ac_source",
            "current_source",
            "supply",
            "ground",
            "signal_ground",
            "frame_ground",
        ),
    ),
    (
        "論理回路",
        (
            "buffer",
            "not_gate",
            "and_gate",
            "or_gate",
            "xor_gate",
            "nand_gate",
            "nor_gate",
            "xnor_gate",
            "d_flip_flop",
            "jk_flip_flop",
            "t_flip_flop",
            "rs_flip_flop",
        ),
    ),
    (
        "スイッチ・端子・コネクタ",
        (
            "switch",
            "push_open",
            "push_closed",
            "changeover",
            "relay_coil",
            "fuse",
            "terminal",
            "connector2",
            "connector3",
            "connector4",
            "connector6",
            "connector8",
        ),
    ),
    (
        "負荷と計器",
        (
            "lamp",
            "motor",
            "generator",
            "speaker",
            "buzzer",
            "antenna",
            "ammeter",
            "voltmeter",
        ),
    ),
]


def symbol_catalog() -> list[dict[str, Any]]:
    """画面へ送る、電気回路の記号の一覧。"""
    result = []
    for title, keys in SYMBOL_GROUPS:
        items = [
            {"label": SYMBOLS[key].title, "tool": "symbol", "item": key, **_symbol_icon(key)} for key in keys
        ]
        result.append({"title": title, "items": items})
    return result


def _symbol_icon(key: str) -> dict[str, Any]:
    symbol = SYMBOLS[key]
    boxes = [c.bbox for chain in symbol.lines for c in chain.curves]
    x0, y0, x1, y1 = bbox_of([b[:2] for b in boxes] + [b[2:] for b in boxes])
    k = min(1.2, (ICON - 1) / max(x1 - x0, y1 - y0))
    m = Motion(k, complex(ICON - k * (x0 + x1), ICON - k * (y0 + y1)) / 2)

    def path(chains: Iterable[Chain]) -> str:
        placed = [Chain(tuple(c.transformed(m) for c in chain.curves), chain.closed) for chain in chains]
        return svg_path(placed, ICON)

    return {
        "face": "",
        "lines": path(symbol.lines),
        "solid": path(symbol.solids),
        "letter": symbol.letter or symbol.badge,
        "letter_x": round(m((0.0, 0.0))[0], 2),
    }


def _icon(item: Item) -> dict[str, str]:
    w, h = ICON_BODY * min(1, item.ratio), ICON_BODY * min(1, 1 / item.ratio)
    if "callout" in item.preset:  # しっぽの分だけ上に寄せる
        h *= 0.8
    x, y = (ICON - w) / 2, (ICON - h) / 2
    shape = item.shape((x, y + h), (x + w, y))
    lines = [c for c in shape.chains if not c.closed]
    return {"face": svg_path(shape.faces, ICON), "lines": svg_path(lines, ICON)}


def svg_path(chains: Iterable[Chain], height: float) -> str:
    """SVGのパス。y軸の向きが逆なので、高さheightの範囲で上下を入れ替える。"""

    def at(p: Point) -> str:
        return f"{p[0]:.2f} {height - p[1]:.2f}"

    parts = []
    for chain in chains:
        parts.append(f"M{at(chain.p0)}")
        for c in chain.curves:
            if isinstance(c, Line):
                parts.append(f"L{at(c.p1)}")
                continue
            halves = [c.sub(0, 0.5), c.sub(0.5, 1)] if abs(c.sweep) > math.pi else [c]
            for part in halves:
                parts.append(f"A{c.radius:.2f} {c.radius:.2f} 0 0 {int(c.sweep < 0)} {at(part.p1)}")
        if chain.closed:
            parts.append("Z")
    return "".join(parts)
