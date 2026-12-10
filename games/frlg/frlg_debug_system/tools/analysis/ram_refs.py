"""ROM の中にある「RAM のアドレスらしい 4 バイト」を数えて、どこが使われているかの地図を作る。

ARM/Thumb は 32 ビットの定数をコードのそばの定数プール（4 バイト境界）に置くので、
ROM 全体を 4 バイト境界で見て、値が EWRAM（0x02000000〜0x0203FFFF）か IWRAM（0x03000000〜0x03007FFF）に
入っているものを集めると、ゲームが使う RAM のだいたいの地図になる。
（構造体は base+offset で触るので、指されたアドレスの後ろにどれだけ続くかは分からない。すき間を探す目安として使う）
"""
import sys
from collections import Counter
from pathlib import Path

GAME = Path(__file__).resolve().parents[3]
ROM = GAME / 'data/research/rom/switch_jp_fr.gba'
EWRAM = (0x02000000, 0x02040000)
IWRAM = (0x03000000, 0x03008000)


def refs(rom):
    c = Counter()
    for i in range(0, len(rom) - 3, 4):
        v = int.from_bytes(rom[i:i + 4], 'little')
        if EWRAM[0] <= v < EWRAM[1] or IWRAM[0] <= v < IWRAM[1]:
            c[v] += 1
    return c


def gaps(c, lo, hi, least=64):
    """指されたアドレスの間のすき間（least バイト以上）"""
    ks = sorted(k for k in c if lo <= k < hi)
    out = []
    prev = lo
    for k in ks:
        if k - prev >= least: out.append((prev, k - prev))
        prev = max(prev, k + 4)
    if hi - prev >= least: out.append((prev, hi - prev))
    return out


if __name__ == '__main__':
    rom = ROM.read_bytes()
    c = refs(rom)
    print(f'ROM {len(rom)} バイト、RAM を指す語 {sum(c.values())} 個（違うアドレス {len(c)} 個）')
    for name, (lo, hi) in (('EWRAM', EWRAM), ('IWRAM', IWRAM)):
        g = gaps(c, lo, hi, 64)
        g.sort(key=lambda x: -x[1])
        print(f'\n== {name} 指されたアドレス {sum(1 for k in c if lo <= k < hi)} 個、広いすき間 上位 15')
        for a, n in g[:15]:
            print(f'  {a:08X}〜{a + n - 1:08X}  {n:6d} バイト')
