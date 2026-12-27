"""標準ライブラリだけで動く、1人用のローカルWebサーバー。"""

from __future__ import annotations

import sys
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from .service import Reply, Service, error

HOST = "127.0.0.1"
MAX_BODY = 64 * 1024 * 1024
WEB_DIR = Path(__file__).parent / "web"
STATIC = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
    "/icon.svg": ("icon.svg", "image/svg+xml"),
}


class AppServer(ThreadingHTTPServer):
    # Windowsでは再利用を許すと、使用中のポートでも二重に起動できてしまう
    allow_reuse_address = sys.platform != "win32"

    def __init__(self, port: int, put_emf: Callable[[bytes], None] | None = None) -> None:
        super().__init__((HOST, port), Handler)
        self.service = Service(put_emf)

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
            self._send(error(403, "このアドレスからは利用できません"))
        elif self.path in STATIC:
            name, content_type = STATIC[self.path]
            self._send(Reply(200, content_type, (WEB_DIR / name).read_bytes()))
        else:
            self._send(self.server.service.request("GET", self.path))

    def do_POST(self) -> None:
        length = self.headers.get("Content-Length", "")
        if not length.isdecimal() or int(length) > MAX_BODY:
            self.close_connection = True  # 本文を読まずに返すため、接続は使い回せない
            self._send(error(413, "ファイルが大きすぎます"))
            return
        body = self.rfile.read(int(length))
        if self._trusted():
            self._send(self.server.service.request("POST", self.path, body))
        else:
            self._send(error(403, "このアドレスからは利用できません"))

    def _trusted(self) -> bool:
        """閲覧中の別サイトから、このサーバーを操作されるのを防ぐ。"""
        hosts = {f"{name}:{self.server.port}" for name in (HOST, "localhost")}
        origin = self.headers.get("Origin")
        return self.headers.get("Host") in hosts and (
            origin is None or origin.removeprefix("http://") in hosts
        )

    def _send(self, reply: Reply) -> None:
        self.send_response(reply.status)
        self.send_header("Content-Type", reply.content_type)
        self.send_header("Content-Length", str(len(reply.body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(reply.body)
