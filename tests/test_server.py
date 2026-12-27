import contextlib
import http.client
import io
import json
import threading
import unittest
from unittest import mock

from trimdraft.clipboard import ClipboardError
from trimdraft.model import SYMBOLS, Document, TextShape
from trimdraft.server import AppServer


class ServerTest(unittest.TestCase):
    def setUp(self):
        self.server = AppServer(0)
        thread = threading.Thread(target=self.server.serve_forever, args=(0.01,))
        thread.start()
        self.http = http.client.HTTPConnection("127.0.0.1", self.server.port, timeout=5)
        self.addCleanup(self.server.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(self.server.shutdown)
        self.addCleanup(self.http.close)

    def request(self, method, path, body=None, headers=None):
        if isinstance(body, dict):
            body = json.dumps(body)
        self.http.request(method, path, body, headers or {})
        res = self.http.getresponse()
        self.content_type = res.headers.get_content_type()
        dxf = self.content_type == "application/dxf"
        return res.status, res.read().decode("cp932" if dxf else "utf-8")

    def event(self, **event):
        status, text = self.request("POST", "/api/event", {"event": event})
        self.assertEqual(status, 200, text)
        return json.loads(text)

    def draw_line(self):
        self.event(type="tool", name="line")
        for type, x in (("down", 0), ("move", 20), ("up", 20)):
            state = self.event(type=type, x=x, y=0, px=0.2)
        return state

    def test_static_files(self):
        for path in ("/", "/app.js", "/style.css", "/icon.svg"):
            self.assertEqual(self.request("GET", path)[0], 200)
        for path in ("/missing", "/../server.py", "/..%2fserver.py"):
            self.assertEqual(self.request("GET", path)[0], 404)

    def test_draw_save_and_reopen(self):
        self.assertEqual(len(self.draw_line()["scene"]["shapes"]), 1)
        status, saved = self.request("GET", "/api/document")
        self.assertEqual(status, 200)
        self.assertFalse(self.event(type="saved")["dirty"])

        self.assertEqual(self.event(type="new")["scene"]["shapes"], [])
        status, text = self.request("POST", "/api/document", saved)
        self.assertEqual(status, 200)
        state = json.loads(text)
        self.assertEqual(state["scene"]["shapes"][0]["loops"], [[["L", 0, 0, 20, 0]]])
        self.assertFalse(state["dirty"])

    def test_gallery_item_can_be_drawn_and_reopened(self):
        status, text = self.request("GET", "/api/gallery")
        self.assertEqual(status, 200)
        (item,) = [i for g in json.loads(text)["shapes"] for i in g["items"] if i["label"] == "円柱"][:1]
        self.event(type="style", fill="#ffff00", stroke="#ff0000")
        self.event(type="tool", name=item["tool"], item=item["item"])
        for type, x in (("down", 0), ("move", 20), ("up", 20)):
            state = self.event(type=type, x=x, y=x, px=0.2)
        before = state["scene"]["shapes"]
        self.assertEqual((before[0]["fill"], before[0]["stroke"]), ("#ffff00", "#ff0000"))
        saved = self.request("GET", "/api/document")[1]
        text = self.request("POST", "/api/document", saved)[1]
        self.assertEqual(json.loads(text)["scene"]["shapes"], before)

    def test_symbols_can_be_placed(self):
        groups = json.loads(self.request("GET", "/api/gallery")[1])["symbols"]
        for i, item in enumerate(i for g in groups for i in g["items"]):
            self.event(type="tool", name=item["tool"], item=item["item"])
            state = self.event(type="down", x=30 * i, y=0, px=0.2)
        self.assertEqual(len(state["scene"]["shapes"]), len(SYMBOLS))

    def test_broken_file_keeps_current_drawing(self):
        self.draw_line()
        for body in ("{}", "not json", b"\xff\xfe\x00"):
            status, text = self.request("POST", "/api/document", body)
            self.assertEqual(status, 400)
            self.assertTrue(json.loads(text)["error"])
        self.assertEqual(len(self.event(type="state")["scene"]["shapes"]), 1)

    def test_export_and_import(self):
        for path in ("/api/export/svg", "/api/export/dxf", "/api/export/eps", "/api/print"):
            status, text = self.request("GET", path)
            self.assertEqual((status, json.loads(text)), (400, {"error": "図形がありません"}))
        self.draw_line()
        self.assertIn("<svg ", self.request("GET", "/api/export/svg")[1])
        self.assertIn("EPSF-3.0", self.request("GET", "/api/export/eps")[1])
        self.assertEqual(self.content_type, "application/postscript")
        self.assertIn("@page", self.request("GET", "/api/print")[1])
        status, dxf = self.request("GET", "/api/export/dxf")
        self.assertEqual(status, 200)
        self.assertTrue(self.event(type="state")["dirty"])  # 書き出しは保存とは別

        self.event(type="new")
        status, text = self.request("POST", "/api/import", dxf.encode("cp932"))
        state = json.loads(text)
        self.assertEqual((status, state["message"]), (200, "1個の図形を読み込みました"))
        self.assertEqual(state["scene"]["shapes"][0]["loops"], [[["L", 0, 0, 20, 0]]])
        self.assertTrue(state["dirty"])  # まだ図面としては保存していない
        self.assertFalse(state["canUndo"])
        self.request("GET", "/api/document")
        self.assertFalse(self.event(type="saved")["dirty"])

    def test_text_needs_fonts(self):
        """フォントがなければ、文字を落とさずに断る。Web版は、fontsを見てフォントを読む許可を求める。"""
        doc = Document().add(TextShape((0, 0), "A"))
        self.assertEqual(self.request("POST", "/api/document", doc.to_json())[0], 200)
        with mock.patch("trimdraft.files.emf.fonts", tuple), mock.patch("trimdraft.files.eps.fonts", tuple):
            for path in ("/api/export/emf", "/api/export/eps"):
                status, text = self.request("GET", path)
                self.assertEqual((status, json.loads(text)["fonts"]), (400, True))
            self.event(type="new")
            self.draw_line()
            reply = self.server.service.request("GET", "/api/export/emf")  # 文字がなければ要らない
        self.assertEqual((reply.status, reply.content_type), (200, "image/emf"))
        self.assertEqual(reply.body[40:44], b" EMF")

    def test_copy_to_other_software(self):
        copied = []
        self.draw_line()
        self.event(type="select_all")
        self.assertEqual(self.event(type="copy")["message"], "")  # Windowsでなければ、中だけのコピー
        self.server.service.put_emf = copied.append
        self.assertIn("PowerPoint", self.event(type="copy")["message"])
        self.assertEqual(copied[0][40:44], b" EMF")
        self.assertEqual(self.event(type="state")["message"], "")
        state = self.event(type="cut")
        self.assertEqual((len(copied), state["scene"]["shapes"]), (2, []))
        self.assertEqual(copied[0], copied[1])
        self.event(type="copy")  # 何も選んでいない
        self.event(type="paste")
        self.assertEqual(len(copied), 2)

        for error, text in ((ClipboardError("使用中です"), "使用中です"), (OSError("x"), "起動した画面")):

            def fail(data, error=error):
                raise error

            self.server.service.put_emf = fail
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertIn(text, self.event(type="copy")["message"])
        self.assertEqual(len(self.event(type="paste")["scene"]["shapes"]), 2)  # 中では貼り付けられる

    def test_broken_dxf_keeps_current_drawing(self):
        self.draw_line()
        status, text = self.request("POST", "/api/import", b"\x00\xff")
        self.assertEqual(status, 400)
        self.assertIn("DXF", json.loads(text)["error"])
        self.assertIn('"line"', self.request("GET", "/api/document")[1])

    def test_bad_requests_do_not_break_connection(self):
        for body in ("", "[]", "{}", '{"event": 1}', '{"event": {"type": "x"}}'):
            self.assertEqual(self.request("POST", "/api/event", body)[0], 400)
        self.assertEqual(self.request("POST", "/api/other", "{}")[0], 404)
        self.event(type="state")

    def test_rejects_other_sites(self):
        body = {"event": {"type": "new"}}
        for headers in ({"Host": "example.com"}, {"Origin": "http://example.com"}, {"Origin": "null"}):
            self.assertEqual(self.request("POST", "/api/event", body, headers)[0], 403)
        self.assertEqual(self.request("GET", "/api/document", headers={"Host": "example.com"})[0], 403)
        origin = {"Origin": f"http://127.0.0.1:{self.server.port}"}
        self.assertEqual(self.request("POST", "/api/event", body, origin)[0], 200)

    def test_port_in_use_is_an_error(self):
        with self.assertRaises(OSError):
            AppServer(self.server.port)


if __name__ == "__main__":
    unittest.main()
