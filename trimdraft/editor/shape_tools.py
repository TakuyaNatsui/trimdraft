"""手軽に描くためのツール: 一覧の図形、矢印、折れ線、曲線、塗りつぶし。"""

from __future__ import annotations

from dataclasses import replace
from typing import ClassVar

from ..geometry import (
    SLIVER,
    TOL,
    Bezier,
    Chain,
    Line,
    Point,
    Region,
    contains,
    dist,
    faces,
    overlaps,
    signed_area,
    smooth_through,
)
from ..model import (
    CurveShape,
    Document,
    LineShape,
    Shape,
    ShapeError,
    Style,
    shape_from_chain,
    shapes_from_regions,
)
from .gallery import Item
from .inputs import BOX, POLAR
from .snap import Snap, near_box
from .tools import DRAG_PX, SNAP_PX, DrawTool, Overlay, Pointer, Tool, _align_45, _square


class ShapeTool(DrawTool):
    """一覧で選んだ図形を1つ描き、選択ツールに戻る。"""

    name = "shape"
    hints = (
        "ドラッグで範囲を囲む、または1つ目の角をクリック",
        "対角の角をクリック、または数字キーで幅と高さを入力（Shiftで縦横を同じ長さに）",
    )
    inputs = BOX

    def __init__(self, editor, key: str, item: Item) -> None:
        super().__init__(editor)
        self.key = key
        self.item = item

    def build(self, points):
        return self.item.shape(*points).simplest()

    def constrain(self, p):
        return _square(self.points[-1], p)

    def commit(self, shape):
        super().commit(shape)
        self.editor.select_last()


class ArrowTool(DrawTool):
    """終点に矢印の付いた直線を引く。"""

    name = "arrow"
    hints = (
        "始点をクリック、またはドラッグで矢印を描く",
        "矢印の先をクリック（Shiftで45°刻み、Escで取り消し）",
    )
    inputs = POLAR

    def build(self, points):
        return LineShape(*points)

    def constrain(self, p):
        return _align_45(self.points[0], p)

    def styled(self, shape):
        style = self.editor.style
        return shape.with_style(replace(style, end=_arrow(style.end)))


class DoubleArrowTool(ArrowTool):
    name = "double_arrow"

    def styled(self, shape):
        style = self.editor.style
        return shape.with_style(replace(style, start=_arrow(style.start), end=_arrow(style.end)))


def _arrow(kind: str) -> str:
    """書式で矢印の形を選んであれば、その形を使う。"""
    return "arrow" if kind == "none" else kind


class PolylineTool(DrawTool):
    """クリックした点を順に結ぶ。最初の点に戻ると、塗りつぶせる閉じた図形になる。"""

    name = "polyline"
    inputs = POLAR
    enough: ClassVar[int] = 3  # 閉じた図形にできる点の数

    @property
    def hint(self) -> str:
        if not self.points:
            return "始点をクリック"
        text = "次の点をクリック（ダブルクリックかEnterで終了"
        return text + ("、最初の点をクリックで閉じる）" if len(self.points) >= self.enough else "）")

    def constrain(self, p):
        return _align_45(self.points[-1], p)

    def join(self, points, closed: bool) -> Shape:
        around = [*points, points[0]] if closed else points
        chain = Chain(tuple(Line(p, q) for p, q in zip(around, around[1:])), closed).simplified()
        if closed and abs(signed_area(chain)) <= SLIVER * chain.length:
            raise ShapeError("点が一直線上に並んでいるため、閉じた図形になりません")
        return shape_from_chain(chain)

    def _closes(self, p) -> bool:
        return len(self.points) >= self.enough and dist(p, self.points[0]) <= TOL

    def _aim(self, ev):
        # 描いている途中の線は図面にないので、最初の点への吸着はここで行う
        if len(self.points) >= self.enough and dist(ev.point, self.points[0]) <= SNAP_PX * ev.px:
            self.target = Snap(self.points[0], "end")
            return self.points[0]
        return super()._aim(ev)

    def _add(self, p):
        # 最初の点に戻った直後のダブルクリックでは、同じ点を2回つながない
        if self.points and dist(p, self.points[-1]) <= TOL:  # ダブルクリック
            return self._complete(False)
        if self._closes(p):
            return self._complete(True)
        self.points = [*self.points, p]
        return False

    def _complete(self, closed: bool) -> bool:
        points = self.points
        if len(points) < 2:
            return False
        shape = self.join(points, closed)
        self.points = []
        self.commit(shape)
        return True

    def finish(self):
        self.cancel()

    def cancel(self):
        """描いた分は残して終える。"""
        active = bool(self.points)
        try:
            self._complete(False)
        except ShapeError as e:
            self.editor.message = str(e)
        self.points = []
        super().cancel()
        return active

    def undo(self):
        if not self.points:
            return False
        self.points = self.points[:-1]
        return True

    def overlay(self):
        if self.problem:
            return Overlay(label=self.problem)
        result = Overlay(snap=self.target)
        if self.points and self.target:
            p = self.target.point
            closed = self._closes(p)
            points = self.points if closed or dist(p, self.points[-1]) <= TOL else [*self.points, p]
            if len(points) > 1:
                try:
                    shape = self.join(points, closed)
                except ShapeError:
                    return result
                result.preview = [self.styled(shape)]
                result.label = "閉じる" if closed else LineShape(*points[-2:]).describe()
        return result


