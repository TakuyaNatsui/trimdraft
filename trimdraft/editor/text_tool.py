"""文字を書くツール。入力そのものは画面側の入力欄で行い、終わると内容が届く。"""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from ..geometry import Point, dist
from ..model import Shape, ShapeError, TextShape
from .inputs import Field
from .snap import Snap
from .tools import Overlay, Pointer, SelectTool, Tool


class TextTool(Tool):
    name = "text"

    def __init__(self, editor) -> None:
        super().__init__(editor)
        self.draft: TextShape | None = None  # 入力中の文字。新しい文字では、idが0
        self.target: Snap | None = None

    @property
    def hint(self) -> str:
        if self.draft:
            return "文字を入力（Enterで確定、Shift+Enterで改行）"
        return "文字を書く位置か、直す文字をクリック（図形の中に書くには、選択ツールでダブルクリック）"

    @property
    def editing(self) -> dict[str, Any] | None:
        """画面側に出す入力欄の位置と内容。"""
        t = self.draft
        if t is None:
            return None
        return {
            "id": t.id, "at": t.at, "content": t.content if t.id else "", "align": t.align,
            "height": t.height * t.unit, "color": t.style.stroke,
        }  # fmt: skip

    def _hit(self, ev: Pointer) -> TextShape | None:
        shape_id = self.editor.pick(ev)
        shape = self.editor.doc.get(shape_id) if shape_id else None
        return shape if isinstance(shape, TextShape) else None

    def move(self, ev: Pointer) -> None:
        if self.draft:
            return
        hit = self._hit(ev)
        self.hover = hit.id if hit else None
        self.target = None if hit else self.editor.snap(ev)

    def down(self, ev: Pointer) -> None:
        if self.draft:
            return
        if hit := self._hit(ev):
            self.edit(hit)
            return
        snap = self.editor.snap(ev)
        self.write(snap.point, "center" if snap.kind == "center" else "left")

    def fields(self):
        if self.draft:
            return ()
        return [Field("文字の高さ", "mm", self.editor.text_height)]

    def set_field(self, index, value):
        if value is not None:
            TextShape((0.0, 0.0), "文字", value)  # 使える高さか調べる
            self.editor.text_height = value

    def edit(self, text: TextShape) -> None:
        self.draft = text
        self.hover = self.target = None

    def write(self, at: Point, align: str, background: str | None = None) -> None:
        """atに、新しい文字を書き始める。"""
        ed = self.editor
        # 内容は、入力が終わってから入れる
        draft = TextShape(at, "文字", ed.text_height, align=align, unit=ed.doc.sheet.unit)
        self.edit(draft.with_style(replace(ed.style, fill=background, hatch="none")))

    def write_in(self, shape: Shape, p: Point) -> None:
        """図形の中央に書く。すでに文字があれば、それを直す。

        開いた線では、pに近い辺の中点に、線が文字にかからないように白い背景を付けて書く。
        なめらかな曲線には辺の中点がないので、全体の長さの真ん中に書く。
        """
        if isinstance(shape, TextShape):
            self.edit(shape)
        elif shape.closed:
            doc = self.editor.doc
            held = [i for i in doc.texts_in({shape.id}) if doc.holder(i) == shape.id]
            if held:
                self.edit(doc.get(min(held)))
                return
            self.write(shape.pivot, "center")
        else:
            chain = shape.chains[0]
            middles = [q for q, kind in shape.snap_points if kind == "mid"]
            middles = middles or [chain.sub(0, chain.length / 2).p1]
            self.write(min(middles, key=lambda q: dist(p, q)), "center", "#ffffff")

    def submit(self, content: str) -> None:
        """入力を終える。文字がなければ、元の文字を消す。"""
        ed, old = self.editor, self.draft
        if old is None:
            return
        text = TextShape.cleaned(content)
        if not text.strip():
            if old.id:
                ed.commit(ed.doc.remove([old.id]))
            ed.tool = SelectTool(ed)
            return
        try:
            new = replace(old, content=text)
        except ShapeError as e:
            ed.message = str(e)  # 入力した内容を失わないように、入力を続けさせる
            return
        if not old.id:
            ed.commit(ed.doc.add(new))
            ed.select_last()
            return
        if new != old:
            ed.commit(ed.doc.update([new]))
        ed.tool = SelectTool(ed)
        ed.selection = frozenset({old.id})

    def cancel(self) -> bool:
        active, self.draft = self.draft is not None, None
        return active

    def overlay(self) -> Overlay:
        return Overlay(snap=self.target)
