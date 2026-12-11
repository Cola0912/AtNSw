"""エミュレーター: 用意したポケモンを箱の空き枠に入れる飛び台を試す。

  python frlg_debug_system/tests/emu/run_emu_gift.py
"""
import struct
import sys
from pathlib import Path

SYS = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(SYS / 'tools' / 'emu'), str(SYS / 'tools' / 'installer'), str(SYS / 'tests' / 'harness')]
import install_gift as G  # noqa: E402
import install_resident as IR  # noqa: E402
import install_stage1 as S1  # noqa: E402
import pokemon as P  # noqa: E402
from bench import A, B_, L, R, SELECT, START, Bench, V2_DIRS, patch_keyinput  # noqa: E402
from bench_v2_write import FPS  # noqa: E402
from dump_rom import fnv  # noqa: E402

AREA_AB, AREA_C = 0x0203A180, 0x0203A580
TID, SID, BOX = 36768, 59891, 5
HOLD = 95


def seq_of(msg, slot=2):
    out, ph = [], 0
    for v in msg:
        ph ^= 1
        k = V2_DIRS[v >> 5]
        for bit, m in ((0, A), (1, B_), (2, R), (3, L), (4, SELECT)):
            if v >> bit & 1:
                k |= m
        out += [k | (START if ph else 0)] * slot
    return out


def main():
    mon = P.make(151, 5, TID, SID, nature=11, shiny=True, moves=[1, 0, 0, 0], pp=[35, 0, 0, 0])
    mod = G.build(base=AREA_AB, box=BOX)           # 位置に依存しないので置き場はどこでもよい
    st1 = S1.build(base=AREA_C, stage=AREA_AB, maxlen=512, budget=900, tag='emu_gift')
    res, _ = patch_keyinput(IR.build(targetw=True))
    errs = []
    with Bench() as b:
        b.to_field(); b.hold_hw(0)
        b.write(IR.BASE, res); b.u32w(IR.VBLANK_SLOT, IR.BASE | 1)
        b.write(AREA_C, st1); b.u32w(IR.sym('target', targetw=True), AREA_C | 1)
        b.write(G.MON, mon); b.write(G.MARK, bytes(4))
        storage = b.u32(G.STORAGE_PTR)
        print(f'ボックス置き場 {storage:08X}', flush=True)
        first = storage + 4 + (BOX - 1) * 30 * 80
        before = bytes(b.read(first, 80))
        print(f'  箱 {BOX} の 1 番目は' + ('空' if before == bytes(80) else '空ではない'), flush=True)
        b.hold_hw(B_ | SELECT); b.run(HOLD / FPS); b.hold_hw(0)
        msg = struct.pack('<HHI', len(mod), 0, fnv(mod)) + mod
        b.stream([0] * 6 + seq_of(msg) + [0] * 8)
        b.run(0.5)
        slot = b.u32(G.MARK)
        print(f'入れた枠 {slot}', flush=True)
        if slot == 0:
            errs.append('空き枠が見つからなかった')
        else:
            got = bytes(b.read(storage + 4 + ((BOX - 1) * 30 + slot - 1) * 80, 80))
            d = P.decode(got)
            print(f'  種族 {d["species"]}／検査値 {"合う" if d["ok"] else "合わない"}'
                  f'／色違い {P.is_shiny(d["pid"], TID, SID)}', flush=True)
            if got != mon:
                errs.append('書かれた中身が違う')
            if not d['ok'] or d['species'] != 151:
                errs.append('ポケモンとして読めない')
    print('合格' if not errs else '不合格:\n  ' + '\n  '.join(errs))
    return 1 if errs else 0


if __name__ == '__main__':
    sys.exit(main())
