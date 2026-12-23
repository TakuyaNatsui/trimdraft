"""図面に書く文字。"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace
from functools import cached_property
from typing import ClassVar

from ..geometry import Curve, Line, Point, bbox_of
from .notes import TEXT, Marks, Note, Text, _readable, is_plain
from .shapes import SHAPE_TYPES, ShapeError, _replaced

LINE = 1.8  # 行の間隔。文字の高さに対する倍率
MAX_TEXT = 2000


@dataclass(frozen=True)
class TextShape(Note):
    """1行以上の文字。図形の中心などに置くと、その図形に付いて動く。"""

    kind = "text"
    turnable = True
    ANCHORS = ("at",)
    ALIGNS: ClassVar[tuple[str, ...]] = ("left", "center", "right")
    HEIGHTS: ClassVar[tuple[float, float]] = (0.1, 1000.0)

    at: Point  # 上下は全体の真ん中、左右はalignで示した位置
    content: str  # 行は改行で区切る
    height: float = TEXT  # 用紙の上での、数字の高さ [mm]
    angle: float = 0.0
    align: str = "left"

    @staticmethod
    def cleaned(content: str) -> str:
        """入力された文字から、余分な空白と改行を除く。"""
        text = content.replace("\r\n", "\n").replace("\r", "\n").replace("\t", "    ")
        return "\n".join(line.rstrip() for line in text.split("\n")).strip("\n")

    def _check(self):
        if not self.content.strip():
            raise ShapeError("文字がありません")
        if len(self.content) > MAX_TEXT:
            raise ShapeError(f"文字は{MAX_TEXT}字以内にしてください")
        if not all(is_plain(line) for line in self.content.split("\n")):
            raise ShapeError("表示できない文字が含まれています")
        if not self.HEIGHTS[0] <= self.height <= self.HEIGHTS[1]:
            raise ShapeError("文字の高さは{}～{:g} mmにしてください".format(*self.HEIGHTS))
        if not math.isfinite(self.angle) or self.align not in self.ALIGNS:
            raise ShapeError("文字の向きが正しくありません")

    @cached_property
    def marks(self):
        h = self.height * self.unit
        lines = self.content.split("\n")
        c, s = math.cos(self.angle), math.sin(self.angle)
        texts = []
        for i, line in enumerate(lines):
            y = ((len(lines) - 1) / 2 - i) * LINE * h - h / 2
            at = self.at[0] - y * s, self.at[1] + y * c
            if line:
                texts.append(Text(line, at, h, self.angle, self.align))
        return Marks((), texts=tuple(texts))

    @cached_property
    def _box(self) -> tuple[float, float, float, float]:
        """文字全体を囲む四角。atを原点とし、文字の向きをx軸とする。"""
        width = max(t.width for t in self.marks.texts)
        height = self.height * self.unit * (self.content.count("\n") * LINE + 1)
        x0 = -width * self.ALIGNS.index(self.align) / 2
        return x0, -height / 2, x0 + width, height / 2

    @cached_property
    def corners(self) -> tuple[Point, ...]:
        """文字全体を囲む四角の角。"""
        x0, y0, x1, y1 = self._box
        c, s = math.cos(self.angle), math.sin(self.angle)
        return tuple(
            (self.at[0] + x * c - y * s, self.at[1] + x * s + y * c)
            for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1))
        )

    @cached_property
    def curves(self) -> tuple[Curve, ...]:
        """文字全体を囲む四角の辺。"""
        p = self.corners
        return tuple(Line(p[i - 1], p[i]) for i in range(4))

    @cached_property
    def bbox(self):
        return bbox_of(self.corners)

    @property
    def pivot(self):
        x, y = zip(*self.corners)
        return self.at if self.align == "center" else (sum(x) / 4, sum(y) / 4)

    def distance(self, p):
        """文字を囲む四角までの距離。中なら0。"""
        x0, y0, x1, y1 = self._box
        c, s = math.cos(self.angle), math.sin(self.angle)
        dx, dy = p[0] - self.at[0], p[1] - self.at[1]
        x, y = dx * c + dy * s, dy * c - dx * s
        return math.hypot(max(x0 - x, 0, x - x1), max(y0 - y, 0, y - y1))

    def with_style(self, style):
        """塗りは、文字の背景の色になる。"""
        plain = replace(style.fit(False), start="none", end="none")
        return replace(self, style=replace(plain, fill=style.fill))

    def transformed(self, m):
        """回転・反転しても、図面の下か右から読める向きに書く。"""
        (x0, y0), (x1, y1) = m((0.0, 0.0)), m((math.cos(self.angle), math.sin(self.angle)))
        raw = math.atan2(y1 - y0, x1 - x0)
        angle = _readable(raw)
        reversed_ = math.cos(angle - raw) < 0
        aligns = self.ALIGNS[::-1] if reversed_ else self.ALIGNS
        align = aligns[self.ALIGNS.index(self.align)]
        return replace(self, at=m(self.at), angle=angle, align=align)

    @property
    def measures(self):
        return ("文字の高さ", "mm", self.height), ("角度", "°", math.degrees(self.angle))

    def with_measure(self, index, value):
        height, turn = _replaced(self.measures, index, value)
        return replace(self, height=height, angle=math.radians(turn) if index == 1 else self.angle)

    def describe(self):
        first, *rest = self.content.strip().split("\n")
        return f"文字 {first[:30]}{'…' if rest or len(first) > 30 else ''}"


SHAPE_TYPES[TextShape.kind] = TextShape
