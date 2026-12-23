"""文字の形と幅。このPCに入っているTrueTypeフォントから読み取る。"""

from __future__ import annotations

import os
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from functools import cache, cached_property
from itertools import groupby
from operator import itemgetter
from pathlib import Path
from struct import unpack_from
from unicodedata import category, east_asian_width

from ..model import Text

CAPITAL = 0.72  # 文字の大きさに対する、数字の高さの割合
FOLDER = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
# ファイル、書体の名前、文字コード。先にあるものほど優先し、画面で使うフォントの順に合わせる
FILES = (
    ("segoeui.ttf", "Segoe UI", "cp1252"),
    ("YuGothM.ttc", "Yu Gothic UI", "cp932"),
    ("meiryo.ttc", "Meiryo", "cp932"),
    ("seguisym.ttf", "Segoe UI Symbol", "cp1252"),
    ("msgothic.ttc", "MS PGothic", "cp932"),
)
# 空白から~までの英数字の幅。文字の大きさの100分の1を単位とする（Segoe UIの値）
WIDTHS = (
    27, 28, 39, 59, 54, 82, 80, 23, 30, 30, 42, 68, 22, 40, 22, 39,
    54, 54, 54, 54, 54, 54, 54, 54, 54, 54, 22, 22, 68, 68, 68, 45,
    96, 65, 57, 62, 70, 51, 49, 69, 71, 27, 36, 58, 47, 90, 75, 75,
    56, 75, 60, 53, 52, 69, 62, 93, 59, 55, 57, 30, 38, 30, 68, 42,
    27, 51, 59, 46, 59, 52, 31, 59, 57, 24, 24, 50, 24, 86, 57, 59,
    59, 59, 35, 42, 34, 57, 48, 72, 46, 48, 45, 30, 24, 30, 68,
)  # fmt: skip

Knot = tuple[float, float, bool]  # x, y, 線の上の点か
Contour = tuple[Knot, ...]


