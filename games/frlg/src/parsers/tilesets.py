"""タイルセットの解析（src/data/tilesets/{headers,graphics,metatiles}.h に書かれたパスを辿る）
- metatiles.bin : 1メタタイル = 8タイル×u16（下層4・上層4、各 tile=bit0-9, hflip=bit10, vflip=bit11, pal=bit12-15）
- metatile_attributes.bin : 1メタタイル = u32（ビット割当は src/fieldmap.c の sMetatileAttrMasks）
- tiles.png : 4bpp インデックスカラー画像（8x8タイルを横16枚並び）
- palettes/NN.pal : JASC-PAL
"""
import re
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from PIL import Image

from common.paths import PFR

NUM_TILES_IN_PRIMARY = 640       # include/fieldmap.h
NUM_METATILES_IN_PRIMARY = 640
NUM_PALS_IN_PRIMARY = 7
NUM_PALS_TOTAL = 13

ATTR_FIELDS = {   # src/fieldmap.c sMetatileAttrMasks / sMetatileAttrShifts
    "behavior": (0x000001FF, 0),
    "terrain": (0x00003E00, 9),
    "attr2": (0x0003C000, 14),
    "attr3": (0x00FC0000, 18),
    "encounter_type": (0x07000000, 24),
    "attr5": (0x18000000, 27),
    "layer_type": (0x60000000, 29),
    "attr7": (0x80000000, 31),
}


def decode_attr(a: int, name: str) -> int:
    m, s = ATTR_FIELDS[name]
    return (a & m) >> s


@dataclass
class Tileset:
    symbol: str
    is_secondary: bool
    dir: Path | None
    tiles: np.ndarray | None = None          # (N, 8, 8) uint8 パレット番号
    palettes: list = field(default_factory=list)  # [16x(r,g,b)] × 16
    metatiles: np.ndarray | None = None      # (M, 8) uint16
    attributes: np.ndarray | None = None     # (M,) uint32
    errors: list = field(default_factory=list)


def _parse_headers():
    txt = (PFR / "src/data/tilesets/headers.h").read_text(encoding="utf-8")
    heads = {}
    for m in re.finditer(r"const struct Tileset (gTileset_\w+)\s*=\s*\{(.*?)\};", txt, re.S):
        body = m.group(2)
        g = lambda k: (re.search(rf"\.{k}\s*=\s*(\w+)", body) or [None, None])[1]
        heads[m.group(1)] = {"isSecondary": g("isSecondary") == "TRUE", "tiles": g("tiles"),
                             "palettes": g("palettes"), "metatiles": g("metatiles"),
                             "metatileAttributes": g("metatileAttributes"), "callback": g("callback")}
    return heads


def _parse_incbins(fname):
    txt = (PFR / fname).read_text(encoding="utf-8")
    out = {}
    for m in re.finditer(r"(g\w+)\[\](?:\[\d+\])?\s*=\s*(?:\{(.*?)\};|INCBIN_\w+\(\"([^\"]+)\"\))", txt, re.S):
        sym = m.group(1)
        if m.group(3):
            out[sym] = [m.group(3)]
        else:
            out[sym] = re.findall(r"INCBIN_\w+\(\"([^\"]+)\"\)", m.group(2) or "")
    return out


def read_jasc(path: Path):
    lines = path.read_text().split()
    assert lines[0] == "JASC-PAL"
    n = int(lines[2])
    vals = list(map(int, lines[3:3 + n * 3]))
    return [tuple(vals[i:i + 3]) for i in range(0, n * 3, 3)]


def load_tilesets() -> dict:
    heads = _parse_headers()
    gfx = _parse_incbins("src/data/tilesets/graphics.h")
    gfx.update({k: v for k, v in _parse_incbins("src/graphics.c").items() if k.startswith("gTileset")})  # General等はここ
    mts = _parse_incbins("src/data/tilesets/metatiles.h")
    out = {}
    for sym, h in heads.items():
        tiles_path = (gfx.get(h["tiles"]) or [None])[0]
        d = (PFR / tiles_path).parent if tiles_path else None
        ts = Tileset(sym, h["isSecondary"], d)
        try:
            img = Image.open(d / "tiles.png")
            if img.mode != "P":
                ts.errors.append(f"tiles.png がインデックスカラーではない: {img.mode}")
            arr = np.array(img)
            h8, w8 = arr.shape[0] // 8, arr.shape[1] // 8
            # PNGのパレット番号は0-15（4bpp）。念のため下位4ビットを使用
            ts.tiles = (arr[:h8 * 8, :w8 * 8].reshape(h8, 8, w8, 8).transpose(0, 2, 1, 3).reshape(-1, 8, 8) & 0x0F)
        except Exception as e:
            ts.errors.append(f"tiles: {e}")
        for p in (gfx.get(h["palettes"]) or []):
            pal = PFR / p.replace(".gbapal", ".pal")
            try:
                ts.palettes.append(read_jasc(pal))
            except Exception as e:
                ts.errors.append(f"palette {pal.name}: {e}"); ts.palettes.append([(0, 0, 0)] * 16)
        try:
            ts.metatiles = np.fromfile(PFR / mts[h["metatiles"]][0], dtype="<u2").reshape(-1, 8)
            ts.attributes = np.fromfile(PFR / mts[h["metatileAttributes"]][0], dtype="<u4")
            if len(ts.attributes) != len(ts.metatiles):
                ts.errors.append(f"メタタイル数{len(ts.metatiles)}と属性数{len(ts.attributes)}が不一致")
        except Exception as e:
            ts.errors.append(f"metatiles: {e}")
        out[sym] = ts
    return out
