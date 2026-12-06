"""画面の文字を読む（会話・戦闘のメッセージ枠）。

字形は pokefirered の graphics/fonts/japanese_{normal,male,female}.png（1マス16x16、並びは文字コード順。
色番号 1 が文字、2 が影、3 が地）。文字コードは charmap.txt（'あ' = 01 など、1バイトの日本語の文字）から作る。
FRLG の会話は話し手の性別で字形が違う（女性=female、男性=male、それ以外=normal）。実機の撮影で、
ジョーイさんの文字が japanese_female と画素単位で一致することを確かめた。
ゲームの画像は持ち出さず、その場で読む。

方法:
1. 撮影画像（1920x1080、GBA は (180,0) から 6.5 倍）の、GBA の各画素の中心の色を取る（縮小でぼかさない）
2. 枠の中の各行を「地から最も遠い色」の2値画像にする（会話: 白地に濃い灰、戦闘: 暗い地に白）
3. 文字の間隔と開始位置を当てはめ、マスごとに全字形と照合する（一致率の最大、±1画素のずれを許す）
"""
import re
from functools import lru_cache

import cv2
import numpy as np
from PIL import Image

from common.paths import PFR

GLYPH_W, GLYPH_H = 10, 12        # 字形の範囲（マスの左上から。文字は 0..9 列、0..11 行）
FONT_DIR = PFR / "graphics" / "fonts"
FONTS = ("normal", "female", "male")
GBA_W, GBA_H = 240, 160
RECT_1080 = (180, 0, 1560, 1040)


@lru_cache(None)
def charmap():
    """{コード: 文字}（1バイトの日本語の文字だけ）"""
    out = {}
    for line in (PFR / "charmap.txt").read_text(encoding="utf-8").splitlines():
        m = re.match(r"^'(.)'\s*=\s*([0-9A-F]{2})\s*$", line)
        if m:
            code, ch = int(m.group(2), 16), m.group(1)
            # 同じコードに欧文の文字と日本語の文字がある。日本語の字形の表なので、仮名・全角の記号を優先する
            jp = ord(ch) >= 0x3000 or ch in "0123456789!?.-/"
            if code not in out or (jp and not out[code][1]):
                out[code] = (ch, jp)
    return {k: v[0] for k, v in out.items()}


# 日本語の文の中での表記に直す（charmap では欧文の記号と同じコード）
_PREFER = {"-": "ー"}
ARROW = "▼"      # 文の送りの矢印（graphics/fonts/down_arrow_3.png、色番号 4 が矢印）


@lru_cache(None)
def glyphs(font="normal"):
    """[(文字, 文字の画素 bool 12x10)]（空白・字形の無いものは除く）"""
    f = np.array(Image.open(FONT_DIR / f"japanese_{font}.png"))
    out = []
    for code, ch in charmap().items():
        if code == 0 or code >= 0xF0:
            continue
        # 日本語の文に欧文の小文字・一部の大文字は出ない（数字・カナの読み違いのもとになる）。数字は欧文の字形で別に照合する
        if ch.isascii() and ch.isalpha() and (ch.islower() or ch in "IJL"):
            continue
        r, c = code // 16, code % 16
        cell = f[r * 16:r * 16 + 16, c * 16:c * 16 + 16]
        g = cell[0:GLYPH_H, 0:GLYPH_W] == 1
        if g.sum() < 2:
            continue
        out.append((ch, g))
    a = np.array(Image.open(FONT_DIR / "down_arrow_3.png"))
    out.append((ARROW, a[0:GLYPH_H, 0:GLYPH_W] == 4))
    return out


@lru_cache(None)
def _glyph_stack(font):
    G = glyphs(font)
    chars = [ch for ch, _ in G]
    # ±1画素ずらした版も持つ（撮影の画素の取り方の小さなずれを吸収する）
    stacks = []
    for dy in (-1, 0, 1):
        for dx in (-1, 0, 1):
            arr = np.stack([np.roll(np.roll(g, dy, 0), dx, 1) for _, g in G]).astype(np.float32)
            arr = arr.reshape(len(G), -1)
            stacks.append((arr, arr.sum(1)))
    return chars, stacks


# ---------- 撮影画像 → GBA の画素 ----------

