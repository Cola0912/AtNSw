"""デバッグ表示に、ゲームの手持ち画面の見た目を使う（pokefirered の画像とタイルマップから描く）。

ゲーム由来の画像なので、作った画像はファイルに保存せず、127.0.0.1 の配信サーバーからだけ返す。
- party_png(states): 手持ち画面の背景（240x160）。states は 6 枠ぶんの "n"（通常）/"s"（選択中）/"f"（ひんし）/"e"（空き）
- icon_png(species): 手持ちアイコン（32x64、2コマ。色 0 は透明）
- colors(): HP バーの色など（パレットの番号は src/data/party_menu.h の値）
"""
import io
import struct
from functools import lru_cache

from PIL import Image

from common.paths import PFR

PM = PFR / "graphics" / "party_menu"
# src/data/party_menu.h
PAL_OFF1, PAL_OFF2 = (4, 5, 6), (1, 7, 8)
BOX_PAL = {"n": ((52, 53, 54), (49, 55, 56)),          # sPartyBoxEmptySlotPalIds1/2（ふだんの枠）
           "s": ((116, 117, 118), (97, 103, 104)),     # sPartyBoxCurrSelectionPalIds1/2
           "f": ((84, 85, 86), (81, 87, 88)),          # sPartyBoxFaintedPalIds1/2
           "e": None}                                   # 空き枠は窓のパレットのまま（LoadPartyBoxPalette を通らない）
HP_PAL = {"green": (57, 58), "yellow": (73, 74), "red": (89, 90)}
# sSinglePartyMenuWindowTemplate: (左, 上, 幅, 高さ)（タイル）。パレット番号は 3 + 枠の番号
WINDOWS = [(1, 3, 10, 7)] + [(12, 1 + 3 * i, 18, 3) for i in range(5)]


@lru_cache(None)
def _sheet():
    bg = Image.open(PM / "bg.png")
    pal = bg.getpalette()[:176 * 3]
    px = bg.load()
    w, h = bg.size
    tiles = [[[px[tx * 8 + x, ty * 8 + y] & 15 for x in range(8)] for y in range(8)]
             for ty in range(h // 8) for tx in range(w // 8)]
    return tiles, [tuple(pal[i * 3:i * 3 + 3]) for i in range(176)]


def _put(o, tiles, t, colors, px, py, hf=0, vf=0):
    if t >= len(tiles):
        return
    for y in range(8):
        row = tiles[t][7 - y if vf else y]
        for x in range(8):
            o[px + x, py + y] = colors[row[7 - x if hf else x]]


def _png(img):
    b = io.BytesIO()
    img.save(b, "PNG")
    return b.getvalue()


@lru_cache(64)
def party_png(states="nnnnnn"):
    tiles, pal = _sheet()
    out = Image.new("RGB", (256, 256))
    o = out.load()
    m = (PM / "bg.bin").read_bytes()
    for i in range(1024):
        e = struct.unpack_from("<H", m, i * 2)[0]
        p = e >> 12
        _put(o, tiles, e & 0x3FF, pal[p * 16:p * 16 + 16], (i % 32) * 8, (i // 32) * 8, e >> 10 & 1, e >> 11 & 1)
    for slot, (l, t, w, h) in enumerate(WINDOWS):
        st = states[slot] if slot < len(states) else "e"
        if st == "e":
            continue                       # 空き枠の色はゲームの別処理で決まる（未調査）。背景のままにする
        colors = list(pal[(3 + slot) * 16:(4 + slot) * 16])
        if BOX_PAL.get(st, BOX_PAL["n"]):
            ids1, ids2 = BOX_PAL.get(st, BOX_PAL["n"])
            for off, idx in zip(PAL_OFF1, ids1):
                colors[off] = pal[idx]
            for off, idx in zip(PAL_OFF2, ids2):
                colors[off] = pal[idx]
        if slot == 0:
            name = "slot_main.bin"
        else:
            name = "slot_wide_empty.bin" if st == "e" else "slot_wide.bin"
        tm = (PM / name).read_bytes()
        for j, tile in enumerate(tm[:w * h]):
            _put(o, tiles, tile, colors, (l + j % w) * 8, (t + j // w) * 8)
    return _png(out.crop((0, 0, 240, 160)))


@lru_cache(512)
def icon_png(species):
    name = species.replace("SPECIES_", "").lower()
    f = PFR / "graphics" / "pokemon" / name / "icon.png"
    if not f.exists():
        return None
    im = Image.open(f).convert("P")
    pal = im.getpalette()
    rgba = Image.new("RGBA", im.size)
    src, dst = im.load(), rgba.load()
    for y in range(im.size[1]):
        for x in range(im.size[0]):
            i = src[x, y]
            dst[x, y] = (0, 0, 0, 0) if i == 0 else (pal[i * 3], pal[i * 3 + 1], pal[i * 3 + 2], 255)
    return _png(rgba)


@lru_cache(None)
def colors():
    _, pal = _sheet()
    hexc = lambda c: "#%02x%02x%02x" % c
    return {"hp": {k: [hexc(pal[a]), hexc(pal[b])] for k, (a, b) in HP_PAL.items()},
            "text": hexc(pal[3 * 16 + 1]), "shadow": hexc(pal[3 * 16 + 2])}
