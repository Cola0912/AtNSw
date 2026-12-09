"""自分のポケモンの HP の数字（「38/ 40」）を読む。

戦闘画面の自分の HP 枠には、日本語版だけ HP が数字で出る（pokefirered src/battle_interface.c UpdateHpTextInHealthbox:
「Only in the Japanese release can HP be displayed as text outside of double battles」）。字形は FONT_SMALL の日本語
（graphics/fonts/japanese_small.png、1字 8x16 の升、数字 0〜9 は 6 行目の 2〜11 番目の升。色番号 1 が文字、2 が影）。
実機の画面（2026-12-06、トランセル 40/40・38/40、バタフリー 44/46 など 9 枚）で、数字の高さ 6 画素・送り 8 画素を確かめた。
ゲームの画像は持ち出さず、その場で読む。
"""
import re
from functools import lru_cache

import numpy as np
from PIL import Image

from common.paths import PFR
from recognition.ocr import fg_mask

DIGIT_H, DIGIT_W = 6, 7
# 戦闘画面の自分の HP の数字の行（GBA 座標。x0, x1, y0）。数字の上端が y0
BATTLE_HP = (163, 221, 98)        # 右端の 222〜 は HP 枠の縁


@lru_cache(None)
def digit_glyphs():
    """[(文字, bool 6x7)]（japanese_small.png の 0〜9）"""
    f = np.array(Image.open(PFR / "graphics" / "fonts" / "japanese_small.png"))
    out = []
    for i in range(10):
        x = 8 * (i + 1)
        out.append((str(i), f[85:85 + DIGIT_H, x:x + DIGIT_W] == 1))
    return out


def _dice(a, b):
    s = a.sum() + b.sum()
    return 2.0 * (a & b).sum() / s if s else 0.0


def read_digits(mask, y0, x0, x1, min_score=0.75):
    """行（数字の上端 y0）を左から読む。数字は ±1 画素の上下のずれも試す。戻り値 (文字列, 最低スコア)。
    数字でないインク（「/」）は "/" として1字読み飛ばす"""
    ink = mask[max(0, y0 - 1):y0 + DIGIT_H + 1, :].any(axis=0)
    out, low, x = [], 1.0, x0
    while x < x1:
        nxt = next((i for i in range(x, x1) if ink[i]), None)
        if nxt is None:
            break
        best = None
        for xs in (nxt - 1, nxt):
            for dy in (-1, 0, 1):
                cell = mask[y0 + dy:y0 + dy + DIGIT_H, xs:xs + DIGIT_W]
                if cell.shape != (DIGIT_H, DIGIT_W):
                    continue
                for ch, g in digit_glyphs():
                    s = _dice(cell, g)
                    if best is None or s > best[0]:
                        best = (s, ch, xs)
        if best and best[0] >= min_score:
            out.append(best[1])
            low = min(low, best[0])
            x = best[2] + 8
        else:
            # 数字でない（「/」など）: 次の空白の列まで飛ばす
            end = next((i for i in range(nxt, x1) if not ink[i]), x1)
            out.append("/")
            x = end + 1
    return "".join(out), low


def battle_hp(gba):
    """戦闘画面の自分の HP（cur, max, スコア）。読めなければ None"""
    x0, x1, y0 = BATTLE_HP
    band = gba[y0 - 4:y0 + DIGIT_H + 4, x0 - 2:x1 + 2]
    mask = fg_mask(band)
    text, score = read_digits(mask, 4, 2, mask.shape[1] - 2)
    m = re.fullmatch(r"/*(\d{1,3})/+(\d{1,3})/*", text)
    if not m:
        return None
    cur, mx = int(m.group(1)), int(m.group(2))
    if mx == 0 or cur > mx:
        return None
    return cur, mx, round(score, 3)


# 戦闘画面の相手の枠の「Lv4」の数字（GBA 座標。x0, x1, y0）。字形は HP の数字と同じ FONT_SMALL の 6 画素の高さ。
# 2026-12-06 実機の画面（ビードル Lv4 など、logs/ocr_low の戦闘の画面）で、「Lv」の右の数字が x=84〜、上端 y=24 を確かめた
OPP_LEVEL = (83, 104, 24)


def opp_level(gba, dx=0, dy=0):
    """戦闘画面の相手のレベル（1〜100, スコア）。読めなければ None。
    dx, dy: ダブルバトルの HP 枠のずれ（battle.DOUBLE_OPP）"""
    if gba is None:
        return None
    x0, x1, y0 = OPP_LEVEL
    x0, x1, y0 = x0 + dx, x1 + dx, y0 + dy
    band = gba[y0 - 4:y0 + DIGIT_H + 4, x0 - 2:x1 + 2]
    mask = fg_mask(band)
    text, score = read_digits(mask, 4, 2, mask.shape[1] - 2)
    m = re.fullmatch(r"/?(\d{1,3})/?", text)        # 右端の「/」は枠の縁
    if not m:
        return None
    lv = int(m.group(1))
    if not 1 <= lv <= 100:
        return None
    return lv, round(score, 3)
