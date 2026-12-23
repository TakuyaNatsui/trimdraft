"""Windowsのクリップボード。ブラウザからはEMFを渡せないため、サーバーが直接入れる。"""

from __future__ import annotations

import ctypes
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager

ENHMETAFILE = 14
ATTEMPTS = 10  # ほかのソフトが使っている間は、少し待ってやり直す
WAIT = 0.02


class ClipboardError(Exception):
    """クリップボードに入れられなかった。"""


def available() -> bool:
    return sys.platform == "win32"


def put_emf(data: bytes) -> None:
    """クリップボードの中身を、EMFの図に入れ替える。"""
    user, gdi = _libraries()
    picture = gdi.SetEnhMetaFileBits(len(data), data)
    if not picture:
        raise ClipboardError("図の形式が正しくありません")
    try:
        with _opened(user):
            if not user.EmptyClipboard() or not user.SetClipboardData(ENHMETAFILE, picture):
                raise ClipboardError("クリップボードに書き込めません")
            picture = None  # 渡した後は、Windowsが片付ける
    finally:
        if picture:
            gdi.DeleteEnhMetaFile(picture)


def _libraries() -> tuple[ctypes.WinDLL, ctypes.WinDLL]:
    handle, number = ctypes.c_void_p, ctypes.c_int
    user = ctypes.WinDLL("user32", use_last_error=True)
    gdi = ctypes.WinDLL("gdi32", use_last_error=True)
    user.CreateWindowExW.restype = handle
    user.CreateWindowExW.argtypes = (
        *(ctypes.c_uint, ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint),
        *(number, number, number, number, handle, handle, handle, handle),
    )
    user.DestroyWindow.argtypes = (handle,)
    user.OpenClipboard.argtypes = (handle,)
    user.SetClipboardData.restype = handle
    user.SetClipboardData.argtypes = (ctypes.c_uint, handle)
    gdi.SetEnhMetaFileBits.restype = handle
    gdi.SetEnhMetaFileBits.argtypes = (ctypes.c_uint, ctypes.c_char_p)
    gdi.DeleteEnhMetaFile.argtypes = (handle,)
    return user, gdi


@contextmanager
def _opened(user: ctypes.WinDLL) -> Iterator[None]:
    # 持ち主のウィンドウがないと書き込めないため、見えないものを作る
    window = user.CreateWindowExW(0, "STATIC", None, 0, 0, 0, 0, 0, None, None, None, None)
    if not window:
        raise ClipboardError("クリップボードの準備ができません")
    try:
        for i in range(ATTEMPTS):
            if user.OpenClipboard(window):
                break
            time.sleep(WAIT * (i < ATTEMPTS - 1))
        else:
            raise ClipboardError("ほかのソフトがクリップボードを使っています")
        try:
            yield
        finally:
            user.CloseClipboard()
    finally:
        user.DestroyWindow(window)
