"""画面の一番上に出ている「状態表示の帯」を読む。

帯は frlg_debug_system の band.s が VBlank ごとに描いている。
1 マス（8×8 ドット）= 4×4 ブロック、1 ブロック = 2×2 ドットで 1 ビット。
白 = 1、暗い色 = 0。左が下位ビット、上の行が下位ニブル。8 マスで 16 バイト。

16 バイトの中身:
  [0,1] 目印 D5 3B / [2,3] フレーム数 / [4..7] gRngValue /
  [8,9] X / [10,11] Y / [12] mapGroup / [13] mapNum / [14,15] 0〜13 の和

カメラ越しだと切り出しが 1〜2 ドットずれるので、ずらしながら目印と和が合う位置を探す。
"""
import struct

import numpy as np

MAGIC = b'\xd5\x3b'
TILES = 8
NBYTES = TILES * 2


def _gray(img):
    g = np.asarray(img)
    if g.ndim == 3:
        g = g.mean(axis=2)
    return g.astype(np.float32)


def _blocks(g, y0, x0, tiles=TILES):
    """各ブロック（2×2 ドット）の明るさ。戻り値 (tiles, 4, 4)。画像は GBA の 240×160 前提"""
    out = np.zeros((tiles, 4, 4), np.float32)
    h, w = g.shape
    for t in range(tiles):
        for r in range(4):
            y = y0 + r * 2
            if y < 0 or y + 2 > h:
                return None
            for c in range(4):
                x = x0 + t * 8 + c * 2
                if x < 0 or x + 2 > w:
                    return None
                out[t, r, c] = g[y:y + 2, x:x + 2].mean()
    return out


def _bytes_from(b):
    lo, hi = float(b.min()), float(b.max())
    if hi - lo < 20:
        return None, 0.0
    th = (lo + hi) / 2
    bits = b > th
    margin = min(float(b[bits].min() - th) if bits.any() else 0.0,
                 float(th - b[~bits].max()) if (~bits).any() else 0.0)
    data = bytearray()
    for t in range(b.shape[0]):
        v = 0
        for r in range(4):
            v |= sum(int(bits[t, r, c]) << c for c in range(4)) << (4 * r)
        data += struct.pack('<H', v)
    return bytes(data), margin


def _ok(data):
    return (data is not None and data[:2] == MAGIC
            and (sum(data[:14]) & 0xFFFF) == struct.unpack_from('<H', data, 14)[0])


def read_raw(img, row=0, col=0, search=2):
    """帯の 16 バイトを読む。戻り値 (データ, 余裕, ずれ(dy,dx))。見つからなければ (None, 0, None)"""
    g = _gray(img)
    best = (None, -1.0, None)
    for dy in range(-search, search + 1):
        for dx in range(-search, search + 1):
            b = _blocks(g, row * 8 + dy, col * 8 + dx)
            if b is None:
                continue
            data, margin = _bytes_from(b)
            if _ok(data) and margin > best[1]:
                best = (data, margin, (dy, dx))
    return best


def decode(img, row=0, col=0, search=2):
    """帯を読んで中身を返す。目印か和が合わなければ None"""
    data, margin, off = read_raw(img, row, col, search)
    if data is None:
        return None
    frame, rng, x, y = struct.unpack_from('<HIHH', data, 2)
    return {'frame': frame, 'rng': rng, 'x': x, 'y': y,
            'map_group': data[12], 'map_num': data[13], 'margin': round(margin, 1), 'offset': off}
