"""既存のバイナリを各方式で圧縮して、容量を比べる（Phase 9-1）。

評価は「圧縮後のバイト数」だけでなく、**セーブに置く総容量**（ヘッダー＋4 バイト整列＋展開コード）で行う。
GBA BIOS の SWI で展開できる方式は、ゲーム内の展開コードがほぼ要らない（16 バイト程度）のが強み。

使い方:
  python tools/analysis/compress_bench.py              # 既定の一式
  python tools/analysis/compress_bench.py a.bin b.bin  # 任意のファイル
"""
from __future__ import annotations

import lzma
import sys
import zlib
from collections import Counter
from heapq import heapify, heappop, heappush
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BUILD = ROOT / 'build'

# 既定の対象（名前, ファイル）
TARGETS = [
    ('hexpad v2', BUILD / 'hexpad2_switch_jp_fr.bin'),
    ('launcher2', BUILD / 'launcher2_device.bin'),
    ('resident', BUILD / 'resident_device.bin'),
    ('resident(TRACE)', BUILD / 'resident_device_trace.bin'),
    ('dense', BUILD / 'dense_switch_jp_fr.bin'),
    ('band', BUILD / 'band_device.bin'),
]

# ゲーム内の展開コードの大きさ（バイト）。BIOS を呼ぶだけのものは小さい。
DECODER = {
    'そのまま': 0,
    'BIOS LZ77(LZ10)': 16,      # r0=元, r1=先, swi 0x11
    'BIOS RLE': 16,             # swi 0x14
    'BIOS Huffman(4bit)': 16,   # swi 0x13
    'BIOS Huffman(8bit)': 16,
    'LZ77+半語分割': 16 + 40,   # 展開後に高位/低位バイトを織り直す処理が要る
    'DEFLATE(zlib)': 2000,      # 自前の展開コードが必要（参考値）
    'LZMA': 3000,               # 同上（参考値）
}


# ---------------------------------------------------------------- GBA BIOS LZ77 (LZ10)
def lz10(data: bytes, vram_safe: bool = True) -> bytes:
    """GBA BIOS の SWI 0x11/0x12 が展開できる形。vram_safe なら距離 1 を使わない"""
    out = bytearray()
    out += bytes([0x10, len(data) & 0xFF, (len(data) >> 8) & 0xFF, (len(data) >> 16) & 0xFF])
    i = 0
    while i < len(data):
        flags_at = len(out)
        out.append(0)
        flags = 0
        for b in range(8):
            if i >= len(data):
                break
            best_len, best_disp = 0, 0
            start = max(0, i - 4096)
            maxlen = min(18, len(data) - i)
            if maxlen >= 3:
                for j in range(i - 1, start - 1, -1):
                    disp = i - j
                    if vram_safe and disp < 2:
                        continue
                    n = 0
                    while n < maxlen and data[j + n] == data[i + n]:
                        n += 1
                    if n > best_len:
                        best_len, best_disp = n, disp
                        if n == maxlen:
                            break
            if best_len >= 3:
                flags |= 0x80 >> b
                v = ((best_len - 3) << 12) | (best_disp - 1)
                out += bytes([v >> 8, v & 0xFF])
                i += best_len
            else:
                out.append(data[i])
                i += 1
        out[flags_at] = flags
    while len(out) % 4:
        out.append(0)
    return bytes(out)


def lz10_check(comp: bytes, orig: bytes) -> bool:
    """展開して元に戻るかを確かめる（BIOS と同じ手順）"""
    size = comp[1] | comp[2] << 8 | comp[3] << 16
    out = bytearray()
    i = 4
    while len(out) < size:
        flags = comp[i]; i += 1
        for b in range(8):
            if len(out) >= size:
                break
            if flags & (0x80 >> b):
                v = comp[i] << 8 | comp[i + 1]; i += 2
                n, disp = (v >> 12) + 3, (v & 0xFFF) + 1
                for _ in range(n):
                    out.append(out[-disp])
            else:
                out.append(comp[i]); i += 1
    return bytes(out) == orig


# ---------------------------------------------------------------- GBA BIOS RLE
def rle(data: bytes) -> bytes:
    out = bytearray([0x30, len(data) & 0xFF, (len(data) >> 8) & 0xFF, (len(data) >> 16) & 0xFF])
    i = 0
    while i < len(data):
        run = 1
        while i + run < len(data) and data[i + run] == data[i] and run < 130:
            run += 1
        if run >= 3:
            out.append(0x80 | (run - 3)); out.append(data[i]); i += run
        else:
            j = i
            lit = bytearray()
            while j < len(data) and len(lit) < 128:
                r = 1
                while j + r < len(data) and data[j + r] == data[j] and r < 3:
                    r += 1
                if r >= 3:
                    break
                lit.append(data[j]); j += 1
            out.append(len(lit) - 1); out += lit; i = j
    while len(out) % 4:
        out.append(0)
    return bytes(out)


