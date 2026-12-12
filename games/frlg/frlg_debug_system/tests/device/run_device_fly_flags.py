"""実機: カントーの街すべてに そらをとぶ で行けるようにする（行ったことがある旗を立てる）。RAM だけ。

  python frlg_debug_system/tests/device/run_device_fly_flags.py

旗は SaveBlock1+0x0EE0 からのビット列（pokefirered include/global.h の struct SaveBlock1.flags）。
FLAG_WORLD_MAP_* は SYS_FLAGS(0x800)+0x90〜（include/constants/flags.h）。
立てるのは region_map.c の sMapFlyDestinations にあるカントーの行き先だけ:
  0x890〜0x89A マサラ・トキワ・ニビ・ハナダ・シオン・クチバ・タマムシ・セキチク・グレン・セキエイこうげん・ヤマブキ
  0x8A2 4ばんどうろのポケモンセンター、0x8A3 10ばんどうろのポケモンセンター
ナナシマ（0x89B〜0x8A1）は触らない。

書く前に、番地が正しいかを バッジの旗（FLAG_BADGE01_GET = 0x820〜）で確かめる。
いまのバッジ数と合わなければ何も書かない。ほかのビットは OR で残す。
必ずフィールドで、ポケモンセンターのパソコンの真下・上向きから始める。
"""
import sys
from pathlib import Path

SYS = Path(__file__).resolve().parents[2]
GAME = SYS.parent
sys.path[:0] = [str(SYS / 'tools' / 'installer'), str(GAME / 'scripts'), str(GAME / 'src')]

SB1PTR = 0x03004238
FLAGS = 0x0EE0
BADGE1 = 0x820
FLY = list(range(0x890, 0x89B)) + [0x8A2, 0x8A3]
BADGES_NOW = 4


def want_bytes(flags):
    out = {}
    for f in flags:
        out[f >> 3] = out.get(f >> 3, 0) | (1 << (f & 7))
    return out


def main():
    import boot
    import box_ace
    import env_check
    io = box_ace.Io(note='そらをとぶの旗')
    try:
        h = boot.open_v2_module(io)
        if not env_check.check(h):
            print('環境に気になる所があるので書かない'); h.exit(); return 1
        sb1 = int.from_bytes(h.dump(SB1PTR, 4), 'little')
        base = sb1 + FLAGS
        badge = h.dump(base + (BADGE1 >> 3), 1)[0]
        print(f'SaveBlock1 {sb1:08X}、バッジの旗の 1 バイト = {badge:02X}', flush=True)
        if badge != (1 << BADGES_NOW) - 1:
            print(f'バッジ {BADGES_NOW} 個なら {(1 << BADGES_NOW) - 1:02X} のはず。番地が違うかもしれないので書かない')
            h.exit(); return 1
        for idx, bits in sorted(want_bytes(FLY).items()):
            old = h.dump(base + idx, 1)[0]
            new = old | bits
            print(f'  旗 {idx * 8:03X}〜{idx * 8 + 7:03X}: {old:02X} → {new:02X}', flush=True)
            if new != old:
                h.write(base + idx, bytes([new]), old=bytes([old]))
            if h.dump(base + idx, 1)[0] != new:
                raise SystemExit('読み直したものが違う')
        print('そらをとぶ の行き先をカントー全部にした', flush=True)
        h.exit()
    finally:
        io.close()
    return 0


if __name__ == '__main__':
    sys.exit(main())
