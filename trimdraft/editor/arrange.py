"""図形の整列、等間隔の配置、複製。"""

from __future__ import annotations

from collections.abc import Collection, Sequence
from dataclasses import replace

from ..geometry import Motion
from ..model import Document, Shape, SymbolShape, TextShape, WireShape, moved
from .circuit_tools import following

# そろえる位置。(0=横・1=縦, 0=小さい側・0.5=中央・1=大きい側)
ALIGNMENTS = {
    "left": (0, 0.0), "center": (0, 0.5), "right": (0, 1.0),
    "bottom": (1, 0.0), "middle": (1, 0.5), "top": (1, 1.0),
}  # fmt: skip


def movable(doc: Document, ids: Collection[int]) -> list[Shape]:
    """整列で動かす図形。

    図形に付いている文字と寸法、つながっている配線は、付いて動くので含めない。
    """
    attached = doc.texts_in(ids)
    return [
        s
        for s in doc.shapes
        if s.id in ids
        and not isinstance(s, WireShape)
        and (not s.is_note or isinstance(s, TextShape) and s.id not in attached)
    ]


def _span(s: Shape, axis: int) -> tuple[float, float]:
    return s.frame[axis], s.frame[axis + 2]


def _middle(s: Shape, axis: int) -> float:
    # 記号は、端子がそろうように、見た目の範囲ではなく中心で合わせる
    return s.center[axis] if isinstance(s, SymbolShape) else sum(_span(s, axis)) / 2


def _on_grid(v: float, grid: float | None) -> float:
    """記号の端子が格子から外れないように、中心を格子にそろえる。"""
    return round(round(v / grid) * grid, 9) if grid else v


def aligned(doc: Document, shapes: Sequence[Shape], to: str, grid: float | None) -> Document:
    """図形の端か中央をそろえる。"""
    axis, at = ALIGNMENTS[to]
    spans = [_span(s, axis) for s in shapes]
    low, high = min(a for a, _ in spans), max(b for _, b in spans)
    if at != 0.5:
        shifts = [low - a if at == 0 else high - b for a, b in spans]
        return _shifted(doc, shapes, axis, shifts, grid)
    middles = [_middle(s, axis) for s in shapes]
    goal = (low + high) / 2
    if all(isinstance(s, SymbolShape) for s in shapes):
        goal = (min(middles) + max(middles)) / 2
        goal = _on_grid(goal, grid)
    return _shifted(doc, shapes, axis, [goal - m for m in middles], grid)


def distributed(doc: Document, shapes: Sequence[Shape], axis: int, grid: float | None) -> Document:
    """両端の図形は動かさずに、図形どうしのすき間を等しくする。記号だけなら、中心の間隔をそろえる。"""
    order = sorted(shapes, key=lambda s: (_middle(s, axis), s.id))
    if all(isinstance(s, SymbolShape) for s in order):
        first, last = _middle(order[0], axis), _middle(order[-1], axis)
        step = (last - first) / (len(order) - 1)
        shifts = [_on_grid(first + step * i, grid) - _middle(s, axis) for i, s in enumerate(order)]
        shifts[0] = shifts[-1] = 0.0
        return _shifted(doc, order, axis, shifts, grid)
    spans = [_span(s, axis) for s in order]
    room = spans[-1][1] - spans[0][0] - sum(b - a for a, b in spans)
    gap = room / (len(order) - 1)
    shifts, at = [], spans[0][0]
    for a, b in spans:
        shifts.append(at - a)
        at += b - a + gap
    shifts[-1] = 0.0
    return _shifted(doc, order, axis, shifts, grid)


def _shifted(
    doc: Document, shapes: Sequence[Shape], axis: int, shifts: Sequence[float], grid: float | None
) -> Document:
    for s, d in zip(shapes, shifts):
        if abs(d) > 1e-9:
            motion = Motion(shift=complex(d, 0) if axis == 0 else complex(0, d))
            doc = moved(doc, {s.id}, motion, grid).apply(doc)
    return doc


def copied(doc: Document, ids: Collection[int]) -> tuple[Shape, ...]:
    """図形と、その中央などに付いている文字。"""
    chosen = set(ids) | doc.texts_in(ids)
    return tuple(s for s in doc.shapes if s.id in chosen)


def pasted(doc: Document, shapes: Sequence[Shape], shift: float) -> Document:
    """右下へずらして加える。記号の名前には、新しい番号を付ける。"""
    for s in shapes:
        s = s.moved(shift, -shift)
        if s.is_note:
            s = replace(s, unit=doc.sheet.unit)
        if isinstance(s, SymbolShape):
            s = replace(s, label=following(doc, s.label))
        doc = doc.add(s)
    return doc
