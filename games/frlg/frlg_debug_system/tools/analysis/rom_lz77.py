#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""GBA の LZ77 ブロックを数えて、ROM 同士の素性を比べる。

  walk  <rom> <start> <end>            : 区間を LZ77 ブロックの連なりとして辿る
  pair  <romA> <romB> <start> <end>    : 同じオフセットのブロックを 1 個ずつ比べる
  blobs <romA> <lo> <hi> <romB> ...    : 展開結果（sha1）の集合を比べる

アドレスは 0x08000000 を引いたファイル内オフセットで渡す。
"""
import sys
import hashlib
import collections

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass


def rd(p):
    with open(p, "rb") as f:
        return f.read()


def lz77(d, p, maxsz=0x20000, minsz=4):
    """GBA の LZ77（先頭 0x10 + 24bit 展開サイズ）を展開する。
    戻り値は (展開後のバイト列, 次のオフセット) か None。"""
    if p + 4 > len(d) or d[p] != 0x10:
        return None
    size = d[p + 1] | (d[p + 2] << 8) | (d[p + 3] << 16)
    if size < minsz or size > maxsz:
        return None
    out = bytearray()
    q = p + 4
    try:
        while len(out) < size:
            fl = d[q]
            q += 1
            for b in range(8):
                if len(out) >= size:
                    break
                if fl & (0x80 >> b):
                    v = (d[q] << 8) | d[q + 1]
                    q += 2
                    n = (v >> 12) + 3
                    disp = (v & 0xFFF) + 1
                    if disp > len(out):
                        return None
                    for _ in range(n):
                        out.append(out[len(out) - disp])
                        if len(out) >= size:
                            break
                else:
                    out.append(d[q])
                    q += 1
    except IndexError:
        return None
    return bytes(out), q


def walk(d, lo, hi):
    """4 バイト境界を進みながら LZ77 ブロックを拾う。"""
    p = lo
    blocks = []
    while p < hi:
        r = lz77(d, p)
        if r:
            blocks.append((p, r[1] - p, len(r[0])))
            p = (r[1] + 3) & ~3
        else:
            p += 4
    return blocks


def main(argv):
    cmd = argv[0]
    if cmd == "walk":
        d = rd(argv[1])
        lo, hi = int(argv[2], 0), int(argv[3], 0)
        bl = walk(d, lo, hi)
        tot = sum(b[1] for b in bl)
        sz = collections.Counter(b[2] for b in bl)
        print("%s 0x%08X-0x%08X : LZ77 ブロック %d 個 / 圧縮長の合計 %d バイト (区間の %.1f%%)" % (
            argv[1], 0x08000000 + lo, 0x08000000 + hi - 1, len(bl), tot, 100.0 * tot / (hi - lo)))
        print("  展開サイズ 上位: %s" % sz.most_common(10))
    elif cmd == "pair":
        a, b = rd(argv[1]), rd(argv[2])
        lo, hi = int(argv[3], 0), int(argv[4], 0)
        same = out_same = out_diff = only_a = 0
        for p, cl, ul in walk(a, lo, hi):
            rb = lz77(b, p)
            if a[p:p + cl] == b[p:p + cl]:
                same += 1
            elif rb is None:
                only_a += 1
            elif rb[0] == lz77(a, p)[0]:
                out_same += 1
            else:
                out_diff += 1
        print("同一オフセットのブロック比較: 生バイト一致 %d / 展開結果だけ一致 %d / 展開結果も相違 %d / 相手は復号不可 %d" % (
            same, out_same, out_diff, only_a))
    elif cmd == "blobs":
        def collect(path, lo, hi):
            d = rd(path)
            res = {}
            for p in range(lo, min(hi, len(d) - 8)):
                if d[p] != 0x10:
                    continue
                r = lz77(d, p, minsz=32)
                if r:
                    res.setdefault(hashlib.sha1(r[0]).hexdigest(), len(r[0]))
            return res
        base = collect(argv[1], int(argv[2], 0), int(argv[3], 0))
        print("%s: 固有の展開結果 %d 個" % (argv[1], len(base)))
        for p in argv[4:]:
            o = collect(p, 0, 1 << 30)
            print("  %-40s 固有 %5d  一致 %5d" % (p, len(o), len(set(base) & set(o))))
    else:
        print(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
