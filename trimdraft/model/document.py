"""図面1枚分のデータと、JSON形式での保存・読込。"""

from __future__ import annotations

import json
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from functools import cached_property

from ..geometry import TOL, BBox, Motion, Point, bbox_of, overlaps
from . import links
from .notes import Dimension, Note
from .shapes import ArcShape, CircleShape, Shape, ShapeError, shape_from_dict
from .sheet import Sheet
from .style import inherited
from .texts import TextShape
from .wires import WireShape

FORMAT = "trimdraft"
OLD_FORMATS = ("drawtool",)  # 改名する前の名前。読み込みだけできる
VERSION = 1


# 注記が付いている図形のidと、注記のそれぞれの点が、その図形の何番目の点にあるか（なければ-1）
_Contact = tuple[int, list[int]]


class DocumentError(ValueError):
    """図面ファイルとして読めない。"""


@dataclass(frozen=True)
class Document:
    """変更不可の図面。shapesは奥から手前の順。"""

    shapes: tuple[Shape, ...] = ()
    next_id: int = 1
    sheet: Sheet = Sheet()

    @cached_property
    def _index(self) -> dict[int, Shape]:
        return {s.id: s for s in self.shapes}

    @cached_property
    def ids(self) -> frozenset[int]:
        return frozenset(self._index)

    def get(self, shape_id: int) -> Shape:
        return self._index[shape_id]

    @cached_property
    def figures(self) -> tuple[Shape, ...]:
        """寸法や文字などの注記を除いた図形。"""
        return tuple(s for s in self.shapes if not s.is_note)

    @cached_property
    def outlines(self) -> tuple[Shape, ...]:
        """注記と記号を除いた、線や面として加工できる図形。"""
        return tuple(s for s in self.shapes if s.is_outline)

    @cached_property
    def wires(self) -> tuple[WireShape, ...]:
        return tuple(s for s in self.shapes if isinstance(s, WireShape))

    @cached_property
    def cells(self) -> links.Cells:
        return links.Cells(self.figures)

    @cached_property
    def wire_contacts(self) -> dict[int, tuple[list[int], list[int]]]:
        """配線ごとの、始点と終点がつながっている図形のid。"""
        return links.wire_contacts(self)

    @cached_property
    def wires_on(self) -> dict[int, set[int]]:
        """図形ごとの、つながっている配線のid。"""
        result: dict[int, set[int]] = {}
        for wire_id, ends in self.wire_contacts.items():
            for i in (*ends[0], *ends[1]):
                result.setdefault(i, set()).add(wire_id)
        return result

    @cached_property
    def junctions(self) -> list[tuple[Point, str]]:
        """接続点を描く位置と、その色。"""
        return links.junctions(self)

    @cached_property
    def content(self) -> BBox | None:
        """すべての図形の範囲。"""
        return _around([s.bbox for s in self.shapes])

    @cached_property
    def bounds(self) -> BBox | None:
        """用紙も含めた範囲。"""
        return _around([b for b in (self.content, self.sheet.bounds) if b])

    def add(self, shape: Shape, index: int | None = None) -> Document:
        """新しいidを割り当てて加える。indexは奥から数えた位置で、省略すると最前面になる。"""
        shapes = list(self.shapes)
        shapes.insert(len(shapes) if index is None else index, replace(shape, id=self.next_id))
        return replace(self, shapes=tuple(shapes), next_id=self.next_id + 1)

    def with_sheet(self, sheet: Sheet) -> Document:
        """用紙を変える。注記の大きさは、新しい尺度に合わせる。"""
        shapes = tuple(replace(s, unit=sheet.unit) if s.is_note else s for s in self.shapes)
        return replace(self, shapes=shapes, sheet=sheet)

    def raised(self, ids: Collection[int], to_front: bool) -> Document:
        """図形を、互いの重なり順は保って最前面または最背面に移す。"""
        chosen = tuple(s for s in self.shapes if s.id in ids)
        others = tuple(s for s in self.shapes if s.id not in ids)
        return replace(self, shapes=others + chosen if to_front else chosen + others)

    def update(self, shapes: Iterable[Shape]) -> Document:
        """同じidの図形を差し替える。重なり順は変えない。"""
        new = {s.id: s for s in shapes}
        return replace(self, shapes=tuple(new.get(s.id, s) for s in self.shapes))

    @cached_property
    def _contacts(self) -> dict[int, list[_Contact]]:
        """注記ごとの、付いている図形。

        点が複数の図形に重なっていれば、端点や円の中心を、矩形の中心や辺の中点より優先する。
        """
        notes = [(s, bbox_of(s.anchors)) for s in self.shapes if isinstance(s, Note)]
        result: dict[int, list[_Contact]] = {note.id: [] for note, _ in notes}
        for s in self.figures if notes else ():
            for note, box in notes:
                if overlaps(s.snap_bbox, box, TOL):
                    row = [s.spot_index(a) for a in note.anchors]
                    if max(row) >= 0:
                        result[note.id].append((s.id, row))
        for contacts in result.values():
            for i in range(max((len(row) for _, row in contacts), default=0)):
                hits = [(_is_weak(self.get(id), row[i]), row) for id, row in contacts if row[i] >= 0]
                if not all(weak for weak, _ in hits):
                    for weak, row in hits:
                        row[i] = -1 if weak else row[i]
        return result

    def followers(self, changed: Collection[Shape], motion: Motion | None = None) -> list[Shape]:
        """図形をchangedのように変えるときに、付いて動く注記。

        すべてを同じだけ動かすときは、motionを渡す。省略すると、変える前と後の図形の、
        同じ番号の点から移り先を求める。
        """
        new = {s.id: s for s in changed}
        result = []
        for note_id, contacts in self._contacts.items():
            if any(id in new for id, _ in contacts):
                note = self.get(note_id)
                moved = self._following(note, contacts, new, motion)
                if moved != note:
                    result.append(moved)
        return result

    def _following(
        self, note: Note, contacts: list[_Contact], new: Mapping[int, Shape], motion: Motion | None
    ) -> Note:
        """付いている図形が、newのように変わった後の注記。"""
        anchors = note.anchors
        still = [row for id, row in contacts if id not in new]
        if any(min(row) >= 0 for row in still):
            return note  # 動かない図形に付いているとみなす
        # それぞれの点の移り先。すべての点が1つの図形にあれば、その図形に付いているとみなす
        held = [any(row[i] >= 0 for row in still) for i in range(len(anchors))]
        targets: list[Point | None] = [None] * len(anchors)
        for id, row in contacts:
            if id not in new or len(new[id].spots) != len(self.get(id).spots):
                continue
            whole = min(row) >= 0
            for i, k in enumerate(row):
                if whole or k >= 0 and not held[i]:
                    targets[i] = motion(anchors[i]) if motion else new[id].spots[k][0]
        if not any(targets):
            return note
        if motion and all(targets):
            return note.placed(motion)
        shifts = {(q[0] - a[0], q[1] - a[1]) for a, q in zip(anchors, targets) if q}
        if len(shifts) == 1:  # どの図形にもない点は、ほかの点と一緒に平行移動する
            ((dx, dy),) = shifts
            for i, a in enumerate(anchors):
                if targets[i] is None and not held[i]:
                    targets[i] = a[0] + dx, a[1] + dy
        try:
            return note.reanchored([q or a for a, q in zip(anchors, targets)])
        except ShapeError:
            return note  # 長さが0になるなど、測れなくなる場合は動かさない

    def carried(self, ids: Collection[int], motion: Motion) -> list[Shape]:
        """idsの図形を動かすときに変わる、すべての図形。寸法は、付けた図形と一緒に動く。"""
        changed = [s.placed(motion) for s in self.figures if s.id in ids]
        notes = self.followers(changed, motion)
        done = {n.id for n in notes}
        shift = motion.shift.real, motion.shift.imag
        for n in self.shapes:
            if not isinstance(n, Note) or n.id not in ids or n.id in done:
                continue
            if isinstance(n, TextShape):
                notes.append(n.placed(motion))
            elif changed and all(id in ids for id, _ in self._contacts[n.id]):
                notes.append(n.placed(motion))  # どの図形にも付いていない
            elif motion.turn == 1 and not motion.flip:
                if isinstance(n, Dimension):
                    notes.append(n.slid(*shift))  # 測る点は動かさない
                elif not changed:
                    notes.append(n.moved(*shift))
        return changed + notes

    def texts_in(self, ids: Collection[int]) -> set[int]:
        """idsの図形の中央などに付いている文字。ほかの図形にも付いているものは除く。"""
        return {
            note_id
            for note_id, contacts in self._contacts.items()
            if contacts and all(i in ids for i, _ in contacts) and isinstance(self.get(note_id), TextShape)
        }

    def holder(self, id: int) -> int | None:
        """文字が中央に書かれている、閉じた図形。"""
        if not isinstance(self.get(id), TextShape):
            return None
        held = (
            i
            for i, (k,) in reversed(self._contacts[id])
            if k >= 0 and self.get(i).closed and self.get(i).spots[k][1] == "center"
        )
        return next(held, None)

    def substitute(self, changes: Mapping[int, Sequence[Shape]]) -> Document:
        """図形を、それぞれ0個以上の図形に置き換える。

        重なり順は変えない。1つ目が元のidを引き継ぎ、残りには新しいidを割り当てる。書式は
        元の図形から引き継ぐ。矢印は、ほかにまとめて消える図形のものも含めて、元の線の端が
        そのまま残っているところにだけ付ける。
        """
        absorbed = [i for i, new in changes.items() if not new]
        shapes: list[Shape] = []
        next_id = self.next_id
        for s in self.shapes:
            if s.id not in changes:
                shapes.append(s)
                continue
            ends = [end for i in (s.id, *absorbed) for end in _arrow_ends(self.get(i))]
            for i, new in enumerate(changes[s.id]):
                new = s.kept(new)
                new = replace(new, style=inherited(s.style, new.chains[0], ends))
                if i == 0:
                    shapes.append(replace(new, id=s.id))
                else:
                    shapes.append(replace(new, id=next_id))
                    next_id += 1
        return replace(self, shapes=tuple(shapes), next_id=next_id)

    def expanded(self, id: int, shapes: Sequence[Shape]) -> Document:
        """図形を、書式も決まったほかの図形に置き換える。すべてに新しいidを割り当てる。"""
        at = self.shapes.index(self.get(id))
        new = tuple(replace(s, id=self.next_id + i) for i, s in enumerate(shapes))
        rest = self.shapes[:at] + new + self.shapes[at + 1 :]
        return replace(self, shapes=rest, next_id=self.next_id + len(new))

    def remove(self, ids: Iterable[int]) -> Document:
        ids = set(ids)
        return replace(self, shapes=tuple(s for s in self.shapes if s.id not in ids))

    def to_json(self) -> str:
        data = {
            "format": FORMAT,
            "version": VERSION,
            "unit": "mm",
            "shapes": [s.saved() for s in self.shapes],
        }
        if sheet := self.sheet.to_dict():
            data["sheet"] = sheet
        return json.dumps(data, ensure_ascii=False, indent=1)

    @classmethod
    def from_json(cls, text: str) -> Document:
        try:
            data = json.loads(text)
        except (ValueError, RecursionError):
            raise DocumentError("JSONとして読み取れないファイルです") from None
        if not isinstance(data, dict) or data.get("format") not in (FORMAT, *OLD_FORMATS):
            raise DocumentError("trimdraftの図面ファイルではありません")
        if data.get("version") != VERSION:
            raise DocumentError(f"未対応のファイルバージョンです: {data.get('version')!r}")
        if not isinstance(data.get("shapes"), list):
            raise DocumentError("図形の一覧がありません")
        shapes = []
        for i, item in enumerate(data["shapes"], 1):
            try:
                shapes.append(shape_from_dict(item))
            except ShapeError as e:
                raise DocumentError(f"{i}番目の図形: {e}") from None
        ids = {s.id for s in shapes}
        if len(ids) != len(shapes):
            raise DocumentError("図形のidが重複しています")
        try:
            sheet = Sheet.from_dict(data.get("sheet", {}))
        except ValueError as e:
            raise DocumentError(str(e)) from None
        return cls(tuple(shapes), max(ids, default=0) + 1).with_sheet(sheet)


def _around(boxes: Sequence[BBox]) -> BBox | None:
    return bbox_of([b[:2] for b in boxes] + [b[2:] for b in boxes]) if boxes else None


def _is_weak(s: Shape, index: int) -> bool:
    """中点や矩形の中心のように、ほかの図形の点と重なっていれば、そちらを優先する点か。"""
    kind = s.spots[index][1]
    return kind == "mid" or kind == "center" and not isinstance(s, (CircleShape, ArcShape))


def _arrow_ends(shape: Shape) -> list[tuple[Point, str]]:
    """開いた線の両端と、その矢印。"""
    if shape.closed:
        return []
    (chain,) = shape.chains
    return [(chain.p0, shape.style.start), (chain.p1, shape.style.end)]
