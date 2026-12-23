"""図形の見た目。線・矢印・文字・塗りに分けたもので、画面と書き出しのもとになる。"""

from __future__ import annotations

import math
from collections.abc import Iterator
from dataclasses import dataclass

from ..geometry import Arc, Chain, hatch_lines
from .document import Document
from .links import DOT
from .notes import THIN, Marks, Note, Text
from .shapes import Shape
from .style import BLACK, DASHES, HATCH_PITCH, HATCHES, Arrowhead, Style, with_arrows
from .symbols import SymbolShape
from .texts import TextShape


@dataclass(frozen=True)
class Hatching:
    angles: tuple[float, ...]
    pitch: float
    width: float
    color: str


@dataclass(frozen=True)
class Area:
    """塗る範囲。重なりは、奇数回囲まれた所だけを塗る。"""

    chains: tuple[Chain, ...]
    color: str


@dataclass(frozen=True)
class Stroke:
    chains: tuple[Chain, ...]
    color: str
    width: float
    dash: tuple[float, ...] = ()
    round: bool = False  # 線の端を丸くする


@dataclass(frozen=True)
class Lettering:
    text: Text
    color: str


@dataclass(frozen=True)
class Picture:
    """1つの図形の見た目。長さは、線の太さも含めて図面の座標での値。"""

    loops: tuple[Chain, ...] = ()  # 閉じた線。塗りとハッチングの縁になる
    lines: tuple[Chain, ...] = ()  # 開いた線
    heads: tuple[Arrowhead, ...] = ()
    texts: tuple[Text, ...] = ()
    stroke: str | None = None  # 線と文字の色。Noneなら描かない
    width: float = 0.0
    dash: tuple[float, ...] = ()
    fill: str | None = None
    hatch: Hatching | None = None
    frame: Chain | None = None  # 文字を囲む四角。塗りは、loopsではなくこの中に付く

    def steps(self) -> Iterator[Area | Stroke | Lettering]:
        """描く手順。奥から手前の順。"""
        if self.fill:
            yield Area((self.frame,) if self.frame else self.loops, self.fill)
        if h := self.hatch:
            lines = (line for a in h.angles for line in hatch_lines(self.loops, a, h.pitch))
            if chains := tuple(Chain((line,)) for line in lines):
                yield Stroke(chains, h.color, h.width)
        if not self.stroke:
            return
        if chains := (*self.loops, *self.lines):
            yield Stroke(chains, self.stroke, self.width, self.dash, not self.dash)
        if filled := tuple(h.outline for h in self.heads if h.filled):
            yield Area(filled, self.stroke)
        if opened := tuple(h.outline for h in self.heads if not h.filled):
            yield Stroke(opened, self.stroke, self.width)
        yield from (Lettering(text, self.stroke) for text in self.texts)


def picture_of(s: Shape, unit: float, exact: bool = False) -> Picture:
    """図形の見た目。unitは、用紙の1mmに当たる図面上の長さ。

    矢印の付いた線は、先から線がはみ出さないように端を縮める。exactなら元の長さのままにする。
    """
    width = s.style.width * unit
    dash = tuple(k * width for k in DASHES[s.style.dash])
    if isinstance(s, (Note, SymbolShape)):
        frame = Chain(s.curves, True) if isinstance(s, TextShape) else None
        return _picture(s.marks, s.style, width, dash, frame)
    loops, lines, heads = s.faces, tuple(c for c in s.chains if not c.closed), []
    if not loops:
        trimmed, heads = with_arrows(lines[0], s.style, unit)
        lines = lines if exact else (trimmed,)
    hatch = None
    if angles := HATCHES[s.style.hatch]:
        hatch = Hatching(
            tuple(math.radians(a) for a in angles),
            HATCH_PITCH * unit,
            THIN * unit,
            s.style.stroke or BLACK,
        )
    return Picture(
        loops, lines, tuple(heads), (), s.style.stroke, width, dash, s.style.fill, hatch
    )


def _picture(
    marks: Marks, style: Style, width: float, dash: tuple[float, ...] = (), frame: Chain | None = None
) -> Picture:
    loops = tuple(c for c in marks.lines if c.closed)
    lines = tuple(c for c in marks.lines if not c.closed)
    fill = style.fill
    return Picture(
        loops, lines, marks.heads, marks.texts, style.stroke, width, dash, fill, frame=frame
    )


def sheet_pictures(doc: Document) -> list[Picture]:
    """図枠と表題欄。"""
    return [_picture(marks, Style(), width * doc.sheet.unit) for width, marks in doc.sheet.marks]


def dot_pictures(doc: Document) -> list[Picture]:
    """配線の接続点。"""
    radius = DOT * doc.sheet.unit
    return [
        Picture((Chain((Arc(p, radius, 0.0, math.tau),), True),), fill=color)
        for p, color in doc.junctions
    ]


def pictures(doc: Document) -> Iterator[Picture]:
    """図面全体の見た目。奥から手前の順。"""
    yield from sheet_pictures(doc)
    yield from (picture_of(s, doc.sheet.unit) for s in doc.shapes)
    yield from dot_pictures(doc)
