"""ROM が参照している EWRAM の番地を数えて、上の方の EWRAM の使われ方を割り出す（優先順位 3）。

  python frlg_debug_system/tools/analysis/ewram_refs.py [--from 0x02039000] [--to 0x02040000]

Thumb/ARM のコードは 32 ビットの定数を literal pool に置くので、ROM の中に 4 バイト境界で
0x0203xxxx という値が並んでいる。これを全部拾えば「ROM のコードが名指ししている EWRAM の番地」が分かる。
ただし、基点＋オフセットで触る領域（構造体の後ろの方、配列の途中）は出てこないので、
**出てこない＝空き ではない**。隙間の大きさを見るための材料。
"""
import argparse
import struct
import sys
from collections import Counter
from pathlib import Path

ROM = Path(__file__).resolve().parents[3] / 'data/research/rom/switch_jp_fr.gba'


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--from', dest='lo', type=lambda s: int(s, 0), default=0x02030000)
    ap.add_argument('--to', dest='hi', type=lambda s: int(s, 0), default=0x02040000)
    ap.add_argument('--gap', type=int, default=64, help='これ以上あいていたら隙間として表示')
    a = ap.parse_args()
    d = ROM.read_bytes()
    hits = Counter()
    for off in range(0, len(d) - 3, 4):
        v = struct.unpack_from('<I', d, off)[0]
        if a.lo <= v < a.hi:
            hits[v] += 1
    addrs = sorted(hits)
    print(f'{a.lo:08X}〜{a.hi:08X} を名指ししている定数: {len(addrs)} 種類、のべ {sum(hits.values())} 回')
    if not addrs:
        return
    print(f'一番下 {addrs[0]:08X}  一番上 {addrs[-1]:08X}')
    print('\n--- 64 バイト以上あいている所（数字は前後の名指しの番地）---')
    prev = addrs[0]
    gaps = []
    for x in addrs[1:]:
        if x - prev >= a.gap:
            gaps.append((prev, x, x - prev))
        prev = x
    for lo, hi, n in sorted(gaps, key=lambda t: -t[2])[:20]:
        print(f'  {lo + 4:08X}〜{hi - 1:08X}  {n - 4:6d} バイト')
    print(f'\n--- よく名指しされる番地（上位 12）---')
    for v, c in hits.most_common(12):
        print(f'  {v:08X} {c:4d} 回')


if __name__ == '__main__':
    main()
