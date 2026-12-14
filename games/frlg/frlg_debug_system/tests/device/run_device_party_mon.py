"""実機: 主人公を親にした 1 匹を手持ちに入れる（セーブには書かない。RAM だけ）。

  python frlg_debug_system/tests/device/run_device_party_mon.py --preset mew --dry
  python frlg_debug_system/tests/device/run_device_party_mon.py --preset mew

- 親の名前と ID はセーブ（SaveBlock2 の +0x00 名前・+0x0A ID）から写す。どちらかが違うと
  バッジが足りないとき言うことを聞かない（pokefirered の IsOtherTrainer）。
- ミュウ・デオキシスは modernFatefulEncounter も要る（IsBattlerModernFatefulEncounter）。
- --stats は実数値を直接書く。パソコンに預けると計算し直されて元に戻る（BoxMonToMon）。
- 最初に env_check で ACE の環境を読むだけで確かめ、気になる所があれば何も書かない。
- 実行するコードは足さない（2026-12-12、IWRAM に置いた仕掛けで 2 回落ちたため。docs/ability.md）。
- 必ずフィールドで、ポケモンセンターのパソコンの真下・上向きから始める。
"""
import argparse
import struct
import sys
from pathlib import Path

SYS = Path(__file__).resolve().parents[2]
GAME = SYS.parent
sys.path[:0] = [str(SYS / 'tools' / 'installer'), str(GAME / 'scripts'), str(GAME / 'src')]
import me  # noqa: E402  主人公の名前（手元の data/me.json）
import gametext as T  # noqa: E402
import pokemon as P  # noqa: E402
import species as SP  # noqa: E402

SB2PTR = 0x0300423C
PARTY, PARTY_COUNT = 0x020241E0, 0x02023F85
PRESETS = {
    # サイコキネシス・じしん・れいとうビーム・そらをとぶ。ひかえめ
    'mew': dict(species=151, name='ミュウ', moves=[94, 89, 58, 19], pp=[10, 10, 10, 15],
                nature=15, shiny=True, fateful=True),
}


def build(ot_name, otid, species, name, moves, pp, nature, shiny, fateful, stats, level=100):
    base = SP.base(species)
    tid, sid = otid & 0xFFFF, otid >> 16
    mon = P.make(species, level, tid, sid, nature=nature, shiny=shiny, ivs=[31] * 6,
                 moves=moves, pp=pp, curve=base['curve'], friendship=base['friendship'],
                 ot_name=ot_name, nickname=T.encode(name, end=False), fateful=fateful)
    ent = bytearray(P.party(mon, base['stats'], level))
    ent[0x55] = 0xFF                                        # メール無し
    if stats is not None:
        struct.pack_into('<7H', ent, 0x56, *([stats] * 7))  # いまの HP・最大 HP・攻撃・防御・素早さ・特攻・特防
    d = P.decode(bytes(ent))
    assert d['ok'] and d['species'] == species and d['otid'] == otid
    assert (d['ribbons'] >> 31) == int(fateful)
    assert not shiny or P.is_shiny(d['pid'], tid, sid)
    return bytes(ent)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--preset', choices=sorted(PRESETS), required=True)
    ap.add_argument('--stats', type=int, default=999)
    ap.add_argument('--dry', action='store_true', help='実機に触らず、TID 36768/SID 59891・主人公の名前で組み立てるだけ')
    a = ap.parse_args()
    pr = PRESETS[a.preset]

    if a.dry:
        ent = build(T.encode(me.NAME, end=False), (59891 << 16) | 36768, stats=a.stats, **pr)
        d = P.decode(ent)
        print(f"組み立てOK: 種族 {d['species']} PID {d['pid']:08X} 性格 {P.NATURES[d['pid'] % 25]}"
              f" 色違い {P.is_shiny(d['pid'], 36768, 59891)} 印 {d['ribbons'] >> 31}")
        print('実数値', struct.unpack_from('<7H', ent, 0x56))
        return 0

    import boot  # noqa: E402
    import box_ace  # noqa: E402
    import env_check  # noqa: E402
    io = box_ace.Io(note=f'手持ちに {pr["name"]}')
    try:
        h = boot.open_v2_module(io)
        print('ACE の環境を確かめる（読むだけ）…', flush=True)
        if not env_check.check(h):
            print('環境に気になる所があるので、書き込まずに止める', flush=True)
            h.exit(); return 1
        sb2 = int.from_bytes(h.dump(SB2PTR, 4), 'little')
        head = bytes(h.dump(sb2, 0x10))
        ot_name, otid = head[0:7], int.from_bytes(head[0x0A:0x0E], 'little')
        print(f'主人公: 名前 {ot_name.hex()} ID {otid & 0xFFFF:05d}（裏 {otid >> 16:05d}）', flush=True)
        ent = build(ot_name, otid, stats=a.stats, **pr)

        n = h.dump(PARTY_COUNT, 1)[0]
        if not 1 <= n <= 5:
            raise SystemExit(f'手持ちの数が {n}。空きが無いか、おかしいのでやめる')
        addr = PARTY + n * 100
        old = bytes(h.dump(addr, 100))
        h.write(addr, ent, old=old)
        if bytes(h.dump(addr, 100)) != ent:
            raise SystemExit('読み直したものが違う。数は増やさない')
        h.write(PARTY_COUNT, bytes([n + 1]), old=bytes([n]))
        print(f'{n + 1} 番目に {pr["name"]} を入れた（手持ち {n + 1} 匹）', flush=True)
        h.exit()
    finally:
        io.close()
    return 0


if __name__ == '__main__':
    sys.exit(main())
