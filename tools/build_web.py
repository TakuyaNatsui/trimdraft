"""ブラウザだけで動くWeb版を作る。追加のライブラリは要らない。

python tools/build_web.py で dist/web/ に、静的なサイトとして置けるファイルがそろう。
"""

from __future__ import annotations

import shutil
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PACKAGE = ROOT / "trimdraft"
OUT = ROOT / "dist" / "web"
APP = '<script src="app.js"></script>'


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for name in ("app.js", "style.css", "icon.svg"):
        shutil.copy(PACKAGE / "web" / name, OUT)
    for name in ("web.js", "worker.js"):
        shutil.copy(ROOT / "webapp" / name, OUT)
    page = (PACKAGE / "web" / "index.html").read_text(encoding="utf-8")
    if page.count(APP) != 1:
        raise SystemExit("index.htmlに、app.jsを読み込む行が見つかりません")
    page = page.replace(APP, f'<script src="web.js"></script>\n{APP}')
    (OUT / "index.html").write_text(page, encoding="utf-8", newline="\n")
    with zipfile.ZipFile(OUT / "trimdraft.zip", "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for file in sorted(PACKAGE.rglob("*.py")):
            z.write(file, file.relative_to(ROOT))
    size = sum(f.stat().st_size for f in OUT.iterdir())
    print(f"{OUT} を作りました（{size / 1024:.0f} KB。ほかに、開いたときにPyodideを読み込みます）")


if __name__ == "__main__":
    main()
