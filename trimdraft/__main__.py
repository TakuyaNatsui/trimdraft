"""python -m trimdraft で起動する。"""

from __future__ import annotations

import argparse
import webbrowser

from . import clipboard
from .server import AppServer

DEFAULT_PORT = 8765


def main() -> None:
    parser = argparse.ArgumentParser(prog="trimdraft", description="図面作成ツール")
    parser.add_argument("--port", type=int, help=f"ポート番号（省略時は{DEFAULT_PORT}）")
    parser.add_argument("--no-browser", action="store_true", help="ブラウザを自動で開かない")
    args = parser.parse_args()

    put_emf = clipboard.put_emf if clipboard.available() else None
    try:
        server = AppServer(DEFAULT_PORT if args.port is None else args.port, put_emf)
    except OSError as e:
        if args.port is not None:
            parser.exit(1, f"ポート{args.port}を使えません: {e}\n")
        server = AppServer(0, put_emf)  # 既定のポートが使用中なら、空いているポートを使う

    print(f"trimdraft を起動しました: {server.url}\n終了するには Ctrl+C を押してください。", flush=True)
    if not args.no_browser:
        webbrowser.open(server.url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