def sample_gba(frame, rect=None, off=(0.0, 0.0)):
    """撮影画像から GBA の各画素の中心の色を取る（240x160x3）。off は撮影のずれ（撮影画像の画素）"""
    if frame.shape[0] == GBA_H and frame.shape[1] == GBA_W:
        return frame
    h, w = frame.shape[:2]
    x, y, rw, rh = rect or tuple(int(round(v * h / 1080)) for v in RECT_1080)
    sx, sy = rw / GBA_W, rh / GBA_H
    xs = np.clip((x + off[0] + (np.arange(GBA_W) + 0.5) * sx).astype(int), 0, w - 1)
    ys = np.clip((y + off[1] + (np.arange(GBA_H) + 0.5) * sy).astype(int), 0, h - 1)
    return frame[ys][:, xs]


def calibrate_offset(frame, region=(8, 112, 232, 156), rng=None, margin=0.01):
    """画素の取り方のずれを、文字の枠の中が最もくっきりする（中間の明るさが最も少ない）ように決める。
    探す範囲は GBA の半画素より狭く（それ以上ずらすと隣の画素を取り、文字の位置がずれる）、
    ずれ無し (0,0) より margin 以上くっきりしたときだけ採る（模様の無い画面で、たまたまの差に引きずられない）"""
    scale = frame.shape[0] / GBA_H
    if scale <= 1.01:
        return (0, 0)
    if rng is None:
        rng = max(1, int(scale / 2 - 0.5))

    def mid_of(ox, oy):
        g = sample_gba(frame, off=(ox, oy))
        x0, y0, x1, y1 = region
        band = cv2.cvtColor(g[y0:y1, x0:x1], cv2.COLOR_BGR2GRAY).astype(np.float32)
        lo, hi = np.percentile(band, 2), np.percentile(band, 98)
        if hi - lo < 20:
            return None
        t = (band - lo) / (hi - lo)
        return float(((t > 0.15) & (t < 0.85)).mean())

    base = mid_of(0, 0)
    if base is None:
        return (0, 0)
    best = (base, 0, 0)
    for oy in range(-rng, rng + 1):
        for ox in range(-rng, rng + 1):
            m = mid_of(ox, oy)
            if m is not None and m < best[0] - (margin if (best[1], best[2]) == (0, 0) else 0):
                best = (m, ox, oy)
    return (best[1], best[2])


# ---------- 2値化と照合 ----------

