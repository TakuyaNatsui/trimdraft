"""図形の整列、等間隔の配置、複製。"""

from __future__ import annotations

from collections.abc import Collection, Sequence
from dataclasses import dataclass, replace

from ..geometry import Motion
from ..model import Document, Shape, SymbolShape, TextShape, WireShape, moved
from .circuit_tools import following

# そろえる位置。(0=横・1=縦, 0=小さい側・0.5=中央・1=大きい側)
ALIGNMENTS = {
    "left": (0, 0.0), "center": (0, 0.5), "right": (0, 1.0),
    "bottom": (1, 0.0), "middle": (1, 0.5), "top": (1, 1.0),
}  # fmt: skip


@dataclass(frozen=True)
class Unit:
    """整列で一緒に動かすもの。1つの図形か、1つのグループ。"""

    ids: frozenset[int]
    shapes: tuple[Shape, ...]  # 位置の基準にする図形

    @property
    def is_symbol(self) -> bool:
        return len(self.shapes) == 1 and isinstance(self.shapes[0], SymbolShape)

    def span(self, axis: int) -> tuple[float, float]:
        frames = [s.frame for s in self.shapes]
        return min(f[axis] for f in frames), max(f[axis + 2] for f in frames)

    def middle(self, axis: int) -> float:
        # 記号は、端子がそろうように、見た目の範囲ではなく中心で合わせる
        return self.shapes[0].center[axis] if self.is_symbol else sum(self.span(axis)) / 2


def movable(doc: Document, ids: Collection[int]) -> list[Unit]:
    """整列で動かす図形とグループ。

    図形に付いている文字と寸法、つながっている配線は、付いて動くので含めない。
    """
    attached = doc.texts_in(ids)
    units: dict[frozenset[int], list[Shape]] = {}
    for s in doc.shapes:
        if s.id not in ids or isinstance(s, WireShape):
            continue
        if not s.is_note or isinstance(s, TextShape) and s.id not in attached:
            family = doc.family(s.id)
            # グループの一部だけを選んでいるときは、1つずつ並べる
            units.setdefault(family if family <= ids else frozenset({s.id}), []).append(s)
    return [Unit(key, tuple(shapes)) for key, shapes in units.items()]


def _on_grid(v: float, grid: float | None) -> float:
    """記号の端子が格子から外れないように、中心を格子にそろえる。"""
    return round(round(v / grid) * grid, 9) if grid else v


def aligned(doc: Document, units: Sequence[Unit], to: str, grid: float | None) -> Document:
    """図形の端か中央をそろえる。"""
    axis, at = ALIGNMENTS[to]
    spans = [u.span(axis) for u in units]
    low, high = min(a for a, _ in spans), max(b for _, b in spans)
    if at != 0.5:
        shifts = [low - a if at == 0 else high - b for a, b in spans]
        return _shifted(doc, units, axis, shifts, grid)
    middles = [u.middle(axis) for u in units]
    goal = (low + high) / 2
    if all(u.is_symbol for u in units):
        goal = (min(middles) + max(middles)) / 2
        goal = _on_grid(goal, grid)
    return _shifted(doc, units, axis, [goal - m for m in middles], grid)


def distributed(doc: Document, units: Sequence[Unit], axis: int, grid: float | None) -> Document:
    """両端の図形は動かさずに、図形どうしのすき間を等しくする。記号だけなら、中心の間隔をそろえる。"""
    order = sorted(units, key=lambda u: (u.middle(axis), min(u.ids)))
    if all(u.is_symbol for u in order):
        first, last = order[0].middle(axis), order[-1].middle(axis)
        step = (last - first) / (len(order) - 1)
        shifts = [_on_grid(first + step * i, grid) - u.middle(axis) for i, u in enumerate(order)]
        shifts[0] = shifts[-1] = 0.0
        return _shifted(doc, order, axis, shifts, grid)
    spans = [u.span(axis) for u in order]
    room = spans[-1][1] - spans[0][0] - sum(b - a for a, b in spans)
    gap = room / (len(order) - 1)
    shifts, at = [], spans[0][0]
    for a, b in spans:
        shifts.append(at - a)
        at += b - a + gap
    shifts[-1] = 0.0
    return _shifted(doc, order, axis, shifts, grid)


def _shifted(
    doc: Document, units: Sequence[Unit], axis: int, shifts: Sequence[float], grid: float | None
) -> Document:
    for u, d in zip(units, shifts):
        if abs(d) > 1e-9:
            motion = Motion(shift=complex(d, 0) if axis == 0 else complex(0, d))
            doc = moved(doc, u.ids, motion, grid).apply(doc)
    return doc


def copied(doc: Document, ids: Collection[int]) -> Document:
    """図形と、その中央などに付いている文字だけの図面。グループは、全体を選んだものだけを残す。"""
    chosen = set(ids) | doc.texts_in(ids)
    return replace(
        doc,
        shapes=tuple(s for s in doc.shapes if s.id in chosen),
        sheet=replace(doc.sheet, size="none"),
        groups=tuple(g for g in doc.live_groups if g <= chosen),
    )


def pasted(doc: Document, source: Document, shift: float) -> Document:
    """sourceの図形を、右下へずらして加える。記号の名前には、新しい番号を付ける。"""
    ids = {s.id: doc.next_id + i for i, s in enumerate(source.shapes)}
    for s in source.shapes:
        s = s.moved(shift, -shift)
        if s.is_note:
            s = replace(s, unit=doc.sheet.unit)
        if isinstance(s, SymbolShape):
            s = replace(s, label=following(doc, s.label))
        doc = doc.add(s)
    groups = (frozenset(ids[i] for i in g) for g in source.live_groups)
    return replace(doc, groups=(*doc.live_groups, *groups))