class CurveTool(PolylineTool):
    """クリックした点を通る、なめらかな曲線を描く。"""

    name = "curve"

    def join(self, points, closed):
        if len(points) < 3:
            return LineShape(*points)
        chain = Chain(tuple(smooth_through(points, closed)), closed)
        if not closed and len(chain.curves) == 1:
            return shape_from_chain(chain)
        return CurveShape(tuple(points), closed)


class BezierTool(PolylineTool):
    """点と、その前後のハンドルを置いて曲線を描く。クリックだけの点どうしは、直線で結ぶ。"""

    name = "bezier"
    enough = 2

    def __init__(self, editor) -> None:
        super().__init__(editor)
        self.handles: dict[int, Point] = {}  # 点の番号と、次の点の側へ出るハンドルの先
        self._holding = False  # 点を置いた後、ボタンを押したままか

    @property
    def hint(self) -> str:
        if not self.points:
            return "始点をクリック。そのままドラッグすると、曲線の向きになるハンドルが出ます"
        text = "次の点をクリックで角、ドラッグで滑らかな点（Enterかダブルクリックで終了"
        return text + ("、最初の点をクリックで閉じる）" if len(self.points) >= self.enough else "）")

    def join(self, points, closed):
        around = [*points, points[0]] if closed else points
        curves = []
        for i, (p, q) in enumerate(zip(around, around[1:])):
            j = (i + 1) % len(points)
            ahead, back = self.handles.get(i, p), self.handles.get(j, q)
            if ahead == p and back == q:
                curves.append(Line(p, q))
            else:
                b = Bezier(p, ahead, (2 * q[0] - back[0], 2 * q[1] - back[1]), q)
                curves += b.chain.curves
        chain = Chain(tuple(curves), closed).simplified()
        if closed and abs(signed_area(chain)) <= SLIVER * chain.length:
            raise ShapeError("囲む範囲がないため、閉じた図形になりません")
        return shape_from_chain(chain)

    def fields(self):
        return () if self._holding else super().fields()

    def down(self, ev):
        if not self.points:
            self.handles = {}
        count = len(self.points)
        self._put(ev)
        self._holding = len(self.points) > count

    def move(self, ev):
        if not self._holding:
            return super().move(ev)
        i = len(self.points) - 1
        self.handles.pop(i, None)
        p = self._aim(ev)
        if dist(ev.point, self.points[i]) > DRAG_PX * ev.px and dist(p, self.points[i]) > TOL:
            self.handles[i] = p

    def up(self, ev):
        if self._holding:
            self.move(ev)
            self._holding = False
            self._locate(ev)

    def confirm(self):
        super().confirm()
        self._holding = False

    def undo(self):
        self._holding = False
        active = super().undo()
        self.handles.pop(len(self.points), None)
        return active

    def cancel(self):
        self._holding = False
        return super().cancel()

    def overlay(self):
        if not self._holding:
            result = super().overlay()
        else:
            result = Overlay(snap=self.target)
            if len(self.points) > 1:
                result.preview = [self.styled(self.join(self.points, False))]
        i = len(self.points) - 1
        if tip := self.handles.get(i) if self.points else None:
            x, y = p = self.points[i]
            result.stems = [(p, tip), (p, (2 * x - tip[0], 2 * y - tip[1]))]
        return result


