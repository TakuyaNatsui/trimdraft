"""EMF+。EMFに併記すると、PowerPointなどは、こちらを使って線の縁を滑らかに描く。

EMFだけだと、文字が1つでもある図は、縁がギザギザのまま描かれる。グループ解除にはEMFの方が
使われるため、両方を入れる。形式の仕様は、Microsoftの公開文書 [MS-EMFPLUS] による。
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from itertools import chain as joined
from struct import pack

from ..geometry import Chain, Point
from ..model import Area, Lettering, Stroke
from .fonts import layout
from .page import MITER, Page, beziers

# レコードの種類
HEADER, END, OBJECT, FILLPATH, DRAWPATH = 0x4001, 0x4002, 0x4008, 0x4014, 0x4015
SMOOTHING, TEXTHINT, TRANSFORM, PAGEUNIT, DRAWTEXT = 0x401E, 0x401F, 0x402A, 0x4030, 0x4036

VERSION = 0xDBC01002
PEN, PATH, FONT = 2, 3, 6  # 物の種類。番号にも使う
COLOR = 0x8000  # ブラシの番号の代わりに、色を直接書く指定
PIXEL = 2
HIGHQUALITY, ANTIALIAS = 2, 4  # 線と文字を滑らかに描く指定
ROUND = 2  # 線の端
CUSTOM = 5  # 線と間の長さを書く破線
CLIPPED = 3  # 長すぎる角のとがりを、切り落とす
START, LINE, CURVE, CLOSE = 0, 1, 3, 0x80  # 点の種類


def _record(kind: int, flags: int = 0, body: bytes = b"") -> bytes:
    return pack("<2H2I", kind, flags, len(body) + 12, len(body)) + body


FINISH = _record(END)


def _color(name: str) -> bytes:
    return pack("<I", 0xFF000000 | int(name[1:], 16))


def _floats(values: Iterable[float]) -> bytes:
    values = tuple(values)
    return pack(f"<{len(values)}f", *values)


class Smooth:
    """滑らかに描く手順。座標は用紙の上のmm。"""

    def __init__(self, page: Page, dots: tuple[float, float]) -> None:
        self.page = page
        self.dots = dots  # 1mmに当たる、画面の点の数。横と縦
        self.chains: tuple[Chain, ...] = ()  # 今の線の形

    def start(self) -> bytes:
        return b"".join(
            (
                _record(HEADER, 1, pack("<4I", VERSION, 1, 96, 96)),
                _record(SMOOTHING, HIGHQUALITY << 1 | 1),
                _record(TEXTHINT, ANTIALIAS),
                _record(PAGEUNIT, PIXEL, _floats([1.0])),
                self._placed(1, 0, 0, 1, 0, 0),
            )
        )

    def drawn(self, steps: Iterable[Area | Stroke | Lettering]) -> bytes:
        records: list[bytes] = []
        for step in steps:
            if isinstance(step, Lettering):
                records += self._text(step)
                continue
            if step.chains != self.chains:
                self.chains = step.chains
                records.append(self._path(step.chains))
            if isinstance(step, Stroke):
                records += self._pen(step), _record(DRAWPATH, PATH, pack("<I", PEN))
            else:
                records.append(_record(FILLPATH, COLOR | PATH, _color(step.color)))
        return b"".join(records)

    def _placed(self, a: float, b: float, c: float, d: float, x: float, y: float) -> bytes:
        """これから書く座標の、用紙の上への写し方。"""
        return _record(TRANSFORM, 0, _floats(v * n for v, n in zip((a, b, c, d, x, y), 3 * self.dots)))

    def _object(self, kind: int, body: bytes) -> bytes:
        return _record(OBJECT, kind << 8 | kind, pack("<I", VERSION) + body)

    def _path(self, chains: Iterable[Chain]) -> bytes:
        points: list[Point] = []
        kinds: list[int] = []
        for c in chains:
            points.append(self.page(c.p0))
            kinds.append(START)
            for item in beziers(c, math.pi / 2):
                points += map(self.page, item)
                kinds += [CURVE if len(item) == 3 else LINE] * len(item)
            if c.closed:
                kinds[-1] |= CLOSE
        data = _floats(joined(*points)) + bytes(kinds)
        return self._object(PATH, pack("<2I", len(points), 0) + data + bytes(-len(data) % 4))

    def _pen(self, step: Stroke) -> bytes:
        cap = ROUND if step.round else 0
        # 端、角、とがりの上限、破線の指定
        used, options = 0x1E, pack("<3I f", cap, cap, CLIPPED, MITER)
        if step.dash:
            used |= 0x120
            dash = [v / step.width for v in step.dash]
            options += pack("<2I", CUSTOM, len(dash)) + _floats(dash)
        width = step.width * self.page.scale
        brush = pack("<2I", VERSION, 0) + _color(step.color)
        return self._object(PEN, pack("<3I f", 0, used, 0, width) + options + brush)

    def _text(self, step: Lettering) -> Iterable[bytes]:
        t = step.text
        placed = layout(t)
        size = placed.size * self.page.scale
        c, s = math.cos(t.angle), math.sin(t.angle)
        for run in placed.runs:
            family = run.font.family.encode("utf-16-le")
            body = pack("<f 4I", size, 0, 0, 0, len(family) // 2) + family
            yield self._object(FONT, body + bytes(-len(body) % 4))
            along = placed.left + run.start * placed.size * placed.squeeze
            x, y = self.page((t.at[0] + along * c, t.at[1] + along * s))
            yield self._placed(placed.squeeze * c, -placed.squeeze * s, s, c, x, y)
            # 2つに分けて表す文字は扱えないため、あるときは字形の番号で書く
            wide = any(ord(char) > 0xFFFF for char in run.content)
            codes = [run.font.glyphs.get(ord(char), 0) if wide else ord(char) for char in run.content]
            at = 0.0
            places = []
            for advance in run.advances:
                places += [at, 0.0]
                at += advance * size
            body = _color(step.color) + pack("<3I", 0 if wide else 1, 0, len(codes))
            body += pack(f"<{len(codes)}H", *codes) + _floats(places)  # 間は詰める
            yield _record(DRAWTEXT, COLOR | FONT, body + bytes(-len(body) % 4))
            yield self._placed(1, 0, 0, 1, 0, 0)
