"""DXFの文字列を、要素の並びに分ける。

DXFは、番号（グループコード）の行と値の行の繰り返しで、番号0が新しい要素の始まりを表す。
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterable, Iterator
from functools import cached_property

from ..geometry import Point
from ..model import is_plain
from .errors import FileError

NOT_DXF = "DXFとして読み取れないファイルです"


class Unreadable(ValueError):
    """値が欠けているなど、読み取れない要素。"""


class Entity:
    """1つの要素。childrenは、続けて書かれた頂点や属性。"""

    def __init__(self, kind: str, tags: list[tuple[int, str]]) -> None:
        self.kind = kind
        self.tags = tags
        self.children: list[Entity] = []

    @cached_property
    def _first(self) -> dict[int, str]:
        result: dict[int, str] = {}
        for code, value in self.tags:
            if code == 101:  # 新しい版のDXFで、後ろに埋め込まれた別のデータ
                break
            result.setdefault(code, value)
        return result

    def __contains__(self, code: int) -> bool:
        return code in self._first

    def text(self, code: int, default: str = "") -> str:
        return self._first.get(code, default)

    def name(self, code: int) -> str:
        """画層などの名前。大文字と小文字は区別しない。"""
        return self.text(code).strip().upper()

    def number(self, code: int, default: float | None = None) -> float:
        if code not in self._first and default is not None:
            return default
        return number(self.text(code))

    def integer(self, code: int, default: int = 0) -> int:
        return int(self.number(code, default))

    def point(self, code: int = 10) -> Point:
        return self.number(code), self.number(code + 10)

    def numbers(self, code: int) -> list[float]:
        return [number(v) for c, v in self.tags if c == code]

    def points(self, code: int = 10) -> list[Point]:
        return list(zip(self.numbers(code), self.numbers(code + 10), strict=True))


def number(value: str) -> float:
    try:
        v = float(value)
    except ValueError:
        raise Unreadable(value) from None
    if not math.isfinite(v):
        raise Unreadable(value)
    return v


def parse(data: bytes) -> list[Entity]:
    """ファイル全体の要素。頂点と属性は、持ち主のchildrenに入れる。"""
    result: list[Entity] = []
    for e in _entities(_decoded(data)):
        if e.kind in ("VERTEX", "ATTRIB") and result and result[-1].kind in ("POLYLINE", "INSERT"):
            result[-1].children.append(e)
        elif e.kind != "SEQEND":
            result.append(e)
    if not any(e.kind == "SECTION" and e.name(2) == "ENTITIES" for e in result):
        raise FileError(NOT_DXF)
    return result


def _entities(text: str) -> Iterator[Entity]:
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    kind, tags = "", []
    for i in range(0, len(lines) - 1, 2):
        try:
            code = int(lines[i])
        except ValueError:
            if not any(line.strip() for line in lines[i:]):  # 終わりの空行
                break
            raise FileError(NOT_DXF) from None
        if code == 0:
            if kind:
                yield Entity(kind, tags)
            kind, tags = lines[i + 1].strip().upper(), []
        else:
            tags.append((code, lines[i + 1]))
    if kind:
        yield Entity(kind, tags)


def section(entities: Iterable[Entity], name: str) -> Iterator[Entity]:
    """指定したセクションの中の要素。HEADERだけは、SECTIONの要素自身に値が入っている。"""
    inside = False
    for e in entities:
        if e.kind == "SECTION":
            inside = e.name(2) == name
            if inside and name == "HEADER":
                yield e
        elif e.kind == "ENDSEC":
            inside = False
        elif inside:
            yield e


# --- 文字コード -------------------------------------------------------------


def _decoded(data: bytes) -> str:
    if data.startswith(b"AutoCAD Binary DXF"):
        raise FileError("バイナリ形式のDXFは読み取れません。テキスト形式（ASCII）のDXFで保存し直してください")
    if re.match(rb"AC\d{4}", data):
        raise FileError("DWGは読み取れません。DXFで保存し直してください")
    head = data[:65536]
    version = re.search(rb"\$ACADVER\s+1\s+AC(\d+)", head)
    page = re.search(rb"\$DWGCODEPAGE\s+3\s+(\S+)", head)
    encodings = ["utf-8-sig"]
    # 2007形式からはUTF-8。それより前は、書いたパソコンの文字コードになる
    if version and int(version[1]) < 1021 and page:
        if digits := re.search(rb"\d+$", page[1]):
            encodings.insert(0, f"cp{int(digits[0])}")
    for encoding in encodings:
        try:
            return data.decode(encoding)
        except (UnicodeDecodeError, LookupError):
            pass
    return data.decode("cp932", errors="replace")


# --- 文字の中の特別な書き方 ----------------------------------------------------

_SIGNS = {"C": "φ", "D": "°", "P": "±", "%": "%"}
_COMMON = (
    r"\\U\+(?P<unicode>[0-9A-Fa-f]{4})|\\M\+1(?P<sjis>[0-9A-Fa-f]{4})"
    r"|%%(?P<sign>\d{3}|[A-Za-z%])|\^(?P<caret>.)"
)
_LINE = re.compile(_COMMON)
_PARAGRAPH = re.compile(
    r"\\(?P<plain>[\\{}])|\\(?P<space>~)|\\(?P<newline>[PNX])|\\S(?P<stack>[^;]*);"
    r"|(?P<format>\\[ACFHQTWcfp][^;]*;|\\[LlOoKk]|[{}])|" + _COMMON
)


def _common(m: re.Match[str]) -> str:
    if m["unicode"]:
        return chr(int(m["unicode"], 16))
    if m["sjis"]:
        return bytes.fromhex(m["sjis"]).decode("cp932", errors="replace")
    if m["sign"]:
        return chr(int(m["sign"])) if m["sign"].isdigit() else _SIGNS.get(m["sign"].upper(), "")
    # ^の後の文字は制御文字を表す。空白なら^そのもの
    return {" ": "^", "J": "\n", "I": " "}.get(m["caret"], "")


def _joined(text: str) -> str:
    """\\U+で2つに分けて書いた文字を1つに戻し、書けない文字を除く。"""
    text = text.encode("utf-16", "surrogatepass").decode("utf-16", errors="replace")
    return "".join(c for c in text if c in "\n\t" or is_plain(c))


def plain_text(value: str) -> str:
    """1行の文字（TEXT）の内容。"""
    return _joined(_LINE.sub(_common, value)).replace("\n", " ")


def plain_paragraph(value: str) -> str:
    """段落（MTEXT）の内容。書体や色などの指定は除く。"""

    def shown(m: re.Match[str]) -> str:
        if m["plain"]:
            return m["plain"]
        if m["space"]:
            return " "
        if m["newline"]:
            return "\n"
        if m["stack"] is not None:  # 分数や公差。上下に並べる代わりに、斜線で区切る
            upper, lower = (re.split(r"\^ ?|[/#]", m["stack"], maxsplit=1) + [""])[:2]
            return "/".join(part.strip() for part in (upper, lower) if part.strip())
        return "" if m["format"] else _common(m)

    return _joined(_PARAGRAPH.sub(shown, value))