def fg_mask(band):
    """地（最も多い色）から最も遠い色の画素を文字とする（影は中間の色なので除かれる）"""
    g = cv2.cvtColor(band, cv2.COLOR_BGR2GRAY).astype(np.float32)
    q = (g // 8).astype(int).ravel()
    bg = float(np.bincount(q).argmax() * 8 + 4)
    d = np.abs(g - bg)
    m = float(np.percentile(d, 99.5))
    if m < 8:       # 文字が無い（地だけ）
        return np.zeros_like(g, dtype=bool)
    return d > 0.7 * m


class Cell(tuple):
    """読んだ1文字。(文字, スコア) の2つ組として扱える（従来どおり ch, s = cell で分けられる）。
    ほかに x（GBA の左端）・w（幅）・cands（候補 [(文字, スコア)] 上位3つ）・margin（第1候補と第2候補のスコアの差）を持つ"""

    def __new__(cls, ch, s, x=None, w=None, cands=None):
        obj = tuple.__new__(cls, (ch, s))
        obj.x, obj.w = x, w
        obj.cands = cands or [(ch, s)]
        obj.margin = (cands[0][1] - cands[1][1]) if cands and len(cands) > 1 else None
        return obj

    def to_dict(self, y=None):
        d = {"ch": self[0], "s": round(float(self[1]), 3), "x": self.x, "w": self.w,
             "cands": [[c, round(float(v), 3)] for c, v in self.cands]}
        if self.margin is not None:
            d["margin"] = round(float(self.margin), 3)
        if y is not None:
            d["y"] = y
        return d


def match_cell_k(cell, font, shifts=True, k=3):
    """cell（bool 12x10）を字形と照合し、候補の上位 k 個 [(文字, スコア)] を返す（スコアの高い順）。
    スコアは一致率（Dice係数。確率ではない）。±1画素のずれは文字ごとに最もよく合うものを採る"""
    if cell.sum() < 2:
        return [(" ", 1.0)]
    chars, stacks = _glyph_stack(font)
    a = cell.astype(np.float32).ravel()
    na = a.sum()
    best = None
    for st, ss in (stacks if shifts else stacks[4:5]):
        dice = 2 * (st @ a) / (ss + na)
        best = dice if best is None else np.maximum(best, dice)
    idx = np.argsort(-best)
    out, seen = [], set()
    for i in idx:
        ch = _PREFER.get(chars[i], chars[i])
        if ch in seen:
            continue
        seen.add(ch)
        out.append((ch, float(best[i])))
        if len(out) >= k:
            break
    return out


def match_cell(cell, font, shifts=True):
    """cell（bool 12x10）を字形と照合して (文字, スコア)。スコアは一致率（Dice係数）"""
    return match_cell_k(cell, font, shifts, k=1)[0]


def read_cells(mask, x0, pitch, n, y0, font, shifts=True):
    out = []
    for i in range(n):
        x = x0 + i * pitch
        cell = mask[y0:y0 + GLYPH_H, x:x + GLYPH_W]
        if cell.shape != (GLYPH_H, GLYPH_W):
            break
        out.append(match_cell(cell, font, shifts))
    return out


FIT_CELLS = 8     # 並びを決めるのに使う最初のマスの数（速さのため）


NARROW_W = 6      # 文の中の数字（レベル・経験値）は欧文フォントの幅の狭い字形（latin_normal、送り6画素）


@lru_cache(None)
def _narrow_stack():
    """数字 0-9 の欧文の字形（graphics/fonts/latin_normal.png、コード A1-AA）。±1画素ずらした版も持つ"""
    f = np.array(Image.open(FONT_DIR / "latin_normal.png"))
    chars, G = [], []
    for i in range(10):
        code = 0xA1 + i
        r, c = code // 16, code % 16
        chars.append(str(i))
        G.append(f[r * 16:r * 16 + GLYPH_H, c * 16:c * 16 + NARROW_W] == 1)
    stacks = []
    for dy in (-1, 0, 1):
        for dx in (-1, 0, 1):
            arr = np.stack([np.roll(np.roll(g, dy, 0), dx, 1) for g in G]).astype(np.float32).reshape(len(G), -1)
            stacks.append((arr, arr.sum(1)))
    return chars, stacks


def match_narrow_k(cell, k=3):
    """幅の狭い数字の候補の上位 k 個 [(文字, スコア)]"""
    if cell.sum() < 2:
        return [(" ", 0.0)]
    chars, stacks = _narrow_stack()
    a = cell.astype(np.float32).ravel()
    na = a.sum()
    best = None
    for st, ss in stacks:
        dice = 2 * (st @ a) / (ss + na)
        best = dice if best is None else np.maximum(best, dice)
    idx = np.argsort(-best)[:k]
    return [(chars[i], float(best[i])) for i in idx]


def match_narrow(cell):
    return match_narrow_k(cell, k=1)[0]


def read_adaptive(mask, x0, pitch, x_end, y0, font):
    """行を左から読む。文字ごとに次の文字の左端を探し直す（「!」や空白のあとで位置が半マスずれることがある）。
    数字は幅の狭い字形（送り6画素）としても照合し、良い方を採る"""
    out = []
    x = x0
    band = mask[y0:y0 + GLYPH_H]
    ink = band.any(axis=0)
    while x + NARROW_W <= x_end:
        nxt = next((i for i in range(x, x_end) if ink[i]), None)
        if nxt is None:
            break
        gap = nxt - x
        if gap >= 4:
            # 空白: 空いた幅をマスの数に直す（半マスより狭ければ空白とは数えない）
            n_sp = int(round(gap / pitch))
            for k in range(n_sp):
                out.append(Cell(" ", 1.0, x=x + k * pitch, w=pitch))
        # 文字の左端は、インクの最初の列から 0〜3 画素左。その範囲で最も合う位置を採る
        best = None
        for xs in range(max(x0, nxt - 3), nxt + 1):
            c = band[:, xs:xs + GLYPH_W]
            if c.shape[1] == GLYPH_W:
                cands = match_cell_k(c, font)
                if best is None or cands[0][1] > best[2]:
                    best = (xs, cands[0][0], cands[0][1], pitch, cands)
            c6 = band[:, xs:xs + NARROW_W]
            # 右隣（6画素目以降）にインクが無いか、次の文字が始まる形なら、幅の狭い数字として照合する
            if c6.shape[1] == NARROW_W:
                nc = match_narrow_k(c6)
                ch, sc = nc[0]
                if ch != " " and (best is None or sc > best[2] + 0.05):
                    # 日本語の字形の候補も並べておく（数字と記号・カナの取り違えを後で見られるように）
                    merged = sorted(nc + [cd for cd in (best[4] if best else []) if cd[0] not in dict(nc)],
                                    key=lambda v: -v[1])[:3]
                    best = (xs, ch, sc, NARROW_W, merged)
        if best is None:
            break
        xs, ch, sc, adv, cands = best
        out.append(Cell(_PREFER.get(ch, ch), sc, x=xs, w=adv, cands=cands))
        x = xs + adv
    return out


def fit_line(mask, x_range, fonts=FONTS, pitches=(10, 11, 12), y_range=range(0, 5)):
    """行の縦位置・開始位置・間隔・字形を、最初の数文字の照合の平均が最大になるように決め、行全体を読む。
    返り値 (平均スコア, 字形, 間隔, x0, y0, [(文字, スコア)])"""
    ink = mask[:, x_range[0]:x_range[1]].any(axis=0)
    if not ink.any():
        return None
    first = int(np.argmax(ink)) + x_range[0]
    best = None
    for font in fonts:
        for p in pitches:
            # 最初の文字の左端は、インクの最初の列から 0〜3 画素左（字形の左の余白）
            for x0 in range(max(0, first - 3), first + 1):
                for y0 in y_range:
                    cells = read_cells(mask, x0, p, FIT_CELLS, y0, font, shifts=False)
                    sc = [s for ch, s in cells if ch != " "]
                    if not sc:
                        continue
                    cand = (float(np.mean(sc)), len(sc), font, p, x0, y0)
                    if best is None or cand[:2] > best[:2]:
                        best = cand
    if best is None:
        return None
    _, _, font, p, x0, y0 = best
    cells = read_adaptive(mask, x0, p, x_range[1], y0, font)
    sc = [s for ch, s in cells if ch != " "]
    return float(np.mean(sc)) if sc else 1.0, font, p, x0, y0, cells


# 枠の種類ごとの行の位置（GBA座標、行の帯）と文字の範囲。実機の撮影で決めた
# 会話: 白い枠の内側 x 14..228。1行目の字形のマスの上端 y=122、2行目 y=138 前後
# 戦闘: 白線の内側（紺地）x 10..230, y 120..153。1行目 y=122、2行目 y=138 前後
BOXES = {
    "dialog": {"lines": [(119, 136), (135, 152)], "x": (14, 228)},
    # 戦闘の文は normal の字形だけ（話し手の性別で変わるのは会話だけ。候補を絞ると速く、取り違えも減る）
    "battle": {"lines": [(120, 137), (136, 153)], "x": (11, 229), "fonts": ("normal",)},
    # 戦闘の「〜は どうする?」: 右半分に たたかう/バッグ… の枠があるので左だけ
    "battle_menu": {"lines": [(120, 137), (136, 153)], "x": (11, 134), "fonts": ("normal",)},
    # ポケモンの情報（つよさをみる）1ページ目の「トレーナーメモ」。1行目に「〜なせいかく Lv5のとき」（2026-12-06 実機）
    "memo": {"lines": [(117, 134), (131, 148)], "x": (14, 230), "fonts": ("normal",)},
}

# 行の読み取りの結果の控え（2値化した行が前と同じなら読み直さない。1行目が同じで2行目だけ表示中のときに効く）
_LINE_CACHE = {}
_LINE_CACHE_MAX = 512
cache_stats = {"hit": 0, "miss": 0}


def _fit_line_cached(mask, x_range, fonts, y_range):
    key = (mask.shape, np.packbits(mask).tobytes(), tuple(x_range), tuple(fonts), y_range.start, y_range.stop)
    r = _LINE_CACHE.get(key)
    if r is not None:
        cache_stats["hit"] += 1
        return r
    cache_stats["miss"] += 1
    r = fit_line(mask, x_range, fonts=fonts, y_range=y_range)
    if len(_LINE_CACHE) >= _LINE_CACHE_MAX:
        _LINE_CACHE.pop(next(iter(_LINE_CACHE)))
    _LINE_CACHE[key] = r
    return r


def read_box(gba, kind="dialog", fonts=None, min_score=0.6):
    """メッセージ枠の文字を行ごとに読む。戻り値 [{"text", "score", "font", "pitch", "x0", "y", "cells"}]。
    cells は読んだ文字（Cell: 文字・スコア・位置・候補）。スコアが min_score 未満の文字は text では "?" になる"""
    spec = BOXES[kind]
    fonts = fonts or spec.get("fonts", FONTS)
    out = []
    xa, xb = spec["x"]
    for (ya, yb) in spec["lines"]:
        # 2値化は枠の内側だけで行う（枠の外の地図の色が混ざると、文字が「最も遠い色」でなくなる）
        mask = np.zeros((yb - ya, gba.shape[1]), dtype=bool)
        mask[:, xa:xb] = fg_mask(gba[ya:yb, xa:xb])
        r = _fit_line_cached(mask, spec["x"], fonts, range(0, yb - ya - GLYPH_H + 1))
        if r is None:
            out.append({"text": "", "score": 1.0, "cells": []})
            continue
        sc, font, p, x0, y0, cells = r
        text = "".join(ch if (ch == " " or s >= min_score) else "?" for ch, s in cells).rstrip()
        out.append({"text": text, "score": round(sc, 3), "font": font, "pitch": p, "x0": x0, "y": ya + y0,
                    "cells": list(cells[:len(text)])})
    return out


def line_chars(lines):
    """read_box の行 → 文（行を改行でつないだもの）の1文字ずつに対応する詳細 [dict or None]（改行は None）"""
    out = []
    first = True
    for ln in lines:
        if not ln.get("text"):
            continue
        if not first:
            out.append(None)
        first = False
        for c, ch in zip(ln.get("cells", []), ln["text"]):
            d = c.to_dict(y=ln.get("y")) if isinstance(c, Cell) else {"ch": ch}
            d["ch"] = ch           # "?" に置き換えた文字は "?" のまま（候補は cands に残る）
            out.append(d)
    return out


def read_text(frame, kind="dialog", off=None):
    """撮影画像（またはGBA画像）からメッセージ枠の文字を読み、行を改行でつないだ文字列とスコアを返す"""
    if off is None and frame.shape[1] != GBA_W:
        off = calibrate_offset(frame)
    g = sample_gba(frame, off=off or (0, 0))
    return read_gba(g, kind)


def read_gba(g, kind="dialog"):
    """GBA画像（240x160）からメッセージ枠の文字を読む。(文, スコア, 行)。評価（scripts/ocr_eval.py）も同じ入口を使う"""
    lines = read_box(g, kind)
    text = "\n".join(l["text"] for l in lines if l["text"])
    sc = [l["score"] for l in lines if l["text"]]
    return text, (min(sc) if sc else 1.0), lines


# ---------- 試験用: 文字を描く（DRY_RUN の仮想ゲームが、実機と同じ字形で文を出すため） ----------

def render_text(gba, text, kind="battle", font="normal", pitch=None):
    """gba（240x160）のメッセージ枠に text（改行で2行まで）を描く。地の色は枠の中の色を使う"""
    spec = BOXES[kind]
    xa, xb = spec["x"]
    f = np.array(Image.open(FONT_DIR / f"japanese_{font}.png"))
    inv = {}
    for code, ch in charmap().items():
        inv.setdefault(ch, code)
    for k, v in _PREFER.items():
        if k in inv:
            inv[v] = inv[k]
    p = pitch or (11 if font == "female" else 10)
    ya, yb = spec["lines"][0][0], spec["lines"][-1][1]
    bg = np.median(gba[ya:yb, xa:xb].reshape(-1, 3), axis=0)
    gba[ya:yb, xa:xb] = bg            # 前の文を消す
    bright = bg.mean() > 128
    for li, line in enumerate(text.split(chr(10))[:2]):
        ya, yb = spec["lines"][li]
        fg = np.array((80, 80, 80) if bright else (248, 248, 248), np.uint8)
        sh = np.array((176, 176, 176) if bright else (112, 112, 112), np.uint8)
        y0 = ya + 3
        for i, ch in enumerate(line):
            code = inv.get(ch)
            if code is None or ch == " ":
                continue
            r, c = code // 16, code % 16
            cell = f[r * 16:r * 16 + GLYPH_H, c * 16:c * 16 + GLYPH_W]
            x0 = xa + 5 + i * p
            sub = gba[y0:y0 + GLYPH_H, x0:x0 + GLYPH_W]
            if sub.shape[:2] != (GLYPH_H, GLYPH_W):
                break
            sub[cell == 2] = sh
            sub[cell == 1] = fg
    return gba
