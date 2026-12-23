"""用紙の大きさと、図面の座標からの写し方。"""

from __future__ import annotations

import math
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, replace

from ..geometry import Arc, BBox, Chain, Curve, Point, bbox_of
from ..model import SIZES, Area, Document, Lettering, Stroke, Text, pictures
from .errors import FileError
from .fonts import layout

EDGE = 5.0  # SVGで、図枠のない図形のまわりに付ける余白 [mm]
PRINT_EDGE = 10.0  # 印刷するときの余白。プリンターが印刷できない縁を避ける
MITER = 10.0  # 線の太さに対する、角のとがりの長さの上限。超える角は切り落とされる
MANY = 10000  # 破線を短い線に分けるときの、数の上限


@dataclass(frozen=True)
class Page:
    """用紙の大きさ [mm] と、図面の座標からの写し方。y軸は下向き。"""

    width: float
    height: float
    left: float  # 用紙の左上の、図面での位置
    top: float
    scale: float  # 図面の1mmに当たる、用紙の上の長さ

    def __call__(self, p: Point) -> Point:
        return (p[0] - self.left) * self.scale, (self.top - p[1]) * self.scale


def _drawn_box(doc: Document) -> BBox:
    """線の太さ、矢印、文字も含めた、図形の範囲。"""
    corners: list[Point] = []
    for picture in pictures(doc):
        for step in picture.steps():
            if isinstance(step, Lettering):
                corners += _text_corners(step.text)
                continue
            half = step.width / 2 if isinstance(step, Stroke) else 0.0
            for chain in step.chains:
                for x0, y0, x1, y1 in (c.bbox for c in chain.curves):
                    corners += (x0 - half, y0 - half), (x1 + half, y1 + half)
                if half:
                    corners += _tips(chain, half)
    if not corners:
        raise FileError("図形がありません")
    return bbox_of(corners)


def _bend(a: Curve, b: Curve) -> tuple[float, float, float, float]:
    """aからbへ移るときの、向きの差と、その長さ。曲がる角度をθとすると、長さは2sin(θ/2)。最後はcos(θ/2)。"""
    (ax, ay), (bx, by) = a.direction(1), b.direction(0)
    turn = math.dist((ax, ay), (bx, by))
    return ax - bx, ay - by, turn, math.sqrt(max(0.0, 1 - turn * turn / 4))


def _tips(chain: Chain, half: float) -> Iterator[Point]:
    """線の太さによってとがる、角の先。"""
    curves = chain.curves
    pairs = zip(curves, curves[1:] + curves[:1] if chain.closed else curves[1:])
    for a, b in pairs:
        dx, dy, turn, cosine = _bend(a, b)
        if turn > 1e-6 and cosine * MITER > 1:
            reach = half / cosine / turn
            yield b.p0[0] + dx * reach, b.p0[1] + dy * reach


def _text_corners(t: Text) -> Iterator[Point]:
    placed = layout(t)
    c, s = math.cos(t.angle), math.sin(t.angle)
    for x in (placed.left, placed.left + placed.width):
        for y in (-0.25 * placed.size, 0.95 * placed.size):
            yield t.at[0] + x * c - y * s, t.at[1] + x * s + y * c


def drawing_page(doc: Document, edge: float = 0.0) -> Page:
    """用紙があればその範囲、なければ図形がちょうど入る範囲。edgeは、図形のまわりの余白。"""
    unit = doc.sheet.unit
    if not (box := doc.sheet.bounds):
        x0, y0, x1, y1 = _drawn_box(doc)
        edge *= unit
        box = x0 - edge, y0 - edge, x1 + edge, y1 + edge
    x0, y0, x1, y1 = box
    return Page((x1 - x0) / unit, (y1 - y0) / unit, x0, y1, 1 / unit)


def printed_page(doc: Document) -> Page:
    """印刷する用紙。図枠がなければ、A4の中央に置く。入らないときだけ縮める。"""
    if doc.sheet.bounds:
        return drawing_page(doc)
    x0, y0, x1, y1 = _drawn_box(doc)
    w, h = x1 - x0, y1 - y0
    long, short = SIZES["A4"]
    sizes = (short, long), (long, short)

    def fitted(size: tuple[float, float]) -> float:
        return min(1 / doc.sheet.unit, *((a - 2 * PRINT_EDGE) / b for a, b in zip(size, (w, h)) if b > 0))

    # どちらの向きでも入るなら、図形と同じ向きにする
    width, height = max(sizes, key=lambda size: (fitted(size), (size[0] > size[1]) == (w > h)))
    scale = fitted((width, height))
    return Page(width, height, (x0 + x1 - width / scale) / 2, (y0 + y1 + height / scale) / 2, scale)


def divided(step: Area | Stroke | Lettering) -> Area | Stroke | Lettering:
    """破線を、短い実線の集まりに分ける。

    破線の指定のままだと、角の近くで切れたときの描き方がソフトによって違う。PowerPointでは、
    グループ解除もできない。
    """
    if not isinstance(step, Stroke) or not step.dash:
        return step
    if sum(c.length for c in step.chains) > MANY * sum(step.dash):
        return step
    return replace(step, chains=tuple(d for c in step.chains for d in c.dashes(step.dash)), dash=())


def parted(step: Area | Stroke | Lettering) -> Area | Stroke | Lettering:
    """曲線が鋭く折り返す所で、線を分ける。コイルの記号のくびれなど。

    Windowsは、曲線を短い直線に直してから太らせる。そのため、とがりを切り落とすはずの所でも角度が
    緩んで、長いとげが出る。
    """
    if not isinstance(step, Stroke):
        return step
    return replace(step, chains=tuple(part for c in step.chains for part in _parted(c)))


def _parted(chain: Chain) -> list[Chain]:
    curves = chain.curves
    cuts = [
        i
        for i in range(0 if chain.closed else 1, len(curves))
        if isinstance(curves[i - 1], Arc) or isinstance(curves[i], Arc)
        if _bend(curves[i - 1], curves[i])[3] * MITER <= 1
    ]
    if not cuts:
        return [chain]
    first = cuts[0] if chain.closed else 0  # 閉じた線は、折り返す所から始める
    curves = curves[first:] + curves[:first]
    ends = [i - first for i in cuts if i > first] + [len(curves)]
    return [Chain(curves[a:b]) for a, b in zip([0, *ends], ends)]


def beziers(chain: Chain, step: float) -> Iterable[tuple[Point, ...]]:
    """線は終点だけ、円弧はstepごとに分けた3次ベジェ曲線の、制御点2つと終点。"""
    for c in chain.curves:
        sweep = getattr(c, "sweep", None)
        if sweep is None:
            yield (c.p1,)
            continue
        count = max(1, math.ceil(abs(sweep) / step - 1e-9))
        reach = 4 / 3 * math.tan(abs(sweep) / count / 4) * c.radius
        p, (ux, uy) = c.p0, c.direction(0)
        for i in range(1, count + 1):
            q = c.p1 if i == count else c.point(i / count)
            vx, vy = c.direction(i / count)
            yield (
                (p[0] + ux * reach, p[1] + uy * reach),
                (q[0] - vx * reach, q[1] - vy * reach),
                q,
            )
            p, (ux, uy) = q, (vx, vy)
