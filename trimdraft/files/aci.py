"""CADの色番号（1～255）と、画面の色 #rrggbb の対応。"""

from __future__ import annotations

import colorsys
from functools import cache

BASIC = (
    "#000000", "#ff0000", "#ffff00", "#00ff00", "#00ffff", "#0000ff", "#ff00ff", "#ffffff",
    "#808080", "#c0c0c0",
)  # fmt: skip
GRAYS = (51, 91, 132, 173, 214, 255)  # 250～255
FOREGROUND = 7  # 背景が黒なら白、白なら黒で表示される色番号


@cache
def color_of(index: int) -> str:
    """色番号の色。10～249は、10の位が色相、1の位が明るさとあざやかさを表す。"""
    if index < 10:
        return BASIC[index]
    if index >= 250:
        rgb = [GRAYS[index - 250]] * 3
    else:
        value = (1, 0.65, 0.5, 0.3, 0.15)[index % 10 // 2]
        hsv = (index // 10 - 1) / 24, 0.5 if index % 2 else 1.0, value
        rgb = [int(v * 255) for v in colorsys.hsv_to_rgb(*hsv)]
    return "#{:02x}{:02x}{:02x}".format(*rgb)


def _rgb(color: str) -> tuple[int, ...]:
    return tuple(int(color[i : i + 2], 16) for i in (1, 3, 5))


@cache
def nearest(color: str) -> int:
    """最も近い色番号。黒は、背景に応じて見える色にする。"""
    if color == "#000000":
        return FOREGROUND
    target = _rgb(color)

    def gap(index: int) -> int:
        return sum((a - b) ** 2 for a, b in zip(target, _rgb(color_of(index))))

    # 7番は、表示する環境によって黒にもなるため選ばない
    return min((i for i in range(1, 256) if i != FOREGROUND), key=gap)
