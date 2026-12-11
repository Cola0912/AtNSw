#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""画面経由で読み出した ROM の内部整合性を検査する。

1. 32bit 語のうち 0x08xxxxxx 形のものが ROM の使用領域に収まるか
2. 48 バイト窓が参照 ROM のどこかに存在するか（素の比較と、ポインタ下位 3 バイトを
   マスクした比較の 2 通り）

使い方: python rom_sanity.py <target.gba> [<reference.gba>]
"""
import sys
import numpy as np

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

W, ST = 48, 4


def used_end(X):
    i = len(X) - 1
    while i >= 0 and X[i] == 0xFF:
        i -= 1
    return i + 1


def ptr_stats(X, label):
    n = len(X) // 4
    w = np.frombuffer(X[:n * 4].tobytes(), dtype="<u4")
    hi = (w >> 24)
    ue = used_end(X)
    m08 = hi == 0x08
    tgt = w[m08] & 0x00FFFFFF
    inside = int((tgt < ue).sum())
    print("%s: 使用領域 0x%06X / 0x08xxxxxx 形の語 %d 本" % (label, ue, int(m08.sum())))
    print("   使用領域内を指す: %d (%.3f%%) / 外を指す: %d (%.3f%%)" % (
        inside, 100.0 * inside / max(1, m08.sum()),
        int(m08.sum()) - inside, 100.0 * (int(m08.sum()) - inside) / max(1, m08.sum())))
    for hv, name in ((0x09, "0x09xxxxxx"), (0x0A, "0x0Axxxxxx")):
        print("   %s 形の語: %d" % (name, int((hi == hv).sum())))
    return ue


def mask_pointers(X):
    """4 バイト境界の語で上位バイトが 0x08 のものは下位 3 バイトを 0 にする。"""
    Y = X.copy()
    n = len(X) // 4
    v = Y[:n * 4].reshape(n, 4)
    m = v[:, 3] == 0x08
    v[m, 0] = 0
    v[m, 1] = 0
    v[m, 2] = 0
    return Y


def hashes(X):
    n = (len(X) - W) // ST + 1
    h = np.zeros(n, dtype=np.uint64)
    step = 200000
    for s in range(0, n, step):
        m = min(step, n - s)
        idxs = ((np.arange(m) + s) * ST)[:, None] + np.arange(W)[None, :]
        blk = X[idxs]
        hh = np.full(m, np.uint64(0xcbf29ce484222325), dtype=np.uint64)
        for j in range(W):
            hh ^= blk[:, j].astype(np.uint64)
            hh *= np.uint64(0x100000001b3)
        h[s:s + m] = hh
    return h


def coverage(T, R, ue, label):
    ht, hr = hashes(T), hashes(R)
    sr = set(hr.tolist())
    pres = np.fromiter((v in sr for v in ht.tolist()), dtype=bool, count=len(ht))
    mask = (np.arange(len(ht)) * ST + W) <= ue
    print("%s: 48B窓が参照 ROM に存在する割合 = 使用領域で %.2f%% (全体 %.2f%%)" % (
        label, 100 * pres[mask].mean(), 100 * pres.mean()))
    return pres, mask


def main(argv):
    T = np.fromfile(argv[0], dtype=np.uint8)
    ue = ptr_stats(T, "対象 " + argv[0])
    if len(argv) > 1:
        R = np.fromfile(argv[1], dtype=np.uint8)
        ptr_stats(R, "参照 " + argv[1])
        coverage(T, R, ue, "素のまま")
        coverage(mask_pointers(T), mask_pointers(R), ue, "ポインタ下位3Bをマスク")


if __name__ == "__main__":
    main(sys.argv[1:])