class Font:
    """フォントファイルの中の1書体。長さは、文字の大きさを1とする値。"""

    def __init__(self, data: bytes, offset: int, codec: str) -> None:
        self.codec = codec
        self._data = data
        count = unpack_from(">H", data, offset + 4)[0]
        self._tables = {
            data[p : p + 4]: unpack_from(">I", data, p + 8)[0]
            for p in range(offset + 12, offset + 12 + 16 * count, 16)
        }
        self._em = unpack_from(">H", data, self._tables[b"head"] + 18)[0]
        self._long = unpack_from(">h", data, self._tables[b"head"] + 50)[0] == 1
        self._metrics = unpack_from(">H", data, self._tables[b"hhea"] + 34)[0]
        self.average = unpack_from(">h", data, self._tables[b"OS/2"] + 2)[0] / self._em

    @cached_property
    def family(self) -> str:
        data, start = self._data, self._tables[b"name"]
        count, strings = unpack_from(">HH", data, start + 2)
        for i in range(count):
            platform, _, language, kind, size, at = unpack_from(">6H", data, start + 6 + 12 * i)
            if (platform, language, kind) == (3, 0x409, 1):
                at += start + strings
                return data[at : at + size].decode("utf-16-be")
        return ""

    @cached_property
    def glyphs(self) -> dict[int, int]:
        """文字コードから、字形の番号への対応。"""
        data, start = self._data, self._tables[b"cmap"]
        found = {}
        for i in range(unpack_from(">H", data, start + 2)[0]):
            platform, encoding, at = unpack_from(">HHI", data, start + 4 + 8 * i)
            if platform == 3:
                found[encoding] = start + at
        if 10 in found:
            return self._groups(found[10])
        return self._segments(found[1]) if 1 in found else {}

    def _groups(self, at: int) -> dict[int, int]:
        """形式12の対応表。"""
        result = {}
        for i in range(unpack_from(">I", self._data, at + 12)[0]):
            first, last, glyph = unpack_from(">3I", self._data, at + 16 + 12 * i)
            result.update(zip(range(first, last + 1), range(glyph, glyph + last - first + 1)))
        return result

    def _segments(self, at: int) -> dict[int, int]:
        """形式4の対応表。"""
        data, count = self._data, unpack_from(">H", self._data, at + 6)[0] // 2
        ends, starts, deltas, offsets = (
            unpack_from(f">{count}H", data, at + 14 + 2 * count * k + (2 if k else 0)) for k in range(4)
        )
        result = {}
        for i in range(count):
            for code in range(starts[i], min(ends[i], 0xFFFE) + 1):
                glyph = code
                if offsets[i]:
                    slot = at + 16 + 6 * count + 2 * i + offsets[i] + 2 * (code - starts[i])
                    glyph = unpack_from(">H", data, slot)[0]
                if glyph := glyph and (glyph + deltas[i]) & 0xFFFF:
                    result[code] = glyph
        return result

    def has(self, content: str) -> bool:
        return all(ord(c) in self.glyphs for c in content)

    def suits(self, content: str) -> bool:
        """すべて書けて、文字コードにもあるか。

        文字コードにないと、EMFを貼り付けたソフトで別のフォントになったり、「?」になったりする。
        """
        try:
            content.encode(self.codec)
        except UnicodeEncodeError:
            return False
        return self.has(content)

    def advance(self, char: str) -> float:
        """次の文字までの送り幅。"""
        i = min(self.glyphs.get(ord(char), 0), self._metrics - 1)
        return unpack_from(">H", self._data, self._tables[b"hmtx"] + 4 * i)[0] / self._em

    def outline(self, char: str) -> tuple[Contour, ...]:
        """字形の輪郭。2次のベジェ曲線の点で表す。"""
        return tuple(self._contours(self.glyphs.get(ord(char), 0), 0))

    def _contours(self, glyph: int, depth: int) -> Iterator[Contour]:
        data, loca = self._data, self._tables[b"loca"]
        if self._long:
            start, end = unpack_from(">2I", data, loca + 4 * glyph)
        else:
            start, end = (2 * v for v in unpack_from(">2H", data, loca + 2 * glyph))
        if start == end:  # 空白
            return
        at = self._tables[b"glyf"] + start
        count = unpack_from(">h", data, at)[0]
        if count >= 0:
            yield from self._simple(at + 10, count)
        elif depth < 8:
            yield from self._compound(at + 10, depth)

    def _simple(self, at: int, count: int) -> Iterator[Contour]:
        data = self._data
        ends = unpack_from(f">{count}H", data, at)
        at += 2 * count
        at += 2 + unpack_from(">H", data, at)[0]  # 画面用の補正の命令は使わない
        total = ends[-1] + 1 if ends else 0
        flags: list[int] = []
        while len(flags) < total:
            flag, at = data[at], at + 1
            repeat = 1
            if flag & 8:
                repeat, at = data[at] + 1, at + 1
            flags += [flag] * repeat
        axes = []
        for short, same in ((2, 16), (4, 32)):
            v, values = 0, []
            for flag in flags[:total]:
                if flag & short:
                    v += data[at] if flag & same else -data[at]
                    at += 1
                elif not flag & same:
                    v += unpack_from(">h", data, at)[0]
                    at += 2
                values.append(v / self._em)
            axes.append(values)
        knots = [(x, y, bool(flag & 1)) for x, y, flag in zip(*axes, flags)]
        for first, last in zip((0, *(e + 1 for e in ends)), ends):
            yield tuple(knots[first : last + 1])

    def _compound(self, at: int, depth: int) -> Iterator[Contour]:
        """ほかの字形を組み合わせた字形。"""
        data, flag = self._data, 32
        while flag & 32:
            flag, glyph = unpack_from(">2H", data, at)
            dx, dy = unpack_from(">2h" if flag & 1 else ">2b", data, at + 4)
            at += 8 if flag & 1 else 6
            if not flag & 2:  # 点どうしを合わせる指定。ほとんど使われないため、ずらさない
                dx = dy = 0
            size = 1 if flag & 8 else 2 if flag & 64 else 4 if flag & 128 else 0
            m = [v / 16384 for v in unpack_from(f">{size}h", data, at)]
            at += 2 * size
            a, b, c, d = {0: (1, 0, 0, 1), 1: (*m, 0, 0, *m), 2: (*m[:1], 0, 0, *m[1:]), 4: m}[size]
            for contour in self._contours(glyph, depth + 1):
                yield tuple(
                    (a * x + c * y + dx / self._em, b * x + d * y + dy / self._em, on)
                    for x, y, on in contour
                )


