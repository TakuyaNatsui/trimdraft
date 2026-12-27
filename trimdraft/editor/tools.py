"""マウス操作を図形の作成・選択・移動に変換するツール。

ツールは画面の方式に依存しない。座標はすべて図面上のmmで受け取る。
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, ClassVar

from ..geometry import TOL, BBox, Line, Motion, Point, bbox_of, dist, intersections
from ..model import (
    ArcShape,
    Change,
    CircleShape,
    LineShape,
    PresetShape,
    RectShape,
    Shape,
    ShapeError,
    SymbolShape,
    TextShape,
    WireShape,
    moved,
    polar,
    reconnected,
    reshaped,
)
from .inputs import BOX, DIAMETER, POLAR, RADIAL, RADIUS, ArcEndInputs, Field, Inputs, arc_turn
from .snap import Snap, find_snap

if TYPE_CHECKING:
    from .editor import Editor

# 画面上の距離 [px]
SNAP_PX = 10.0
GRIP_PX = 7.0
DRAG_PX = 4.0
ROTATE_PX = 24.0  # 図形の上端から回転用のつまみまで


@dataclass(frozen=True)
class Pointer:
    point: Point
    px: float  # 画面の1pxに相当する図面上の長さ [mm]
    shift: bool = False
    ctrl: bool = False


@dataclass
class Overlay:
    """操作中だけ表示する補助表示。"""

    preview: Sequence[Shape] = ()
    erase: Sequence[Shape] = ()  # クリックすると消える部分
    dimmed: frozenset[int] = frozenset()  # 薄く表示する移動・変形元の図形
    snap: Snap | None = None
    marquee: tuple[Point, Point] | None = None
    grips: Sequence[tuple[Point, str]] = ()  # 種類は size / adjust / handle / rotate
    stems: Sequence[tuple[Point, Point]] = ()  # 曲線の点と、そのハンドルの先
    label: str = ""
    dots: Sequence[tuple[Point, str]] | None = None  # 接続点が変わるときの、変わった後の点


class Tool:
    name: ClassVar[str]
    hint: str = ""
    live: ClassVar[bool] = False  # 入力欄の値を、入力している途中から使うか

    def __init__(self, editor: Editor) -> None:
        self.editor = editor
        self.hover: int | None = None  # カーソルの下にある図形

    def down(self, ev: Pointer) -> None: ...
    def move(self, ev: Pointer) -> None: ...
    def up(self, ev: Pointer) -> None: ...

    @property
    def hovers(self) -> frozenset[int]:
        """カーソルの下にある、一緒に選ばれる図形。"""
        return frozenset({self.hover} if self.hover else ())

    def cancel(self) -> bool:
        """操作途中なら取り消してTrueを返す。"""
        return False

    def finish(self) -> None:
        """Enterキーで、続けている操作を終える。"""

    def undo(self) -> bool:
        """「元に戻す」を操作途中の取り消しとして処理したらTrueを返す。"""
        return self.cancel()

    def fields(self) -> Sequence[Field]:
        """数値などを入力できる欄。"""
        return ()

    def set_field(self, index: int, value: float | str | None) -> None:
        """入力欄の値を変える。Noneは空欄。"""
        raise NotImplementedError

    def confirm(self) -> None:
        """入力欄でEnterを押したとき、入力した値で次へ進む。"""

    def overlay(self) -> Overlay:
        return Overlay()


# --- 作図 ---------------------------------------------------------------


def _align_45(origin: Point, p: Point) -> Point:
    """pをoriginから見て水平・垂直・45°のうち最も近い方向にそろえる。"""
    dx, dy = p[0] - origin[0], p[1] - origin[1]
    ax, ay = abs(dx), abs(dy)
    limit = math.tan(math.pi / 8)
    if ay <= ax * limit:
        return p[0], origin[1]
    if ax <= ay * limit:
        return origin[0], p[1]
    return _square(origin, p)


def _square(origin: Point, p: Point) -> Point:
    dx, dy = p[0] - origin[0], p[1] - origin[1]
    m = max(abs(dx), abs(dy))
    return origin[0] + math.copysign(m, dx), origin[1] + math.copysign(m, dy)


class DrawTool(Tool):
    """決まった数の点を指定して図形を1つ作る。

    最初の点はクリックでもドラッグ開始でもよく、ドラッグなら離した位置が2点目になる。
    """

    count: ClassVar[int] = 2
    hints: ClassVar[tuple[str, ...]]
    live = True
    inputs: Inputs | None = None  # 次の点を数値で決める方法

    def __init__(self, editor: Editor) -> None:
        super().__init__(editor)
        self.points: list[Point] = []
        self.target: Snap | None = None
        self.locked: dict[int, float] = {}  # 入力した値。番号はinputsの順
        self.problem = ""  # 入力した値では作図できない理由
        self._pressed: Point | None = None
        self._last: Pointer | None = None  # 最後のカーソル位置

    def build(self, points: list[Point]) -> Shape:
        raise NotImplementedError

    def preview(self, points: list[Point]) -> Shape:
        return self.build(points)

    def constrain(self, p: Point) -> Point:
        """Shiftを押している間の位置の補正。"""
        return p

    def styled(self, shape: Shape) -> Shape:
        return shape.with_style(self.editor.style)

    @property
    def hint(self) -> str:
        return self.hints[len(self.points)]

    def _aim(self, ev: Pointer) -> Point:
        self.target = self.editor.snap(ev)
        if ev.shift and self.points:
            p = self.constrain(self.target.point)
            if p != self.target.point:
                self.target = Snap(p, None)
        return self.target.point

    def _locate(self, ev: Pointer) -> Point:
        """カーソルの位置を、入力した値を満たすように直した点。"""
        self._last = ev
        self.problem = ""
        p = self._aim(ev)
        if self.locked and self.points:
            try:
                p = self._fixed(p)
                self.target = Snap(p, None)
            except ShapeError as e:
                self.problem = str(e)
        return p

    def _fixed(self, p: Point) -> Point:
        names, values = self.inputs.names, list(self.inputs.read(self.points, p))
        for i, value in self.locked.items():
            if names[i][1] != "°" and not value > 0:
                raise ShapeError(f"{names[i][0]}は0より大きい値にしてください")
            values[i] = value
        return self.inputs.place(self.points, p, *values)

    def _put(self, ev: Pointer) -> bool:
        """カーソルの位置に点を加える。図形が完成したらTrueを返す。"""
        p = self._locate(ev)
        if self.problem:
            self.editor.message = self.problem
            return False
        done = self._add(p)
        self.locked = {}
        return done

    def fields(self):
        if not (self.points and self.inputs and self.target):
            return ()
        values = self.inputs.read(self.points, self.target.point)
        return [
            Field(name, unit, self.locked.get(i, value), i in self.locked)
            for i, ((name, unit), value) in enumerate(zip(self.inputs.names, values))
        ]

    def set_field(self, index, value):
        if value is None:
            self.locked.pop(index, None)
        else:
            self.locked[index] = value
        self._locate(self._last)

    def confirm(self):
        if self.points:
            self.down(self._last)

    def _add(self, p: Point) -> bool:
        """点を加える。図形が完成したらTrueを返す。"""
        points = [*self.points, p]
        if self.points and dist(p, self.points[-1]) <= TOL:
            return False
        if len(points) < self.count:
            self.points = points
            return False
        try:
            shape = self.build(points)
        except ShapeError as e:
            self.editor.message = str(e)
            return False
        self.points = []
        self.commit(shape)
        return True

    def commit(self, shape: Shape) -> None:
        self.editor.commit(self.editor.doc.add(self.styled(shape)))

    def down(self, ev: Pointer) -> None:
        self._put(ev)
        self._pressed = ev.point if len(self.points) == 1 else None

    def move(self, ev: Pointer) -> None:
        self._locate(ev)

    def up(self, ev: Pointer) -> None:
        pressed, self._pressed = self._pressed, None
        if pressed and dist(pressed, ev.point) > DRAG_PX * ev.px:
            self._put(ev)

    def cancel(self) -> bool:
        active = bool(self.points)
        self.points = []
        self.problem = ""
        self._pressed = None
        return active

    def overlay(self) -> Overlay:
        if self.problem:
            return Overlay(label=self.problem)
        result = Overlay(snap=self.target)
        if self.points and self.target:
            try:
                shape = self.preview([*self.points, self.target.point])
            except ShapeError:
                return result
            result.preview = [self.styled(shape)]
            result.label = shape.describe()
        return result


class LineTool(DrawTool):
    """クリックを続けると、終点を次の始点として連続で引く。"""

    name = "line"
    hints = (
        "始点をクリック、またはドラッグで線を引く",
        "終点をクリック、または数字キーで長さを入力（続けて引けます。Escで終了、Shiftで45°刻み）",
    )
    inputs = POLAR

    def __init__(self, editor: Editor) -> None:
        super().__init__(editor)
        self.chain: list[Point] = []  # 連続して引いている線の頂点

    def build(self, points):
        return LineShape(*points)

    def constrain(self, p):
        return _align_45(self.points[-1], p)

    def down(self, ev):
        if not self.points:
            super().down(ev)
            self.chain = self.points[:]
            return
        if self._put(ev):
            p = self.target.point
            self.chain.append(p)
            # 最初の点に戻ったら輪郭が閉じたとみなして終える
            if dist(p, self.chain[0]) <= TOL:
                self.chain = []
            else:
                self.points = [p]
        elif len(self.chain) > 1 and not self.problem:  # 同じ位置の2度押し（ダブルクリック）
            self.cancel()

    def undo(self):
        if len(self.chain) < 2:
            return self.cancel()
        self.editor.undo_document()
        self.chain.pop()
        self.points = [self.chain[-1]]
        return True

    def cancel(self):
        self.chain = []
        return super().cancel()

    def finish(self):
        self.cancel()


class RectTool(DrawTool):
    name = "rect"
    hints = (
        "1つ目の角をクリック、またはドラッグで矩形を描く",
        "対角の角をクリック、または数字キーで幅と高さを入力（Shiftで正方形、Escで取り消し）",
    )
    inputs = BOX

    def build(self, points):
        return RectShape.from_corners(*points)

    def constrain(self, p):
        return _square(self.points[-1], p)


class CircleTool(DrawTool):
    name = "circle"
    hints = (
        "中心をクリック、または中心からドラッグで円を描く",
        "円周が通る点をクリック、または数字キーで直径を入力（Escで取り消し）",
    )
    inputs = DIAMETER

    def build(self, points):
        return CircleShape(points[0], dist(*points))


class ArcTool(DrawTool):
    name = "arc"
    count = 3
    hints = (
        "円弧の始点をクリック",
        "円弧の終点をクリック（Shiftで45°刻み、Escで取り消し）",
        "円弧が通る点をクリック、または数字キーで半径を入力（Escで取り消し）",
    )

    @property
    def inputs(self):
        return RADIUS if len(self.points) == 2 else POLAR

    def build(self, points):
        return ArcShape.through(*points)

    def preview(self, points):
        return LineShape(*points) if len(points) == 2 else self.build(points)

    def constrain(self, p):
        return _align_45(self.points[0], p) if len(self.points) == 1 else p


class CenterArcTool(DrawTool):
    """中心、始点、終点の順に指定する円弧。終点は向きだけを使い、カーソルを回した側へ描く。"""

    name = "center_arc"
    count = 3
    hints = (
        "円弧の中心をクリック",
        "円弧の始点をクリック、または数字キーで半径と角度を入力（Shiftで45°刻み、Escで取り消し）",
        "描きたい側へ回して終点をクリック、または数字キーで角度を入力（Shiftで15°刻み、Escで取り消し）",
    )
    TURN_STEP: ClassVar[float] = 1.0  # グリッドに合わせるときの、終点の角度の刻み [°]
    TURN_STEP_SHIFT: ClassVar[float] = 15.0

    def __init__(self, editor: Editor) -> None:
        super().__init__(editor)
        self.turned = 0.0  # カーソルが始点から回った角度 [°]。左回りが正

    @property
    def inputs(self):
        return ArcEndInputs(self.turned) if len(self.points) == 2 else RADIAL

    def build(self, points):
        center, start, end = points
        turn = arc_turn(center, start, end, self.turned)
        angle = math.atan2(start[1] - center[1], start[0] - center[0])
        return ArcShape(center, dist(center, start), angle, math.radians(turn))

    def preview(self, points):
        return LineShape(*points) if len(points) == 2 else self.build(points)

    def constrain(self, p):
        if len(self.points) == 1:
            return _align_45(self.points[0], p)
        return self._at_step(p, self.TURN_STEP_SHIFT)

    def _at_step(self, p: Point, step: float) -> Point:
        """始点と同じ円の上で、中心から見た角度がstepの倍数になる点。"""
        center, start = self.points
        turn = math.degrees(math.atan2(p[1] - center[1], p[0] - center[0]))
        return polar(center, dist(center, start), round(turn / step) * step)

    def _aim(self, ev):
        p = super()._aim(ev)
        if len(self.points) == 2:
            if self.target.kind == "grid" and not ev.shift:
                p = self._at_step(ev.point, self.TURN_STEP)
                self.target = Snap(p, None)
            self._follow(p)
        return p

    def _follow(self, p: Point) -> None:
        """カーソルがどちら回りに動いたかを覚える。1周を超えたら、同じ向きで始点から数え直す。"""
        if dist(p, self.points[0]) <= TOL:
            return
        now = arc_turn(*self.points, p, 1.0)
        self.turned += math.remainder(now - self.turned, 360)
        if abs(self.turned) >= 360:
            self.turned -= math.copysign(360, self.turned)

    def _fixed(self, p):
        if len(self.points) == 1:
            return super()._fixed(p)
        ((index, value),) = self.locked.items()
        return self.inputs.placed(self.points, index, value)

    def set_field(self, index, value):
        if len(self.points) == 2:
            self.locked = {}  # 終点の角度と中心角は、後から入力した方だけを使う
        super().set_field(index, value)

    def _add(self, p):
        done = super()._add(p)
        if len(self.points) < 2:
            self.turned = 0.0
        return done

    def cancel(self):
        self.turned = 0.0
        return super().cancel()


# --- 選択・移動・変形 -----------------------------------------------------


@dataclass
class _Drag:
    mode: str  # move / grip / rotate / marquee
    origin: Point
    active: bool = False  # 一定以上動かして、クリックではなくドラッグになったか
    hit: frozenset[int] = frozenset()  # 動かさずに離したときに選ぶ図形
    grip: int = 0
    anchor: Point | None = None  # 移動時に吸着させる、図形側の点
    offset: Point = (0.0, 0.0)  # つかんだ場所から、吸着させる点までの差
    base: frozenset[int] = frozenset()  # 囲み選択を始める前の選択
    corner: Point | None = None
    snap: Snap | None = None
    change: Change = Change()  # 移動・変形の結果
    label: str = ""


class SelectTool(Tool):
    name = "select"
    TURN_STEP: ClassVar[float] = 1.0  # 回転の刻み [°]
    TURN_STEP_SHIFT: ClassVar[float] = 15.0

    def __init__(self, editor: Editor) -> None:
        super().__init__(editor)
        self.drag: _Drag | None = None
        self._hovers: frozenset[int] = frozenset()

    @property
    def hint(self) -> str:
        selected = self._selected()
        if len(selected) == 1 and selected[0].stems:
            return "丸いハンドルのドラッグで曲がり方を変更（Shiftを押すと、滑らかな点と角を切り替え）"
        return "クリックで選択、ドラッグで移動か囲み選択（左へ囲むと触れた図形も選択）"

    def _grips(self) -> list[tuple[Point, str]]:
        """変形用のつまみは、選択が1つだけのときに限って出す。回転用のつまみは最後に加える。"""
        shapes, turnable = self._selected(), self._turnable()
        result: list[tuple[Point, str]] = []
        if len(shapes) == 1:
            result = [(p, shapes[0].grip_kind(i)) for i, p in enumerate(shapes[0].grips)]
            if isinstance(shapes[0], (LineShape, CircleShape, WireShape)):  # 回す必要がない
                return result
        if turnable:
            result.append((self._rotate_grip(turnable), "rotate"))
        return result

    def _rotate_grip(self, shapes: Sequence[Shape]) -> Point:
        """図形の上側の、少し離れた位置。傾けた図形では、一緒に傾く。"""
        gap = ROTATE_PX * self.editor.px
        if len(shapes) == 1 and isinstance(shapes[0], PresetShape):
            (cx, cy), (x, y) = shapes[0].center, shapes[0].grips[6]
            k = 1 + gap / dist((cx, cy), (x, y))
            return cx + (x - cx) * k, cy + (y - cy) * k
        x0, _, x1, y1 = bounds_of(shapes)
        return (x0 + x1) / 2, y1 + gap

    def _selected(self) -> list[Shape]:
        ed = self.editor
        return [s for s in ed.doc.shapes if s.id in ed.selection]

    def _turnable(self) -> list[Shape]:
        """寸法と中心線を除いた、選択中の図形。"""
        return [s for s in self._selected() if s.turnable]

    def _moving(self) -> frozenset[int]:
        """選択中の図形と、付いて動く配線。"""
        ids, wires_on = self.editor.selection, self.editor.doc.wires_on
        return ids.union(*(wires_on.get(i, ()) for i in ids))

    def fields(self):
        """選んだ図形の寸法。"""
        shapes = self._selected()
        if len(shapes) != 1 or self.drag:
            return ()
        return [Field(*measure) for measure in shapes[0].measures]

    def set_field(self, index, value):
        if value is None:
            return
        ed = self.editor
        (shape,) = self._selected()
        new = shape.with_measure(index, value)
        if new != shape:
            ed.commit(reshaped(ed.doc, new, ed.grid).apply(ed.doc))
            if isinstance(new, TextShape):
                ed.text_height = new.height

    def down(self, ev: Pointer) -> None:
        ed = self.editor
        self.hover, self._hovers = None, frozenset()
        self.drag = None
        near = [
            # 重なっているときは、形を調整するつまみを優先する
            (round(d / ev.px), kind != "adjust", i, kind)
            for i, (g, kind) in enumerate(self._grips())
            if (d := dist(ev.point, g)) <= GRIP_PX * ev.px
        ]
        if near:
            _, _, i, kind = min(near)
            self.drag = _Drag("rotate" if kind == "rotate" else "grip", ev.point, grip=i)
            return
        additive = ev.shift or ev.ctrl
        hit, chosen, target = self._pick(ev)
        if hit is None:
            if not additive:
                ed.selection = frozenset()
                ed.first_pick = None
            self.drag = _Drag("marquee", ev.point, base=ed.selection)
            return
        held = chosen <= ed.selection
        if not ed.selection or not (additive or held):
            ed.first_pick = hit
        if additive and held:
            ed.selection -= chosen
            return
        if not held:
            ed.selection = ed.selection | chosen if additive else chosen
        self.drag = _Drag("move", ev.point, hit=frozenset() if additive else target)
        selected = self._selected()
        if len(selected) == 1 and isinstance(selected[0], TextShape):  # 図形の中央などに合わせる
            self.drag.anchor = x, y = selected[0].at
            self.drag.offset = x - ev.point[0], y - ev.point[1]
        elif ed.object_snap:
            figures = [s for s in selected if not s.is_note]
            snap = find_snap(figures, ev.point, SNAP_PX * ev.px, None)
            self.drag.anchor = snap.point if snap.kind else None

    def _pick(self, ev: Pointer) -> tuple[int | None, frozenset[int], frozenset[int]]:
        """カーソルの下の図形、押したときに選ぶ図形、クリックだけで終わったときに選ぶ図形。

        図形の中に書いた文字は、その図形の一部として扱う。図形がすでに選ばれているときに
        クリックすると、文字だけを選ぶ。グループも同じように、選ばれているときにクリックすると、
        中の1つだけを選ぶ。その後は、同じグループのほかの図形も1つずつ選べる。
        """
        ed = self.editor
        hit = ed.pick(ev, inside=True)
        if hit is None:
            return None, frozenset(), frozenset()
        holder = ed.doc.holder(hit) if hit not in ed.selection else None
        body = holder or hit
        family = ed.doc.family(body)
        if len(family) > 1 and not (ed.selection and ed.selection < family):
            return body, family, frozenset({body}) if ed.selection == family else family
        inner = hit if holder in ed.selection else body
        return body, frozenset({body}), frozenset({inner})

    @property
    def hovers(self):
        return self._hovers

    def move(self, ev: Pointer) -> None:
        d = self.drag
        if d is None:
            self.hover, self._hovers, _ = self._pick(ev)
            return
        if not d.active and dist(ev.point, d.origin) <= DRAG_PX * ev.px:
            return
        d.active = True
        if d.mode == "move":
            self._drag_move(d, ev)
        elif d.mode == "grip":
            self._drag_grip(d, ev)
        elif d.mode == "rotate":
            self._drag_rotate(d, ev)
        else:
            self._drag_marquee(d, ev)

    def up(self, ev: Pointer) -> None:
        d = self.drag
        if d is None:
            return
        self.move(ev)
        self.drag = None
        if d.active:
            if d.change.ids:
                self.editor.commit(d.change.apply(self.editor.doc))
        elif d.hit:
            # 複数選択中に1つをクリックしたら、その図形だけの選択にする
            self.editor.selection = d.hit
            if self.editor.first_pick not in d.hit:
                self.editor.first_pick = min(d.hit)

    def _drag_move(self, d: _Drag, ev: Pointer) -> None:
        ed = self.editor
        if d.anchor:
            aim = ev.point[0] + d.offset[0], ev.point[1] + d.offset[1]
            d.snap = ed.snap(replace(ev, point=aim), exclude=self._moving())
            dx, dy = d.snap.point[0] - d.anchor[0], d.snap.point[1] - d.anchor[1]
        else:
            # つかんだ場所に特徴点がなければ、移動量をグリッド間隔にそろえる
            delta = ev.point[0] - d.origin[0], ev.point[1] - d.origin[1]
            dx, dy = find_snap((), delta, 0, ed.grid).point
        if ev.shift:
            dx, dy = (dx, 0.0) if abs(dx) >= abs(dy) else (0.0, dy)
            d.snap = None
        still = not (dx or dy)
        d.change = Change() if still else moved(ed.doc, ed.selection, Motion(shift=complex(dx, dy)), ed.grid)
        d.label = f"移動 X {dx:.2f}  Y {dy:.2f}"

    def _drag_grip(self, d: _Drag, ev: Pointer) -> None:
        ed = self.editor
        (shape,) = self._selected()
        if shape.grip_kind(d.grip) == "adjust":
            # 図形の中の細かい調整なので、グリッドより細かく動かせるようにする
            d.snap = Snap(find_snap((), ev.point, 0, ed.grid_size / 5).point, None)
            if not ed.grid_snap:
                d.snap = Snap(ev.point, None)
        elif isinstance(shape, WireShape):
            joint = ed.joint(ev.point, ev.px, exclude=ed.selection) if d.grip < 2 else None
            d.snap = joint or find_snap((), ev.point, 0, ed.grid)
        else:
            d.snap = ed.snap(ev, exclude=self._moving())
            if ev.shift and d.grip < 4 and isinstance(shape, (RectShape, PresetShape)):
                fixed, corner = shape.grips[(d.grip + 2) % 4], shape.grips[d.grip]
                d.snap = Snap(_on_diagonal(fixed, corner, d.snap.point), None)
        try:
            if isinstance(shape, WireShape) and d.grip < 2:
                new = reconnected(ed.doc, shape, d.grip, d.snap.point, ed.grid)
            else:
                move = shape.with_grip_shifted if ev.shift else shape.with_grip
                new = move(d.grip, d.snap.point)
        except ShapeError:
            return  # 大きさ0などになる位置では、直前の形を保つ
        d.change = reshaped(ed.doc, new, ed.grid) if new != shape else Change()
        d.label = new.describe()

    def _drag_rotate(self, d: _Drag, ev: Pointer) -> None:
        ed, shapes = self.editor, self._turnable()
        pivot = pivot_of(shapes, ed.grid)
        if dist(ev.point, pivot) <= DRAG_PX * ev.px:
            return
        now, before = (
            math.degrees(math.atan2(p[1] - pivot[1], p[0] - pivot[0])) for p in (ev.point, d.origin)
        )
        # 傾きを持つ図形は、回した後の傾きが切りのよい角度になるようにする
        single = len(shapes) == 1 and isinstance(shapes[0], (PresetShape, SymbolShape, TextShape))
        base = math.degrees(shapes[0].angle) if single else 0.0
        step = self.TURN_STEP_SHIFT if ev.shift else self.TURN_STEP
        if not ev.shift and any(isinstance(s, (SymbolShape, WireShape)) for s in shapes):
            step = 90.0  # 配線が斜めにならないようにする
        turn = math.remainder(round((base + now - before) / step) * step - base, 360)
        motion = Motion.about(pivot, math.radians(turn))
        d.change = moved(ed.doc, ed.selection, motion, ed.grid) if turn else Change()
        d.label = f"回転 {turn:.4g}°"

    def _drag_marquee(self, d: _Drag, ev: Pointer) -> None:
        d.corner = ev.point
        box = bbox_of((d.origin, ev.point))
        crossing = ev.point[0] < d.origin[0]
        doc = self.editor.doc
        found = {s.id for s in doc.shapes if in_marquee(s, box, crossing)}
        # グループは、囲み方に応じて、1つでも触れるか、すべてが枠に入れば全体を選ぶ
        whole = (family for family in doc.families(found) if crossing or family <= found)
        self.editor.selection = d.base.union(*whole)

    def cancel(self) -> bool:
        d, self.drag = self.drag, None
        if d and d.mode == "marquee":
            self.editor.selection = d.base
        return bool(d and d.active)

    def overlay(self) -> Overlay:
        d = self.drag
        if d is None or not d.active:
            selected = self._selected()
            return Overlay(grips=self._grips(), stems=selected[0].stems if len(selected) == 1 else ())
        if d.mode == "marquee":
            return Overlay(marquee=(d.origin, d.corner))
        doc = self.editor.doc
        return Overlay(
            preview=d.change.shapes,
            stems=[stem for s in d.change.shapes for stem in s.stems] if d.mode == "grip" else (),
            dimmed=d.change.ids,
            snap=d.snap,
            label=d.label,
            dots=d.change.apply(doc).junctions if doc.wires else None,
        )


def bounds_of(shapes: Sequence[Shape]) -> BBox:
    boxes = [s.frame for s in shapes]
    return bbox_of([b[:2] for b in boxes] + [b[2:] for b in boxes])


def pivot_of(shapes: Sequence[Shape], grid: float | None) -> Point:
    """回転・反転の中心。"""
    if len(shapes) == 1 and not isinstance(shapes[0], WireShape):
        return shapes[0].pivot
    x0, y0, x1, y1 = bounds_of(shapes)
    center = (x0 + x1) / 2, (y0 + y1) / 2
    if any(isinstance(s, (SymbolShape, WireShape)) for s in shapes):
        return find_snap((), center, 0, grid).point  # 端子や配線が格子から外れないようにする
    return center


def _on_diagonal(fixed: Point, corner: Point, p: Point) -> Point:
    """縦横比を保って変形するときの、角の位置。"""
    dx, dy = corner[0] - fixed[0], corner[1] - fixed[1]
    k = ((p[0] - fixed[0]) * dx + (p[1] - fixed[1]) * dy) / (dx * dx + dy * dy)
    return fixed[0] + dx * k, fixed[1] + dy * k


def in_marquee(shape: Shape, box: BBox, crossing: bool) -> bool:
    """crossingなら一部でも枠に触れる図形、そうでなければ全体が枠内の図形を対象にする。"""

    def inside(p: Point) -> bool:
        return box[0] <= p[0] <= box[2] and box[1] <= p[1] <= box[3]

    b = shape.bbox
    if inside(b[:2]) and inside(b[2:]):
        return True
    if not crossing or b[0] > box[2] or b[2] < box[0] or b[1] > box[3] or b[3] < box[1]:
        return False
    x0, y0, x1, y1 = box
    corners = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
    edges = [Line(corners[i], corners[(i + 1) % 4]) for i in range(4)]
    return any(inside(c.p0) or any(intersections(c, e) for e in edges) for c in shape.curves)
