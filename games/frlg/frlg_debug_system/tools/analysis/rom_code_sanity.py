#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Thumb の BL 対の整合と LZ77 ブロックの復号可否で ROM の素性を測る。

使い方: python rom_code_sanity.py <rom> [<rom> ...]
"""
import sys
import numpy as np

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass


def bl_pairs(X, lo, hi):
    """Thumb の BL 上位ハーフワード (0xF000-0xF7FF) の直後が
    下位ハーフワード (0xF800-0xFFFF) になっている割合。"""
    h = np.frombuffer(X[lo:hi].tobytes(), dtype="<u2")
    up = (h >= 0xF000) & (h <= 0xF7FF)
    up = up[:-1]
    nxt = h[1:]
    ok = up & (nxt >= 0xF800)
    return int(up.sum()), int(ok.sum())


def lz77_scan(X, lo, hi, limit=None):
    d = X.tobytes()
    ok = 0
    tried = 0
    for p in range(lo, hi, 4):
        if d[p] != 0x10:
            continue
        size = d[p + 1] | (d[p + 2] << 8) | (d[p + 3] << 16)
        if size < 32 or size > 0x8000:
            continue
        tried += 1
        out = bytearray()
        q = p + 4
        bad = False
        try:
            while len(out) < size:
                fl = d[q]; q += 1
                for b in range(8):
                    if len(out) >= size:
                        break
                    if fl & (0x80 >> b):
                        v = (d[q] << 8) | d[q + 1]; q += 2
                        n = (v >> 12) + 3
                        disp = (v & 0xFFF) + 1
                        if disp > len(out):
                            bad = True
                            break
                        for _ in range(n):
                            out.append(out[len(out) - disp])
                            if len(out) >= size:
                                break
                    else:
                        out.append(d[q]); q += 1
                if bad:
                    break
        except IndexError:
            bad = True
        if not bad and len(out) == size:
            ok += 1
        if limit and tried >= limit:
            break
    return tried, ok


def main(argv):
    for p in argv:
        X = np.fromfile(p, dtype=np.uint8)
        print("=== %s ===" % p)
        for lo, hi, name in ((0x000000, 0x100000, "0x08000000-0x080FFFFF (コード域)"),
                             (0x300000, 0x400000, "0x08300000-0x083FFFFF (データ域)")):
            up, ok = bl_pairs(X, lo, hi)
            print("  %s : BL上位 %6d 本, 直後が下位 %6d 本 (%.2f%%)" % (
                name, up, ok, 100.0 * ok / max(1, up)))
        tried, ok = lz77_scan(X, 0x000000, 0x800000)
        print("  LZ77 候補 %d 件中 復号成功 %d 件 (%.2f%%)" % (tried, ok, 100.0 * ok / max(1, tried)))


if __name__ == "__main__":
    main(sys.argv[1:])