@cache
def fonts() -> tuple[Font, ...]:
    """使えるフォント。優先する順。"""
    found = []
    for name, family, codec in FILES:
        try:
            data = (FOLDER / name).read_bytes()
        except OSError:
            continue
        offsets = (0,)
        if data[:4] == b"ttcf":
            offsets = unpack_from(f">{unpack_from('>I', data, 8)[0]}I", data, 12)
        found += [f for f in (Font(data, at, codec) for at in offsets) if f.family == family][:1]
    return tuple(found)


@dataclass(frozen=True)
class Run:
    """同じフォントで続けて書ける部分。長さは、文字の大きさを1とする値。"""

    font: Font
    content: str
    start: float  # 文字列の左端から
    advances: tuple[float, ...]


def _first(fits: Callable[[Font, str], bool], content: str) -> Font | None:
    return next((f for f in fonts() if fits(f, content)), None)


def _chosen(content: str) -> Iterator[Font]:
    """それぞれの文字を書くフォント。できるだけ、続けて同じものを使う。"""
    # どの文字コードにもない文字があっても、ほかの文字は化けないフォントで書く
    for safe, group in groupby(content, lambda c: _first(Font.suits, c) is not None):
        part, fits = "".join(group), Font.suits if safe else Font.has
        whole = _first(fits, part)
        for char in part:
            yield whole or _first(fits, char) or fonts()[0]


def split(content: str) -> list[Run]:
    """フォントごとに分ける。全体を、化けずに書けるフォントがあれば、分けない。"""
    if not fonts():
        return []
    # 異体字の指定など、それ自体は形のない文字は、どのフォントにもなければ書かない
    content = "".join(c for c in content if _first(Font.has, c) or category(c) not in ("Cf", "Mn", "Me"))
    runs, x = [], 0.0
    for font, group in groupby(zip(_chosen(content), content), itemgetter(0)):
        part = "".join(char for _, char in group)
        advances = tuple(map(font.advance, part))
        runs.append(Run(font, part, x, advances))
        x += sum(advances)
    return runs


def advance(content: str) -> float:
    """フォントを読まずに見込む、文字列の幅。文字の大きさを1とする。"""
    total = 0
    for c in content:
        if " " <= c <= "~":
            total += WIDTHS[ord(c) - 32]
        else:
            total += 100 if east_asian_width(c) in "WF" else 70
    return total / 100


@dataclass(frozen=True)
class Layout:
    """文字列の置き方。長さは図面の座標での値。"""

    runs: tuple[Run, ...]
    size: float  # 文字の大きさ
    squeeze: float  # 見込んだ幅に入れるために、横に縮める割合
    left: float  # 文字の位置から見た、左端の位置
    width: float


def layout(t: Text) -> Layout:
    size = t.height / CAPITAL
    runs = split(t.content)
    width = size * (sum(sum(r.advances) for r in runs) if runs else advance(t.content))
    squeeze = min(1.0, t.width / width) if width else 1.0
    width *= squeeze
    left = -width * {"left": 0.0, "center": 0.5, "right": 1.0}[t.align]
    return Layout(tuple(runs), size, squeeze, left, width)
