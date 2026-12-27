"""画面からの要求に答える処理。HTTPには依存せず、サーバーとWeb版（webapp）の両方で使う。"""

from __future__ import annotations

import json
import threading
import traceback
from collections.abc import Callable
from typing import Any, NamedTuple

from .clipboard import ClipboardError
from .editor import Editor, EventError, catalog, symbol_catalog
from .files import FileError, FontError, from_dxf, to_dxf, to_emf, to_eps, to_print_page, to_svg
from .model import Document, DocumentError

EXPORTS = {
    "/api/export/svg": (lambda doc: to_svg(doc).encode(), "image/svg+xml"),
    "/api/export/dxf": (to_dxf, "application/dxf"),
    "/api/export/eps": (to_eps, "application/postscript"),
    "/api/export/emf": (to_emf, "image/emf"),
    "/api/print": (lambda doc: to_print_page(doc).encode(), "text/html; charset=utf-8"),
}


class Reply(NamedTuple):
    status: int
    content_type: str
    body: bytes


class Service:
    def __init__(self, put_emf: Callable[[bytes], None] | None = None, log: str = "起動した画面") -> None:
        """put_emfは、コピーした図をクリップボードに入れる関数。なければ、trimdraftの中だけのコピーになる。

        logは、内部エラーの詳細が表示される場所の名前。
        """
        self.editor = Editor()
        self.put_emf = put_emf
        self.log = log
        self.lock = threading.Lock()

    def request(self, method: str, path: str, body: bytes = b"") -> Reply:
        try:
            return self._post(path, body) if method == "POST" else self._get(path)
        except FontError as e:
            return _json(400, {"error": str(e), "fonts": True})
        except (EventError, DocumentError, FileError) as e:
            return error(400, str(e))
        except Exception:
            traceback.print_exc()
            return error(500, f"内部エラーが発生しました（詳細は{self.log}に表示されます）")

    def _get(self, path: str) -> Reply:
        if path == "/api/document":
            with self.lock:
                text = self.editor.export()
            return Reply(200, "application/json; charset=utf-8", text.encode())
        if path == "/api/gallery":
            return _json(200, {"shapes": catalog(), "symbols": symbol_catalog()})
        if path in EXPORTS:
            write, content_type = EXPORTS[path]
            with self.lock:
                doc = self.editor.doc
            return Reply(200, content_type, write(doc))
        return error(404, "見つかりません")

    def _post(self, path: str, body: bytes) -> Reply:
        try:
            if path == "/api/event":
                state = self._event(json.loads(body))
            elif path == "/api/document":
                state = self._load(Document.from_json(body.decode("utf-8-sig")))
            elif path == "/api/import":
                imported = from_dxf(body)
                state = self._load(imported.doc, imported.note)
            else:
                return error(404, "見つかりません")
        except (EventError, DocumentError, FileError):
            raise
        except ValueError:  # UTF-8やJSONとして読めない
            return error(400, "データの形式が正しくありません")
        return _json(200, state)

    def _event(self, data: Any) -> dict[str, Any]:
        if not isinstance(data, dict) or not isinstance(data.get("event"), dict):
            raise EventError("データの形式が正しくありません")
        editor = self.editor
        with self.lock:
            try:
                editor.handle(data["event"])
            except EventError:
                raise
            except Exception:
                editor.tool.cancel()
                raise
            if editor.handed and self.put_emf:
                self._hand_over(editor.handed)
            return editor.state(data.get("rev"))

    def _hand_over(self, doc: Document) -> None:
        """コピーした図形を、PowerPointなどに貼り付けられるようにする。"""
        try:
            self.put_emf(to_emf(doc))
        except (ClipboardError, FileError) as e:
            note = f"ほかのソフトには貼り付けられません: {e}"
        except Exception:
            traceback.print_exc()
            note = f"ほかのソフトには貼り付けられません（詳細は{self.log}に表示されます）"
        else:
            note = "PowerPointなどにも貼り付けられます"
        self.editor.message = note

    def _load(self, doc: Document, note: str = "") -> dict[str, Any]:
        """図面を入れ替える。noteがあるのは、ほかの形式から読み込んで、まだ保存していないとき。"""
        with self.lock:
            self.editor.message = note
            self.editor.reset(doc, saved=not note)
            return self.editor.state()


def error(status: int, message: str) -> Reply:
    return _json(status, {"error": message})


def _json(status: int, data: Any) -> Reply:
    body = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode()
    return Reply(status, "application/json; charset=utf-8", body)
