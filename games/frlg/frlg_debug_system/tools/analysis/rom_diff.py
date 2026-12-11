#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""2 つの ROM をバイト単位で比較し、差分を領域ごとにまとめる。

使い方: python rom_diff.py <romA> <romB> [--base 0x08000000] [--gran 0x1000]
"""
import sys
import numpy as np

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass


def load(p):
    return np.fromfile(p, dtype=np.uint8)


def runs(mask):
    """True の連続区間を (start, end) で返す。"""
    if not mask.any():
        return []
    d = np.diff(mask.astype(np.int8))
    starts = list(np.flatnonzero(d == 1) + 1)
    ends = list(np.flatnonzero(d == -1) + 1)
    if mask[0]:
        starts = [0] + starts
    if mask[-1]:
        ends = ends + [len(mask)]
    return list(zip(starts, ends))


def main(argv):
    a_path, b_path = argv[0], argv[1]
    base = 0x08000000
    gran = 0x1000
    for i, t in enumerate(argv[2:]):
        if t == "--base":
            base = int(argv[2 + i + 1], 0)
        if t == "--gran":
            gran = int(argv[2 + i + 1], 0)
    a = load(a_path)
    b = load(b_path)
    n = min(len(a), len(b))
    print("A = %s (%d bytes)" % (a_path, len(a)))
    print("B = %s (%d bytes)" % (b_path, len(b)))
    diff = a[:n] != b[:n]
    nd = int(diff.sum())
    print("比較長 : 0x%X, 異なるバイト数 : %d (%.4f%%)" % (n, nd, 100.0 * nd / n))

    # 粒度ごとのブロック集計
    nblk = n // gran
    blk = diff[:nblk * gran].reshape(nblk, gran).sum(axis=1)
    hit = np.flatnonzero(blk)
    print("差分を含む 0x%X ブロック : %d / %d" % (gran, len(hit), nblk))

    # 連続するブロックをまとめて表示
    bm = blk > 0
    print("\n-- 差分ブロックの連続区間 (アドレス, ブロック数, 異なるバイト数) --")
    for s, e in runs(bm):
        cnt = int(blk[s:e].sum())
        print("0x%08X - 0x%08X  blocks=%4d  diff_bytes=%d" % (
            base + s * gran, base + e * gran - 1, e - s, cnt))

    # バイト単位の連続区間（細かいものだけ上位表示）
    br = runs(diff)
    print("\n-- バイト単位の連続差分区間: %d 本 --" % len(br))
    br_sorted = sorted(br, key=lambda r: -(r[1] - r[0]))
    print("長い順 上位 20 本:")
    for s, e in br_sorted[:20]:
        print("  0x%08X - 0x%08X  len=%d" % (base + s, base + e - 1, e - s))
    lens = np.array([e - s for s, e in br])
    if len(lens):
        print("区間長: min=%d median=%d mean=%.1f max=%d" % (
            lens.min(), int(np.median(lens)), lens.mean(), lens.max()))
    print("\n-- 先頭 40 本の区間 --")
    for s, e in br[:40]:
        print("  0x%08X - 0x%08X  len=%d" % (base + s, base + e - 1, e - s))


if __name__ == "__main__":
    main(sys.argv[1:])
