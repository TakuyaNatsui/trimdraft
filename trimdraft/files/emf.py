"""EMF（Windowsの図の形式）。PowerPointなどに貼り付けると、拡大しても粗くならない。

形式の仕様は、Microsoftの公開文書 [MS-EMF] による。
"""

from __future__ import annotations

import math
from collections.abc import Hashable, Iterable
from itertools import chain as joined
from itertools import groupby, zip_longest
from struct import pack

from ..geometry import Chain, Point
from ..model import Area, Document, Lettering, Stroke, pictures
from .emfplus import FINISH, Smooth
from .errors import FileError, FontError
from .fonts import fonts, layout
from .page import Page, beziers, divided, drawing_page, parted

# レコードの種類
HEADER, POLYBEZIERTO, POLYLINETO, WINDOW, VIEWPORT, EOF = 1, 5, 6, 9, 11, 14
SETMAPMODE, SETBKMODE, SETPOLYFILLMODE, SETTEXTALIGN, SETTEXTCOLOR = 17, 18, 19, 22, 24
MOVETO, SELECT, CREATEBRUSH, DELETE, LINETO = 27, 37, 39, 40, 54
BEGINPATH, ENDPATH, CLOSEFIGURE, FILLPATH, STROKEANDFILLPATH, STROKEPATH = range(59, 65)
COMMENT, CREATEFONT, TEXTOUT, CREATEPEN = 70, 82, 84, 95

GEOMETRIC, USERSTYLE, FLAT, MITER = 0x10000, 7, 0x200, 0x2000  # ペンの種類
BASELINE = 24
CHARSETS = {"cp1252": 0, "cp932": 128}  # フォントの文字セット
LIMIT = 1e8  # 座標の大きさの上限
LARGEST = 2e7  # 図の大きさの上限 [mm]
SCREEN = 1270  # 基準にする画面の、縦横の長さ [mm]
FINE = 100  # 文字のない図で使う、画面の点の細かさ [点/mm]
DOT = 25.4 / 96  # 文字のある図で使う、画面の点の間隔 [mm]


def to_emf(doc: Document) -> bytes:
    page = drawing_page(doc)
    if max(page.width, page.height) > LARGEST:
        raise FileError("図形が大きすぎます")
    lettered = any(isinstance(step, Lettering) for p in pictures(doc) for step in p.steps())
    return _Writer(*_fitted(page, lettered), lettered).write(doc)


def _fitted(page: Page, lettered: bool) -> tuple[Page, tuple[int, int]]:
    """PowerPointに実寸で貼り付く用紙と、基準にする画面の点の数。

    PowerPointは、図の大きさを点の数に丸めてから、1を足す。文字のない図では、点を細かくすれば
    差は出ない。文字のある図では、点の間隔を必ず96dpiとみなすため、図の大きさを点の数にそろえ、
    足される1点の分だけ、画面の点を減らしておく。
    """
    if not lettered:
        return page, (SCREEN * FINE, SCREEN * FINE)
    across, down = (max(2, math.ceil(v / DOT - 1e-6)) for v in (page.width, page.height))
    width, height = across * DOT, down * DOT
    left = page.left - (width - page.width) / 2 / page.scale
    top = page.top + (height - page.height) / 2 / page.scale
    dots = round(SCREEN / DOT * (1 - 1 / across)), round(SCREEN / DOT * (1 - 1 / down))
    return Page(width, height, left, top, page.scale), dots


def _color(name: str) -> int:
    r, g, b = bytes.fromhex(name[1:])
    return r | g << 8 | b << 16


