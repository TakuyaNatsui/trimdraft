"""標準ライブラリだけで動く、1人用のローカルWebサーバー。"""

from __future__ import annotations

import json
import sys
import threading
import traceback
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from .clipboard import ClipboardError
from .editor import Editor, EventError, catalog, symbol_catalog
from .files import FileError, from_dxf, to_dxf, to_emf, to_eps, to_print_page, to_svg
from .model import Document, DocumentError

HOST = "127.0.0.1"
MAX_BODY = 64 * 1024 * 1024
WEB_DIR = Path(__file__).parent / "web"
STATIC = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
    "/icon.svg": ("icon.svg", "image/svg+xml"),
}
EXPORTS = {
    "/api/export/svg": (lambda doc: to_svg(doc).encode(), "image/svg+xml"),
    "/api/export/dxf": (to_dxf, "application/dxf"),
    "/api/export/eps": (to_eps, "application/postscript"),
    "/api/print": (lambda doc: to_print_page(doc).encode(), "text/html; charset=utf-8"),
}


class AppServer(ThreadingHTTPServer):
    # Windowsでは再利用を許すと、使用中のポートでも二重に起動できてしまう
    allow_reuse_address = sys.platform != "win32"

    def __init__(self, port: int, put_emf: Callable[[bytes], None] | None = None) -> None:
        """put_emfは、コピーした図をクリップボードに入れる関数。なければ、trimdraftの中だけのコピーになる。"""
        super().__init__((HOST, port), Handler)
        self.editor = Editor()
        self.put_emf = put_emf
        self.lock = threading.Lock()

    @property
    def port(self) -> int:
        return self.server_address[1]

    @property
    def url(self) -> str:
        return f"http://{HOST}:{self.port}/"


class Handler(BaseHTTPRequestHandler):
    server: AppServer
    protocol_version = "HTTP/1.1"  # 接続を使い回して往復を速くする
    disable_nagle_algorithm = True

    def log_message(self, format: str, *args: Any) -> None:
        """マウス移動のたびに届くため、通常のアクセスログは出さない。"""

    def do_GET(self) -> None:
        if not self._trusted():
            self._error(403, "このアドレスからは利用できません")
        elif self.path == "/api/document":
            with self.server.lock:
                text = self.server.editor.export()
            self._send(200, text.encode(), "application/json; charset=utf-8")
        elif self.path == "/api/gallery":
            self._send_json(200, {"shapes": catalog(), "symbols": symbol_catalog()})
        elif self.path in EXPORTS:
            self._export(*EXPORTS[self.path])
        elif self.path in STATIC:
            name, content_type = STATIC[self.path]
            self._send(200, (WEB_DIR / name).read_bytes(), content_type)
        else:
            self._error(404, "見つかりません")

    def _export(self, write: Callable[[Document], bytes], content_type: str) -> None:
        with self.server.lock:
            doc = self.server.editor.doc
        try:
            body = write(doc)
        except FileError as e:
            self._error(400, str(e))
        except Exception:
            self._failed()
        else:
            self._send(200, body, content_type)

    def do_POST(self) -> None:
        length = self.headers.get("Content-Length", "")
        if not length.isdecimal() or int(length) > MAX_BODY:
            self.close_connection = True  # 本文を読まずに返すため、接続は使い回せない
            self._error(413, "ファイルが大きすぎます")
            return
        body = self.rfile.read(int(length))
        if not self._trusted():
            self._error(403, "このアドレスからは利用できません")
            return
        try:
            if self.path == "/api/event":
                state = self._event(json.loads(body))
            elif self.path == "/api/document":
                state = self._load(Document.from_json(body.decode("utf-8-sig")))
            elif self.path == "/api/import":
                imported = from_dxf(body)
                state = self._load(imported.doc, imported.note)
            else:
                self._error(404, "見つかりません")
                return
        except (EventError, DocumentError, FileError) as e:
            self._error(400, str(e))
        except ValueError:  # UTF-8やJSONとして読めない
            self._error(400, "データの形式が正しくありません")
        except Exception:
            self._failed()
        else:
            self._send_json(200, state)

    def _event(self, data: Any) -> dict[str, Any]:
        if not isinstance(data, dict) or not isinstance(data.get("event"), dict):
            raise EventError("データの形式が正しくありません")
        editor = self.server.editor
        with self.server.lock:
            try:
                editor.handle(data["event"])
            except EventError:
                raise
            except Exception:
                editor.tool.cancel()
                raise
            if editor.handed and self.server.put_emf:
                self._hand_over(editor.handed)
            return editor.state(data.get("rev"))

    def _hand_over(self, doc: Document) -> None:
        """コピーした図形を、PowerPointなどに貼り付けられるようにする。"""
        try:
            self.server.put_emf(to_emf(doc))
        except (ClipboardError, FileError) as e:
            note = f"ほかのソフトには貼り付けられません: {e}"
        except Exception:
            traceback.print_exc()
            note = "ほかのソフトには貼り付けられません（詳細は起動した画面に表示されます）"
        else:
            note = "PowerPointなどにも貼り付けられます"
        self.server.editor.message = note

    def _load(self, doc: Document, note: str = "") -> dict[str, Any]:
        """図面を入れ替える。noteがあるのは、ほかの形式から読み込んで、まだ保存していないとき。"""
        with self.server.lock:
            self.server.editor.message = note
            self.server.editor.reset(doc, saved=not note)
            return self.server.editor.state()

    def _trusted(self) -> bool:
        """閲覧中の別サイトから、このサーバーを操作されるのを防ぐ。"""
        hosts = {f"{name}:{self.server.port}" for name in (HOST, "localhost")}
        origin = self.headers.get("Origin")
        return self.headers.get("Host") in hosts and (
            origin is None or origin.removeprefix("http://") in hosts
        )

    def _failed(self) -> None:
        traceback.print_exc()
        self._error(500, "内部エラーが発生しました（詳細は起動した画面に表示されます）")

    def _error(self, status: int, message: str) -> None:
        self._send_json(status, {"error": message})

    def _send_json(self, status: int, data: Any) -> None:
        body = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode()
        self._send(status, body, "application/json; charset=utf-8")

    def _send(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)
