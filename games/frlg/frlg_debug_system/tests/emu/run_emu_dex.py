"""エミュレーター: 図鑑の旗を立てる飛び台を試す。

  python frlg_debug_system/tests/emu/run_emu_dex.py --species 151
"""
import argparse
import struct
import sys
from pathlib import Path

SYS = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(SYS / 'tools' / 'emu'), str(SYS / 'tools' / 'installer'), str(SYS / 'tests' / 'harness')]
import dex as D  # noqa: E402
import install_dex as ID  # noqa: E402
import install_resident as IR  # noqa: E402
import install_stage1 as S1  # noqa: E402
from bench import A, B_, L, R, SELECT, START, Bench, V2_DIRS, patch_keyinput  # noqa: E402
from bench_v2_write import FPS  # noqa: E402
from dump_rom import fnv  # noqa: E402

AREA_AB, AREA_C = 0x0203A180, 0x0203A580
MARK = 0x0203A900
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


def read_flags(b, sb1, sb2, species):
    off, bit = D.bit_of(species)
    return {
        'owned': bool(b.read(sb2 + D.OWNED + off, 1)[0] & bit),
        'seen': bool(b.read(sb2 + D.SEEN + off, 1)[0] & bit),
        'seen1': bool(b.read(sb1 + D.SEEN1 + off, 1)[0] & bit),
        'seen2': bool(b.read(sb1 + D.SEEN2 + off, 1)[0] & bit),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--species', type=int, default=151)
    a = ap.parse_args()
    mod = ID.build(a.species, base=AREA_AB, mark=MARK)
    st1 = S1.build(base=AREA_C, stage=AREA_AB, maxlen=512, budget=900, tag='emu_dex')
    res, _ = patch_keyinput(IR.build(targetw=True))
    errs = []
    with Bench() as b:
        b.to_field(); b.hold_hw(0)
        b.write(IR.BASE, res); b.u32w(IR.VBLANK_SLOT, IR.BASE | 1)
        b.write(AREA_C, st1); b.u32w(IR.sym('target', targetw=True), AREA_C | 1)
        b.write(MARK, bytes(4))
        sb1, sb2 = b.u32(D.SB1PTR), b.u32(D.SB2PTR)
        print(f'SB1 {sb1:08X}／SB2 {sb2:08X}', flush=True)
        before = read_flags(b, sb1, sb2, a.species)
        print(f'  前: {before}', flush=True)
        b.hold_hw(B_ | SELECT); b.run(HOLD / FPS); b.hold_hw(0)
        msg = struct.pack('<HHI', len(mod), 0, fnv(mod)) + mod
        b.stream([0] * 6 + seq_of(msg) + [0] * 8)
        b.run(0.5)
        n = b.u32(MARK)
        after = read_flags(b, sb1, sb2, a.species)
        print(f'立てた数 {n}', flush=True)
        print(f'  後: {after}', flush=True)
        if not all(after.values()):
            errs.append('4 か所すべては立っていない')
        if n != sum(1 for k in after if not before[k]):
            errs.append(f'立てた数が合わない（印 {n}）')
    print('合格' if not errs else '不合格:\n  ' + '\n  '.join(errs))
    return 1 if errs else 0


if __name__ == '__main__':
    sys.exit(main())
