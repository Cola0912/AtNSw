"""ゲームの文字コードに直す（pokefirered の charmap.txt を使う）。

  0xFE 改行 / 0xFB 次のページ（へのスクロール）/ 0xFF 終わり
"""
import sys
from pathlib import Path

GAME = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(GAME / 'src')]
from recognition import ocr  # noqa: E402

NEWLINE, SCROLL, END = 0xFE, 0xFB, 0xFF
_INV = None


def inv():
    global _INV
    if _INV is None:
        m = {}
        for code, ch in ocr.charmap().items():
            m.setdefault(ch, code)
        m[' '] = 0x00
        m['　'] = 0x00
        _INV = m
    return _INV


def encode(s, end=True):
    """文字列 → バイト列。改行は \n、ページ送りは \f。"""
    m, out = inv(), bytearray()
    for ch in s:
        if ch == '\n':
            out.append(NEWLINE)
        elif ch == '\f':
            out.append(SCROLL)
        elif ch in m:
            out.append(m[ch])
        else:
            raise ValueError(f'この文字は出せない: {ch!r}')
    if end:
        out.append(END)
    return bytes(out)


def fits(s):
    try:
        encode(s)
        return True
    except ValueError:
        return False
