"""Windows用のEXEを作る。Nuitkaが要る（python -m pip install nuitka）。

python tools/build_exe.py で、配布用の dist/trimdraft-<版>-windows-x64.zip ができる。
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import sysconfig
import zipfile
from importlib.metadata import distribution
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from trimdraft import __version__  # noqa: E402

BUILD = ROOT / "build"
DIST = ROOT / "dist"
# 使わない暗号の部品（OpenSSL）を入れない
UNUSED = ("ssl", "_ssl", "_hashlib")
GUIDE = f"""trimdraft {__version__}

起動     : trimdraft.exe をダブルクリックすると、ブラウザに画面が開きます。
終了     : 一緒に開く黒い画面を閉じます。図面は、閉じる前に保存してください。
移動     : trimdraft.exe だけを取り出すと動きません。フォルダーごと移してください。
削除     : フォルダーを消すだけです。

使い方とソースコード: https://github.com/TakuyaNatsui/trimdraft
"""


def compile_exe(mode: str, jobs: int) -> Path:
    out = BUILD / mode
    command = [
        *(sys.executable, "-m", "nuitka", f"--mode={mode}", "--python-flag=-m", "--deployment"),
        *("--include-package-data=trimdraft", f"--nofollow-import-to={','.join(UNUSED)}"),
        f"--windows-icon-from-ico={ROOT / 'tools' / 'trimdraft.ico'}",
        *("--output-filename=trimdraft.exe", f"--output-dir={out}", f"--jobs={jobs}"),
        *("--product-name=trimdraft", "--file-description=trimdraft", "--company-name=TakuyaNatsui"),
        *(f"--file-version={__version__}", f"--product-version={__version__}"),
        *("--copyright=Copyright (c) 2026 TakuyaNatsui. MIT License.", "trimdraft"),
    ]
    subprocess.run(command, cwd=ROOT, check=True)
    return out / "trimdraft.dist" if mode == "standalone" else out / "trimdraft.exe"


def pack(folder: Path) -> Path:
    """使い方とライセンスを添えて、zipにまとめる。"""
    (folder / "使い方.txt").write_text(GUIDE, encoding="utf-8-sig", newline="\r\n")
    licenses = folder / "licenses"
    licenses.mkdir(exist_ok=True)
    shutil.copy(ROOT / "LICENSE", licenses / "trimdraft.txt")
    shutil.copy(Path(sysconfig.get_config_var("installed_base")) / "LICENSE.txt", licenses / "Python.txt")
    for file in distribution("nuitka").files or ():
        if file.name == "LICENSE-RUNTIME.txt":
            shutil.copy(file.locate(), licenses / "Nuitka-runtime.txt")
    DIST.mkdir(exist_ok=True)
    name = f"trimdraft-{__version__}"
    target = DIST / f"{name}-windows-x64.zip"
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for path in sorted(p for p in folder.rglob("*") if p.is_file()):
            z.write(path, Path(name) / path.relative_to(folder))
    return target


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("standalone", "onefile"), default="standalone")
    parser.add_argument("--jobs", type=int, default=max(1, (os.cpu_count() or 2) - 2))
    args = parser.parse_args()
    built = compile_exe(args.mode, args.jobs)
    print(pack(built) if args.mode == "standalone" else built)


if __name__ == "__main__":
    main()
