"""用紙: 大きさ、尺度、図枠と表題欄。

図面の座標は実物の寸法なので、尺度は用紙の側で扱う。1:2なら、用紙は2倍の範囲を囲む。
"""

from __future__ import annotations

import math
from dataclasses import dataclass, fields, replace
from functools import cached_property
from typing import Any

from ..geometry import Arc, BBox, Chain, Line, Motion
from .notes import THIN, Marks, Text, _line, is_plain

SIZES = {"A4": (297.0, 210.0), "A3": (420.0, 297.0)}  # 横置きの幅と高さ [mm]
# 「用紙の上の長さ:実物の長さ」。大きく描ける順
SCALES = ("10:1", "5:1", "2:1", "1:1", "1:2", "1:5", "1:10", "1:20", "1:50", "1:100")

MARGIN = 10.0
BLOCK = (160.0, 24.0)  # 表題欄の幅と高さ
# 表題欄の項目: 見出し、内容（項目名）、左下の位置、幅と高さ、文字の高さ
CELLS = (
    ("図名", "title", (0, 10), (100, 14), 5.0),
    ("図番", "number", (100, 10), (60, 14), 5.0),
    ("作成者", "author", (0, 0), (40, 10), 3.5),
    ("日付", "date", (40, 0), (30, 10), 3.5),
    ("材質", "material", (70, 0), (40, 10), 3.5),
    ("尺度", "scale", (110, 0), (20, 10), 3.5),
    ("投影法", "", (130, 0), (30, 10), 0.0),
)


