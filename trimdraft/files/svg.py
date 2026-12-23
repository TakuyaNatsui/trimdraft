"""SVGと、印刷用のページ。

長さは用紙の上のmmで、y軸は下向き。尺度1:2の図面は、図形が半分の大きさになる。
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from xml.sax.saxutils import escape, quoteattr

from ..geometry import Chain, Line, Point
from ..model import Area, Document, Lettering, Picture, Stroke, Text, pictures
from .fonts import CAPITAL, advance
from .page import EDGE, Page, drawing_page, printed_page

FONTS = "'Segoe UI', 'Yu Gothic UI', Meiryo, sans-serif"


def _n(v: float) -> str:
    """0.1μmまでの数値。"""
    text = f"{v:.4f}".rstrip("0").rstrip(".")
    return "0" if text == "-0" else text


def _at(p: Point) -> str:
    return f"{_n(p[0])} {_n(p[1])}"


def to_svg(doc: Document, page: Page | None = None) -> str:
    page = page or drawing_page(doc, EDGE)
    w, h = _n(page.width), _n(page.height)
    size = f'width="{w}mm" height="{h}mm" viewBox="0 0 {w} {h}"'
    body = "\n".join(line for p in pictures(doc) for line in _drawn(p, page))
    return f'<svg xmlns="http://www.w3.org/2000/svg" {size}>\n{body}\n</svg>\n'


def to_print_page(doc: Document) -> str:
    """用紙の大きさを指定した、1ページだけのHTML。"""
    page = printed_page(doc)
    w, h = _n(page.width), _n(page.height)
    note = ""
    if not doc.sheet.bounds and page.scale * doc.sheet.unit < 1 - 1e-9:
        base = "" if doc.sheet.unit == 1 else f"尺度{doc.sheet.scale}からさらに"
        note = f"A4に収まるように、{base}{page.scale * doc.sheet.unit * 100:.3g}%に縮小しています"
    return f"""<!DOCTYPE html>
<html lang="ja" data-note={quoteattr(note)}>
<head>
<meta charset="utf-8">
<title>trimdraft</title>
<style>
@page {{ size: {w}mm {h}mm; margin: 0; }}
html, body {{ margin: 0; }}
/* 端数で2ページ目に送られないように、高さを持たせない */
body {{ position: relative; height: 0; }}
svg {{ position: absolute; left: 0; top: 0; }}
* {{ -webkit-print-color-adjust: exact; print-color-adjust: exact; }}
</style>
</head>
<body>
{to_svg(doc, page)}</body>
</html>
"""


# --- 図形 ----------------------------------------------------------------


def _drawn(p: Picture, page: Page) -> list[str]:
    """1つの図形。複数の要素になるときは、gでまとめる。"""
    items = [_element(step, page) for step in p.steps()]
    return ["<g>", *items, "</g>"] if len(items) > 1 else items


def _element(step: Area | Stroke | Lettering, page: Page) -> str:
    if isinstance(step, Lettering):
        return _text(step.text, step.color, page)
    path = _path(step.chains, page)
    if isinstance(step, Area):
        return f'<path d="{path}" fill="{step.color}" fill-rule="evenodd"/>'
    extra = ' stroke-linecap="round"' if step.round else ""
    if step.dash:
        extra = f' stroke-dasharray="{" ".join(_n(v * page.scale) for v in step.dash)}"'
    return (
        f'<path d="{path}" fill="none" stroke="{step.color}" '
        f'stroke-width="{_n(step.width * page.scale)}" stroke-miterlimit="10"{extra}/>'
    )


def _path(chains: Iterable[Chain], page: Page) -> str:
    parts = []
    for chain in chains:
        parts.append("M" + _at(page(chain.p0)))
        for c in chain.curves:
            if isinstance(c, Line):
                parts.append("L" + _at(page(c.p1)))
                continue
            # 中心角の大きい円弧は、どちら回りかがあいまいにならないように分ける
            count = 1 + int(abs(c.sweep) / 2.2)
            r = _n(c.radius * page.scale)
            for i in range(count):
                end = _at(page(c.point((i + 1) / count)))
                parts.append(f"A{r} {r} 0 0 {int(c.sweep < 0)} {end}")
        if chain.closed:
            parts.append("Z")
    return "".join(parts)


def _text(t: Text, color: str, page: Page) -> str:
    x, y = page(t.at)
    size = t.height * page.scale / CAPITAL
    anchor = {"left": "start", "center": "middle", "right": "end"}[t.align]
    turn = f' transform="rotate({_n(-math.degrees(t.angle))} {_at((x, y))})"' if t.angle else ""
    # 見込んだ幅に入らない文字は、画面と同じように横に縮める
    limit = t.width * page.scale
    squeeze = ""
    if advance(t.content) * size > limit:
        squeeze = f' textLength="{_n(limit)}" lengthAdjust="spacingAndGlyphs"'
    return (
        f'<text x="{_n(x)}" y="{_n(y)}" font-size="{_n(size)}" font-family="{FONTS}" '
        f'text-anchor="{anchor}" fill="{color}" xml:space="preserve"{turn}{squeeze}>'
        f"{escape(t.content)}</text>"
    )
