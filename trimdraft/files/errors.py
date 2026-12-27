class FileError(ValueError):
    """書き出せない図面や、読み取れないファイル。"""


class FontError(FileError):
    """文字を書くフォントが見つからない。"""

    def __init__(self) -> None:
        super().__init__("文字の形を読み取るフォントが見つかりません")