@dataclass(frozen=True)
class Sheet:
    size: str = "none"  # A4 / A3 / none（図枠なし）
    landscape: bool = True
    scale: str = "1:1"
    x: float = 0.0  # 用紙の左下の、図面での位置
    y: float = 0.0
    title: str = ""
    number: str = ""
    material: str = ""
    author: str = ""
    date: str = ""

    def __post_init__(self) -> None:
        if self.size not in ("none", *SIZES):
            raise ValueError("用紙の大きさが正しくありません")
        if not isinstance(self.landscape, bool) or self.scale not in SCALES:
            raise ValueError("用紙の向きまたは尺度が正しくありません")
        for v in (self.x, self.y):
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not abs(v) <= 1e7:
                raise ValueError("用紙の位置が正しくありません")
        for v in (self.title, self.number, self.material, self.author, self.date):
            if not isinstance(v, str) or len(v) > 100 or not is_plain(v):
                raise ValueError("表題欄の文字は、改行のない100字以内にしてください")

    @property
    def unit(self) -> float:
        """用紙の1mmに当たる、図面上の長さ。"""
        paper, real = map(int, self.scale.split(":"))
        return real / paper

    @property
    def _paper(self) -> tuple[float, float]:
        w, h = SIZES[self.size]
        return (w, h) if self.landscape else (h, w)

    def _box(self, x0: float, y0: float, x1: float, y1: float) -> BBox:
        k = self.unit
        return self.x + x0 * k, self.y + y0 * k, self.x + x1 * k, self.y + y1 * k

    @property
    def bounds(self) -> BBox | None:
        """用紙の範囲。図枠を使わなければNone。"""
        return None if self.size == "none" else self._box(0, 0, *self._paper)

    @property
    def frame(self) -> BBox:
        """図枠の内側。"""
        w, h = self._paper
        return self._box(MARGIN, MARGIN, w - MARGIN, h - MARGIN)

    def holds(self, box: BBox) -> bool:
        """図枠に収まる大きさか。"""
        x0, y0, x1, y1 = self.frame
        return box[2] - box[0] <= x1 - x0 and box[3] - box[1] <= y1 - y0

    def around(self, box: BBox | None) -> Sheet:
        """図形の範囲が中央に来るように置いた用紙。できれば表題欄の上に収める。"""
        if box is None or self.size == "none":
            return replace(self, x=0.0, y=0.0)
        base = replace(self, x=0.0, y=0.0)
        x0, y0, x1, y1 = base.frame
        above = y0 + BLOCK[1] * self.unit
        if box[3] - box[1] <= y1 - above:
            y0 = above
        step = 5 * self.unit  # 用紙の端が、切りのよい位置に来るようにする
        x, y = (box[0] + box[2] - x0 - x1) / 2, (box[1] + box[3] - y0 - y1) / 2
        return replace(self, x=round(x / step) * step, y=round(y / step) * step)

    @cached_property
    def marks(self) -> tuple[tuple[float, Marks], ...]:
        """図枠と表題欄。線の太さごとの組。座標は図面のもの、太さは用紙の上の長さ。"""
        if self.size == "none":
            return ()
        w, h = self._paper
        m, (bw, bh) = MARGIN, BLOCK
        left, bottom = w - m - bw, m
        thick = [_rect(m, m, w - m, h - m), _rect(left, bottom, w - m, bottom + bh)]
        # 中心マーク。下側は、表題欄に重なる分を短くする
        low = m if left <= w / 2 else m + 5
        thick += [
            _line((w / 2, 0), (w / 2, low)), _line((w / 2, h - m - 5), (w / 2, h)),
            _line((0, h / 2), (m + 5, h / 2)), _line((w - m - 5, h / 2), (w, h / 2)),
        ]  # fmt: skip
        thin, texts = [], []
        for label, name, (x, y), (cw, ch), size in CELLS:
            x, y = left + x, bottom + y
            thin.append(_rect(x, y, x + cw, y + ch))
            texts.append(Text(label, (x + 1, y + ch - 2.6), 1.8, align="left"))
            if name and (content := getattr(self, name)):
                text = Text(content, (x + cw / 2, y + 1.6), size)
                if text.width > cw - 3:  # 長い文字は、枠に収まる大きさにする
                    text = replace(text, height=size * (cw - 3) / text.width)
                texts.append(text)
        thin += _third_angle(left + 146, bottom + 4.2)
        return (0.5, self._drawn(thick)), (THIN, self._drawn(thin, texts))

    def _drawn(self, lines: list[Chain], texts: list[Text] | None = None) -> Marks:
        """用紙の座標から、図面の座標に写す。"""
        k = self.unit
        place = Motion(complex(k), complex(self.x, self.y))
        return Marks(
            tuple(Chain(tuple(c.transformed(place) for c in e.curves), e.closed) for e in lines),
            texts=tuple(replace(t, at=place(t.at), height=t.height * k) for t in texts or ()),
        )

    def to_dict(self) -> dict[str, Any]:
        """既定値と違う項目だけを書き出す。"""
        values = ((f, getattr(self, f.name)) for f in fields(self))
        return {f.name: v for f, v in values if v != f.default}

    @classmethod
    def from_dict(cls, data: Any) -> Sheet:
        if not isinstance(data, dict):
            raise ValueError("用紙の形式が正しくありません")
        return cls(**{f.name: data[f.name] for f in fields(cls) if f.name in data})


def _rect(x0: float, y0: float, x1: float, y1: float) -> Chain:
    points = (x0, y0), (x1, y0), (x1, y1), (x0, y1)
    return Chain(tuple(Line(p, q) for p, q in zip(points, (*points[1:], points[0]))), True)


def _third_angle(x: float, y: float) -> list[Chain]:
    """第三角法の記号。左に円すい台を左から見た円、右に正面から見た形。"""
    circles = [Chain((Arc((x - 4.5, y), r, 0.0, math.tau),), True) for r in (1.4, 2.6)]
    points = (x + 0.5, y - 1.4), (x + 7.5, y - 2.6), (x + 7.5, y + 2.6), (x + 0.5, y + 1.4)
    sides = zip(points, (*points[1:], points[0]))
    return [*circles, Chain(tuple(Line(p, q) for p, q in sides), True)]
