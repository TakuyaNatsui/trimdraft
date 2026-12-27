import json
import unittest

from trimdraft.model import CircleShape, Document, DocumentError, LineShape, RectShape, TextShape

from .test_editor import EditorCase


class GroupTest(EditorCase):
    """横に並んだ4つの矩形。1から3をグループにする。"""

    def setUp(self):
        super().setUp()
        self.load(*(RectShape((40 * i, 0), 20, 10) for i in range(4)))
        self.select(1, 2, 3)
        self.send("group")

    def select(self, *ids):
        self.send("tool", name="select")
        self.ed.selection = frozenset(ids)

    @property
    def selected(self):
        return sorted(self.ed.selection)

    @property
    def groups(self):
        return [sorted(g) for g in self.ed.doc.live_groups]

    def test_click_selects_whole_group_then_one_member(self):
        self.assertEqual(self.groups, [[1, 2, 3]])
        self.send("escape")
        self.click(0, 3)
        self.assertEqual(self.selected, [1, 2, 3])
        self.assertEqual(self.ed.state()["info"], "グループ（3個）を選択")
        self.click(40, 3)  # もう一度クリックすると、その1つ
        self.assertEqual(self.selected, [2])
        self.click(80, 3)  # 同じグループの中では、続けて1つずつ選べる
        self.assertEqual(self.selected, [3])
        self.click(120, 3)
        self.assertEqual(self.selected, [4])
        self.click(80, 3)
        self.assertEqual(self.selected, [1, 2, 3])

    def test_hover_shows_what_will_be_selected(self):
        self.send("escape")
        self.at("move", 0, 3)
        self.assertEqual(self.ed.state()["hovers"], [1, 2, 3])
        self.at("move", 120, 3)
        self.assertEqual(self.ed.state()["hovers"], [4])

    def test_shift_click_toggles_group(self):
        self.send("escape")
        self.click(120, 3)
        self.click(0, 3, shift=True)
        self.assertEqual(self.selected, [1, 2, 3, 4])
        self.click(40, 3)  # ほかも選んでいれば、クリックではグループ全体になる
        self.assertEqual(self.selected, [1, 2, 3])
        self.click(40, 3, shift=True)
        self.assertEqual(self.selected, [])

    def test_drag_moves_group_or_member(self):
        self.send("escape")
        self.drag((0, 3), (0, 23))
        self.assertEqual([s.corner[1] for s in self.shapes], [20, 20, 20, 0])
        self.click(0, 23)
        self.drag((0, 23), (0, 43))
        self.assertEqual([s.corner[1] for s in self.shapes], [40, 20, 20, 0])
        self.assertEqual(self.groups, [[1, 2, 3]])

    def test_marquee(self):
        self.send("escape")
        self.drag((-5, -5), (70, 20))  # 右へ: 全体が入らなければ選ばない
        self.assertEqual(self.selected, [])
        self.drag((-5, -5), (110, 20))
        self.assertEqual(self.selected, [1, 2, 3])
        self.drag((10, 20), (-5, 5))  # 左へ: 1つに触れれば全体
        self.assertEqual(self.selected, [1, 2, 3])

    def test_nested_group_and_ungroup(self):
        self.select(1, 4)  # 一部だけ選んでいても、グループ全体を入れる
        self.send("group")
        self.assertEqual(self.groups, [[1, 2, 3, 4], [1, 2, 3]])
        self.assertEqual(self.selected, [1, 2, 3, 4])
        self.send("ungroup")
        self.assertEqual(self.groups, [[1, 2, 3]])
        self.send("ungroup")
        self.assertEqual((self.groups, self.selected), ([], [1, 2, 3, 4]))
        self.send("ungroup")
        self.assertIn("なっていません", self.ed.message)
        for _ in range(3):
            self.send("undo")
        self.assertEqual(self.groups, [[1, 2, 3]])

    def test_messages_and_buttons(self):
        state = self.ed.state()
        self.assertEqual((state["canGroup"], state["canUngroup"]), (False, True))
        self.send("group")
        self.assertIn("すでに", self.ed.message)
        self.select(4)
        self.send("group")
        self.assertIn("2つ以上", self.ed.message)
        self.select(3, 4)
        self.assertTrue(self.ed.state()["canGroup"])
        self.assertEqual(self.groups, [[1, 2, 3]])

    def test_edited_members_stay_in_group(self):
        self.send("explode")
        self.assertEqual(len(self.groups[0]), 12)
        self.send("undo")
        self.ed.commit(self.ed.doc.add(LineShape((50, -5), (50, 15))))
        self.tool("trim")
        self.click(55, 0)  # 矩形2の下辺の右半分
        self.assertEqual(self.groups, [[1, 2, 3]])
        self.ed.commit(self.ed.doc.add(LineShape((75, 5), (105, 5))))
        self.select(3, 6)  # 矩形3を、上下に分ける
        self.send("split")
        self.assertEqual(self.groups, [[1, 2, 3, 7]])

    def test_group_of_one_disappears(self):
        self.select(1, 2)
        self.send("delete")
        self.assertEqual(self.groups, [])
        self.assertNotIn("groups", json.loads(self.ed.export()))
        self.send("undo")
        self.assertEqual(self.groups, [[1, 2, 3]])

    def test_copy_makes_another_group(self):
        self.send("duplicate")
        self.assertEqual(self.groups, [[1, 2, 3], [5, 6, 7]])
        self.assertEqual(self.selected, [5, 6, 7])
        self.send("cut")
        self.assertEqual(self.groups, [[1, 2, 3]])
        self.send("paste")
        self.assertEqual([len(g) for g in self.groups], [3, 3])
        self.select(1, 2)  # 一部だけなら、グループにはしない
        self.send("duplicate")
        self.assertEqual(len(self.groups), 2)

    def test_align_moves_group_as_one(self):
        self.ed.commit(self.ed.doc.update([self.ed.doc.get(2).moved(0, 30), self.ed.doc.get(4).moved(0, 7)]))
        self.select(1, 2, 3, 4)
        self.send("align", to="top")
        self.assertEqual([s.corner[1] for s in self.shapes], [0, 30, 0, 30])
        self.send("distribute", axis="x")
        self.assertIn("3つ以上", self.ed.message)
        self.select(1, 2)  # グループの中だけなら、1つずつそろえる
        self.send("align", to="bottom")
        self.assertEqual([s.corner[1] for s in self.shapes], [0, 0, 0, 30])

    def test_text_in_member(self):
        self.load(RectShape((0, 0), 20, 10), TextShape((10, 5), "A", align="center"), CircleShape((50, 0), 5))
        self.select(1, 3)
        self.send("group")
        self.assertEqual(self.groups, [[1, 2, 3]])  # 中に書いた文字も入る
        self.at("double", 0, 3)
        self.send("escape")
        self.send("escape")
        self.click(10, 5)
        self.assertEqual(self.selected, [1, 2, 3])

    def test_saved_groups(self):
        self.select(1, 4)
        self.send("group")
        data = json.loads(self.ed.export())
        self.assertEqual(data["groups"], [[1, 2, 3, 4], [1, 2, 3]])
        self.assertEqual(Document.from_json(json.dumps(data)).live_groups, self.ed.doc.live_groups)
        for bad in (1, [1], [[1, 9]], [["1", 2]], [[True, 2]], [[1, 2], [2, 3]], [[[1], 2]]):
            with self.assertRaises(DocumentError, msg=bad):
                Document.from_json(json.dumps(data | {"groups": bad}))
        del data["groups"]
        self.assertEqual(Document.from_json(json.dumps(data)).live_groups, ())


if __name__ == "__main__":
    unittest.main()