class _Writer:
    def __init__(self, page: Page, dots: tuple[int, int], smooth: bool) -> None:
        self.page = page
        self.dots = dots
        # 文字のない図は、EMFだけでも滑らかに描かれる
        self.smooth = Smooth(page, (dots[0] / SCREEN, dots[1] / SCREEN)) if smooth else None
        self.per_mm = 1000  # 座標の細かさ。とても大きい図面では粗くする
        while max(page.width, page.height) * self.per_mm > LIMIT and self.per_mm > 1:
            self.per_mm //= 10
        self.scale = page.scale * self.per_mm
        self.records: list[bytes] = []
        self.current: dict[int, tuple[Hashable, int]] = {}  # 使用中のペン、ブラシ、フォント

    def write(self, doc: Document) -> bytes:
        # 座標は、基準の画面の点より細かくする
        if self.smooth:
            self._plus(self.smooth.start())
        self._put(SETMAPMODE, pack("<I", 8))
        self._put(WINDOW, pack("<2i", *2 * [SCREEN * self.per_mm]))
        self._put(VIEWPORT, pack("<2i", *self.dots))
        self._put(SETBKMODE, pack("<I", 1))
        self._put(SETPOLYFILLMODE, pack("<I", 1))
        self._put(SETTEXTALIGN, pack("<I", BASELINE))
        for picture in pictures(doc):
            steps = [parted(divided(s)) for s in picture.steps()]
            if self.smooth:
                self._plus(self.smooth.drawn(steps))
            skip = False
            for step, after in zip_longest(steps, steps[1:]):
                if skip:
                    skip = False
                elif isinstance(step, Lettering):
                    self._text(step)
                elif isinstance(step, Stroke):
                    self._pen(step)
                    self._path(step.chains, STROKEPATH)
                else:
                    self._brush(step)
                    # 同じ形の塗りと線は1つにする。グループ解除をしたときに、1つの図形になる
                    skip = isinstance(after, Stroke) and after.chains == step.chains
                    if skip:
                        self._pen(after)
                    self._path(step.chains, STROKEANDFILLPATH if skip else FILLPATH)
        if self.smooth:
            self._plus(FINISH)
        self._put(EOF, pack("<3I", 0, 16, 20))
        return self._header() + b"".join(self.records)

    def _header(self) -> bytes:
        lengths = self.page.width, self.page.height
        size = 108
        return pack(
            "<2I 4i 4i 4s 3I 2H 3I 2i 2i 3I 2i",
            HEADER,
            size,
            *(0, 0, *(max(1, round(v * n / SCREEN)) - 1 for v, n in zip(lengths, self.dots))),  # 描く範囲
            *(0, 0, *(max(1, round(v * 100)) for v in lengths)),  # 図の大きさ。0.01mm単位
            b" EMF",
            0x10000,
            size + sum(map(len, self.records)),
            len(self.records) + 1,
            *(7, 0),  # 使う番号の数。ペン、ブラシ、フォントに2つずつと、予約された0番
            *(0, 0, 0),
            *(*self.dots, SCREEN, SCREEN),
            *(0, 0, 0),
            *(SCREEN * 1000, SCREEN * 1000),
        )

    def _put(self, kind: int, body: bytes = b"") -> None:
        self.records.append(pack("<2I", kind, len(body) + 8) + body)

    def _plus(self, data: bytes) -> None:
        """EMF+を、注釈として入れる。分からないソフトは読み飛ばす。"""
        self._put(COMMENT, pack("<I", len(data) + 4) + b"EMF+" + data)

    def _length(self, v: float) -> int:
        return max(1, round(v * self.scale))

    def _point(self, p: Point) -> tuple[int, int]:
        x, y = self.page(p)
        return round(x * self.per_mm), round(y * self.per_mm)

    # --- ペン、ブラシ、フォント ---

    def _use(self, slot: int, kind: int, key: Hashable, body: bytes) -> None:
        """前と違うときだけ、作って持ち替える。番号は、slotごとに2つを交互に使う。"""
        old = self.current.get(slot)
        if old and old[0] == key:
            return
        number = slot + 3 if old and old[1] == slot else slot
        self._put(kind, pack("<I", number) + body)
        self._put(SELECT, pack("<I", number))
        if old:
            self._put(DELETE, pack("<I", old[1]))
        self.current[slot] = key, number

    def _pen(self, step: Stroke) -> None:
        dash = [self._length(v) for v in step.dash]
        style = GEOMETRIC | MITER | (0 if step.round else FLAT) | (USERSTYLE if dash else 0)
        pen = style, self._length(step.width), 0, _color(step.color), 0, len(dash)
        self._use(1, CREATEPEN, (*pen, *dash), pack(f"<4I 6I {len(dash)}I", 0, 0, 0, 0, *pen, *dash))

    def _brush(self, step: Area) -> None:
        self._use(2, CREATEBRUSH, step.color, pack("<3I", 0, _color(step.color), 0))

    def _font(self, family: str, charset: int, size: int, width: int, angle: int) -> None:
        body = pack("<5i 8B", -size, width, angle, angle, 400, 0, 0, 0, charset, 0, 0, 0, 0)
        body += _utf16(family, 64)
        # 続きは、いまは使われない詳しい名前など
        self._use(3, CREATEFONT, body, body + bytes(320 - len(body)))

    # --- 図形 ---

    def _path(self, chains: Iterable[Chain], finish: int) -> None:
        drawn = [parts for c in chains if (parts := self._parts(c))]
        if not drawn:
            return
        self._put(BEGINPATH)
        for parts in drawn:
            for kind, body in parts:
                self._put(kind, body)
        self._put(ENDPATH)
        self._put(finish, bytes(16))

    def _parts(self, chain: Chain) -> list[tuple[int, bytes]]:
        """1続きの線。長さが0になる線は除く。残すと、PowerPointでグループ解除ができない。"""
        last = self._point(chain.p0)
        parts = [(MOVETO, pack("<2i", *last))]
        for curved, items in groupby(beziers(chain, math.pi / 2), lambda item: len(item) == 3):
            points = []
            for item in items:
                values = [self._point(p) for p in item]
                if any(v != last for v in values):
                    points += values
                last = values[-1]
            if len(points) == 1:
                parts.append((LINETO, pack("<2i", *points[0])))
            elif points:
                body = pack(f"<4i I {2 * len(points)}i", 0, 0, 0, 0, len(points), *joined(*points))
                parts.append((POLYBEZIERTO if curved else POLYLINETO, body))
        if len(parts) == 1:
            return []
        return [*parts, (CLOSEFIGURE, b"")] if chain.closed else parts

    def _text(self, step: Lettering) -> None:
        t = step.text
        if not fonts():
            raise FontError
        placed = layout(t)
        angle = round(math.degrees(t.angle) * 10) % 3600
        self._put(SETTEXTCOLOR, pack("<I", _color(step.color)))
        em = placed.size * placed.squeeze
        for run in placed.runs:
            width = 0 if placed.squeeze == 1 else self._length(run.font.average * em)
            self._font(run.font.family, CHARSETS[run.font.codec], self._length(placed.size), width, angle)
            along = placed.left + run.start * em
            at = t.at[0] + along * math.cos(t.angle), t.at[1] + along * math.sin(t.angle)
            # 端数がたまらないように、文字の位置の差から送り幅を求める
            gaps, x, before = [], 0.0, 0
            for char, advance in zip(run.content, run.advances):
                x += advance * em * self.scale
                gaps.append(round(x) - before)
                before = round(x)
                if ord(char) > 0xFFFF:  # 2つに分けて表す文字
                    gaps.append(0)
            content = _utf16(run.content)
            offset = 76 + len(content)
            body = pack(
                "<4i I 2f 2i 3I 4i I",
                *(0, 0, 0, 0),
                *(2, 1.0, 1.0),
                *self._point(at),
                *(len(gaps), 76, 0),
                *(0, 0, 0, 0),
                offset,
            )
            self._put(TEXTOUT, body + content + pack(f"<{len(gaps)}i", *gaps))


def _utf16(content: str, size: int = 0) -> bytes:
    """4の倍数の長さにそろえた文字列。sizeを指定すると、その長さにする。"""
    data = content.encode("utf-16-le")
    return data.ljust(size or -(-len(data) // 4) * 4, b"\0")