# ---------------------------------------------------------------- Huffman（大きさの計算）
def huff_size(data: bytes, bits: int) -> int:
    """GBA BIOS の SWI 0x13 の形にしたときの総バイト数（木＋ビット列）。符号長から計算する"""
    if bits == 4:
        syms = []
        for b in data:
            syms += [b & 0xF, b >> 4]
    else:
        syms = list(data)
    freq = Counter(syms)
    if len(freq) == 1:
        nbits = len(syms)
    else:
        h = [[f, i, [s]] for i, (s, f) in enumerate(freq.items())]
        heapify(h)
        depth = {s: 0 for s in freq}
        k = len(h)
        while len(h) > 1:
            f1, _, s1 = heappop(h); f2, _, s2 = heappop(h)
            for s in s1 + s2:
                depth[s] += 1
            heappush(h, [f1 + f2, k, s1 + s2]); k += 1
        nbits = sum(freq[s] * depth[s] for s in freq)
    tree = 1 + 2 * len(freq)                      # 木の大きさ（1 バイト＋節と葉）
    tree += tree % 2
    return 4 + tree + (nbits + 31) // 32 * 4      # ヘッダー 4＋木＋32 ビット単位のビット列


# ---------------------------------------------------------------- Thumb 向けの前処理
def split_halfwords(data: bytes) -> bytes:
    """16 ビット命令の上位バイトと下位バイトを分けて並べる（似た上位バイトが固まる）"""
    lo = data[0::2]; hi = data[1::2]
    return bytes(lo) + bytes(hi)


def methods(data: bytes) -> dict[str, int]:
    res = {'そのまま': len(data) + (-len(data)) % 4}
    c = lz10(data)
    assert lz10_check(c, data), 'LZ77 の展開が元に戻らない'
    res['BIOS LZ77(LZ10)'] = len(c)
    res['BIOS RLE'] = len(rle(data))
    res['BIOS Huffman(4bit)'] = huff_size(data, 4)
    res['BIOS Huffman(8bit)'] = huff_size(data, 8)
    res['LZ77+半語分割'] = len(lz10(split_halfwords(data)))
    res['DEFLATE(zlib)'] = len(zlib.compress(data, 9)) + 4
    res['LZMA'] = len(lzma.compress(data, format=lzma.FORMAT_RAW,
                                    filters=[{'id': lzma.FILTER_LZMA2, 'preset': 9}])) + 4
    try:
        import lz4.block  # type: ignore
        res['LZ4'] = len(lz4.block.compress(data, mode='high_compression', store_size=False)) + 4
        DECODER.setdefault('LZ4', 300)
    except Exception:
        pass
    return res


def table(name: str, data: bytes) -> list[str]:
    res = methods(data)
    n = len(data)
    rows = [f'### {name}（{n} バイト）', '',
            '| 方式 | 圧縮後 | 展開コード | 総容量 | 元に対する割合 |', '|---|---:|---:|---:|---:|']
    best = min(res.items(), key=lambda kv: kv[1] + DECODER.get(kv[0], 0))
    for k, v in sorted(res.items(), key=lambda kv: kv[1] + DECODER.get(kv[0], 0)):
        d = DECODER.get(k, 0)
        tot = v + d
        mark = ' ←最小' if k == best[0] else ''
        rows.append(f'| {k}{mark} | {v} | {d} | {tot} | {tot / n * 100:.0f}% |')
    rows.append('')
    return rows


def main(argv):
    targets = [(Path(a).stem, Path(a)) for a in argv] if argv else TARGETS
    blobs = []
    out = ['# 圧縮率の実測（Phase 9-1）', '',
           '「展開コード」はゲーム内に置く展開処理の見積もり。BIOS の SWI を呼ぶだけなら 16 バイト程度、',
           '自前の展開器が要る方式は参考値。総容量 = 圧縮後 ＋ 展開コード。', '']
    for name, p in targets:
        if not p.exists():
            out.append(f'（{name}: {p} が無い）'); continue
        d = p.read_bytes()
        blobs.append((name, d))
        out += table(name, d)
    if len(blobs) > 1:
        joined = b''.join(d for _, d in blobs)
        out += table('まとめて 1 つに（' + '＋'.join(n for n, _ in blobs) + '）', joined)
        indiv = {}
        for _, d in blobs:
            for k, v in methods(d).items():
                indiv[k] = indiv.get(k, 0) + v
        out += ['### 個別圧縮の合計 vs まとめ圧縮', '', '| 方式 | 個別の合計 | まとめて | 差 |', '|---|---:|---:|---:|']
        tog = methods(joined)
        for k in sorted(indiv, key=lambda k: tog.get(k, 1 << 30)):
            if k in tog:
                out.append(f'| {k} | {indiv[k]} | {tog[k]} | {tog[k] - indiv[k]:+d} |')
        out.append('')
    print('\n'.join(out))


if __name__ == '__main__':
    main(sys.argv[1:])
