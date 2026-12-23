"""EPS（文書に貼る図の形式）。文字は、フォントがなくても同じに見えるように、輪郭の線にする。

座標は用紙の上のmmで、左下が原点、y軸は上向き。
"""

from __future__ import annotations

import math
from collections.abc import Iterable

from ..geometry import Chain, Point
from ..model import Area, Document, Lettering, Stroke, pictures
from .errors import FileError
from .fonts import Contour, Font, fonts, layout
from .page import Page, beziers, divided, drawing_page

POINT = 72 / 25.4  # 1mmに当たる長さ [pt]
PROLOG = """\
/trimdraft 60 dict def
trimdraft begin
/m {moveto} bind def
/l {lineto} bind def
/c {curveto} bind def
/h {closepath} bind def
/f {fill} bind def
/e {eofill} bind def
/s {stroke} bind def
/k {setrgbcolor} bind def
/g {setgray} bind def
/w {setlinewidth} bind def
/d {0 setdash} bind def
/j {setlinecap} bind def
/t {gsave 3 1 roll translate rotate scale} bind def
/x {0 translate} bind def
/r {grestore} bind def"""


def to_eps(doc: Document) -> bytes:
    page = drawing_page(doc)
    writer = _Writer(page)
    body = [line for p in pictures(doc) for step in p.steps() for line in writer.drawn(divided(step))]
    w, h = page.width * POINT, page.height * POINT
    lines = [
        "%!PS-Adobe-3.0 EPSF-3.0",
        "%%Creator: trimdraft",
        f"%%BoundingBox: 0 0 {math.ceil(w)} {math.ceil(h)}",
        f"%%HiResBoundingBox: 0 0 {_n(w)} {_n(h)}",
        "%%LanguageLevel: 2",
        "%%DocumentData: Clean7Bit",
        "%%Pages: 1",
        "%%EndComments",
        "%%BeginProlog",
        PROLOG,
        *writer.glyphs.values(),
        "end",
        "%%EndProlog",
        "%%Page: 1 1",
        "trimdraft begin",
        "gsave",
        "72 25.4 div dup scale",
        "0 setlinejoin 10 setmiterlimit",
        *body,
        "grestore",
        "end",
        "showpage",
        "%%EOF",
        "",
    ]
    return "\n".join(lines).encode("ascii")


def _n(v: float) -> str:
    """0.1μmまでの数値。"""
    text = f"{v:.4f}".rstrip("0").rstrip(".")
    return "0" if text == "-0" else text


def _color(name: str) -> str:
    r, g, b = (_n(v / 255) for v in bytes.fromhex(name[1:]))
    return f"{r} g" if r == g == b else f"{r} {g} {b} k"


class _Writer:
    def __init__(self, page: Page) -> None:
        self.page = page
        self.glyphs: dict[tuple[str, str], str] = {}  # 使った字形を描く手続き

    def drawn(self, step: Area | Stroke | Lettering) -> Iterable[str]:
        yield _color(step.color)
        if isinstance(step, Lettering):
            yield from self._text(step)
            return
        scale = self.page.scale
        if isinstance(step, Stroke):
            dash = " ".join(_n(v * scale) for v in step.dash)
            yield f"{_n(step.width * scale)} w {int(step.round)} j [{dash}] d"
        for chain in step.chains:
            yield from self._path(chain)
        yield "s" if isinstance(step, Stroke) else "e"

    def _at(self, p: Point) -> str:
        x, y = self.page(p)
        return f"{_n(x)} {_n(self.page.height - y)}"

    def _path(self, chain: Chain) -> Iterable[str]:
        yield f"{self._at(chain.p0)} m"
        for item in beziers(chain, math.pi / 4):
            yield f"{' '.join(map(self._at, item))} {'c' if len(item) == 3 else 'l'}"
        if chain.closed:
            yield "h"

    def _text(self, step: Lettering) -> Iterable[str]:
        t = step.text
        if not fonts():
            raise FileError("文字の形を読み取るフォントが見つかりません")
        placed = layout(t)
        size = placed.size * self.page.scale
        yield f"{_n(size * placed.squeeze)} {_n(size)} {self._at(t.at)} {_n(math.degrees(t.angle))} t"
        # 中ぞろえと右ぞろえでも、描き始めは左端になる
        yield f"{_number(placed.left / placed.size / placed.squeeze)} x"
        for run in placed.runs:
            for char, advance in zip(run.content, run.advances):
                name = self._glyph(run.font, char)
                yield f"{name} {_number(advance)} x".lstrip()
        yield "f r"

    def _glyph(self, font: Font, char: str) -> str:
        """字形を描く手続きの名前。形がなければ空。"""
        key = font.family, char
        if key not in self.glyphs:
            path = [part for contour in font.outline(char) for part in _contour(contour)]
            name = f"g{len(self.glyphs)}" if path else ""
            self.glyphs[key] = "\n".join([f"/{name} {{", *path, "} bind def"]) if path else ""
        return self.glyphs[key].partition(" ")[0][1:]


def _number(v: float) -> str:
    """文字の大きさを1とする長さ。"""
    text = f"{v:.5f}".rstrip("0").rstrip(".")
    return "0" if text == "-0" else text


def _contour(knots: Contour) -> Iterable[str]:
    """2次のベジェ曲線の輪郭を、3次に直す。"""

    def middle(a: Point, b: Point) -> Point:
        return (a[0] + b[0]) / 2, (a[1] + b[1]) / 2

    def text(*points: Point) -> str:
        return " ".join(_number(v) for p in points for v in p)

    # 線の上の点から始める。なければ、曲がりを決める点の中間が線の上にある
    first = next((i for i, k in enumerate(knots) if k[2]), None)
    if first is None:
        start = middle(knots[-1][:2], knots[0][:2])
        rest = knots
    else:
        start = knots[first][:2]
        rest = knots[first + 1 :] + knots[:first]
    yield f"{text(start)} m"
    at, bend = start, None
    for x, y, on in (*rest, (*start, True)):
        p = x, y
        if on and bend is None:
            yield f"{text(p)} l"
            at = p
            continue
        if bend is not None:
            end = p if on else middle(bend, p)
            a = at[0] + (bend[0] - at[0]) * 2 / 3, at[1] + (bend[1] - at[1]) * 2 / 3
            b = end[0] + (bend[0] - end[0]) * 2 / 3, end[1] + (bend[1] - end[1]) * 2 / 3
            yield f"{text(a, b, end)} c"
            at = end
        bend = None if on else p
    yield "h"