class PaintTool(Tool):
    """クリックした位置を囲む図形を塗る。図形がなければ、線で囲まれた部分を塗る。"""

    name = "paint"
    hint = "塗る範囲の内側をクリック（Shiftで、線で仕切られた部分だけを塗る）"
    item = "fill"  # 変える書式の項目
    request = "塗りの色を選んでください"
    by_lines = False  # Shiftを押さないときに、線で仕切られた部分だけを対象にするか

    @property
    def value(self) -> str | None:
        return getattr(self.editor.paint, self.item)

    @property
    def erases(self) -> bool:
        return self.value in (None, "none")

    def __init__(self, editor) -> None:
        super().__init__(editor)
        self.result: Shape | None = None
        self._faces: tuple[Document, list[Region]] | None = None

    def _enclosing(self, ev: Pointer) -> Shape | None:
        """塗る対象になる、閉じた図形。手前の塗りに隠れた図形は選ばない。"""
        found: list[tuple[float, Shape]] = []
        for s in reversed(self.editor.doc.shapes):
            if s.closed and near_box(s.bbox, ev.point, 0) and contains(s.faces, ev.point):
                found.append((_area(s), s))
                if s.style.fill:
                    break
        return min(found, key=lambda f: f[0])[1] if found else None

    def _partition(self, ev: Pointer) -> Shape | None:
        """線で仕切られた、カーソルを含む部分。"""
        ed = self.editor
        if self._faces is None or self._faces[0] is not ed.doc:
            self._faces = ed.doc, faces(ed.boundaries())
        for region in self._faces[1]:
            if contains([loop.chain for loop in region], ev.point):
                return shapes_from_regions([region], ())[0]
        return None

    def _aim(self, ev: Pointer) -> tuple[Shape, bool] | None:
        """塗った後の図形と、それが新しく加わる図形か。"""
        shape = None if ev.shift != self.by_lines else self._enclosing(ev)
        if shape is None:
            part = self._partition(ev)
            if part is None:
                return None
            under = self._enclosing(ev)
            # ちょうど同じ範囲の図形があれば、新しく加えずに、その書式を変える
            if under is None or abs(_area(under) - _area(part)) > 1e-4:
                style = Style() if self.erases else Style(stroke=None, **{self.item: self.value})
                return part.with_style(style), True
            shape = under
        return replace(shape, style=replace(shape.style, **{self.item: self.value})), False

    def move(self, ev: Pointer) -> None:
        target = self._aim(ev)
        self.result = target[0] if target and not self.erases else None
        self.hover = target[0].id if target and not target[1] else None

    def down(self, ev: Pointer) -> None:
        ed = self.editor
        target = self._aim(ev)
        if target is None:
            ed.message = "線で囲まれた範囲がありません"
            return
        shape, new = target
        if new:
            if self.erases:
                ed.message = self.request
            else:
                ed.commit(ed.doc.add(shape, self._depth(shape, ev)))
        elif shape.style.stroke is None and not shape.style.filled:
            ed.commit(ed.doc.remove([shape.id]))  # 塗りだけの図形は、塗りを消すと何も残らない
        elif ed.doc.get(shape.id) != shape:
            ed.commit(ed.doc.update([shape]))
        self.move(ev)

    def _depth(self, shape: Shape, ev: Pointer) -> int:
        """囲んでいる線よりは奥、すでにある塗りよりは手前になる重なり順。"""
        above = 0
        points = [c.point(0.5) for c in shape.curves]
        shapes = self.editor.doc.shapes
        depth = len(shapes)
        for i, s in reversed(list(enumerate(shapes))):
            if not overlaps(s.bbox, shape.bbox, SLIVER):
                continue
            if s.style.stroke and any(s.distance(p) <= 1e-3 for p in points):
                depth = i
            if s.style.fill and not above and contains(s.faces, ev.point):
                above = i + 1
        return max(depth, above)

    def cancel(self) -> bool:
        self.result = self.hover = None
        return False

    def overlay(self) -> Overlay:
        return Overlay(preview=[self.result] if self.result else ())


class HatchTool(PaintTool):
    """塗りの代わりに、断面を示す斜線（ハッチング）を入れる。"""

    name = "hatch"
    hint = "ハッチングを入れる範囲の内側をクリック（Shiftで、中の線を無視して図形全体に入れる）"
    item = "hatch"
    by_lines = True
    request = "ハッチングの種類を選んでください"


def _area(shape: Shape) -> float:
    outer, *holes = (abs(signed_area(c)) for c in shape.faces)
    return outer - sum(holes)
