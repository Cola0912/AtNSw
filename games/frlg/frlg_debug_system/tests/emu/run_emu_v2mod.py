"""hexpad v2 を「セーブに置かないモジュール」として stage1 から読み込む（RamScript 解放の下ごしらえ）。

  python frlg_debug_system/tests/emu/run_emu_v2mod.py

resident → stage1 → v2（992 バイト、区画 A+B に展開して実行）。v2 の画面が読めれば成功。
"""
import struct
import sys
from pathlib import Path

SYS = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(SYS / 'tools' / 'emu'), str(SYS / 'tools' / 'installer'), str(SYS / 'tests' / 'harness'),
                str(SYS / 'tests' / 'emu')]
import install_resident as IR  # noqa: E402
import install_stage1 as S1  # noqa: E402
from bench import A, B_, L, R, SELECT, START, Bench, V2_DIRS, patch_keyinput  # noqa: E402
from bench_v2_write import FPS, read_fields  # noqa: E402
from dump_rom import fnv  # noqa: E402

AREA_AB = 0x0203A180     # 1024（A+B）
AREA_C = 0x0203A580      # stage1 の置き場（試験用）
HOLD = 95


def slot_keys(v, phase):
    k = V2_DIRS[v >> 5]
    for bit, m in ((0, A), (1, B_), (2, R), (3, L), (4, SELECT)):
        if v >> bit & 1:
            k |= m
    return k | (START if phase else 0)


def seq_of(msg, slot=2):
    out, phase = [], 0
    for v in msg:
        phase ^= 1
        out += [slot_keys(v, phase)] * slot
    return out


def main():
    v2 = (SYS / 'build' / 'hexpad2_switch_jp_fr.bin').read_bytes()
    st1 = S1.build(base=AREA_C, stage=AREA_AB, maxlen=1024, tag='emu_v2')
    res, _ = patch_keyinput(IR.build(targetw=True))
    tw = IR.sym('target', targetw=True)
    print(f'v2 {len(v2)} バイトを区画 A+B（{AREA_AB:08X}）へ／stage1 {len(st1)} バイト', flush=True)
    errs = []
    with Bench() as b:
        b.to_field(); b.hold_hw(0)
        b.write(IR.BASE, res); b.u32w(IR.VBLANK_SLOT, IR.BASE | 1)
        b.write(AREA_C, st1); b.u32w(tw, AREA_C | 1)
        b.write(AREA_AB, b'\x00' * 1024)
        b.hold_hw(B_ | SELECT); b.run(HOLD / FPS); b.hold_hw(0)
        msg = struct.pack('<HHI', len(v2), 0, fnv(v2)) + v2
        print(f'{len(msg)} バイト送る…', flush=True)
        b.stream([0] * 6 + seq_of(msg) + [0] * 10)
        b.run(0.5)
        got = bytes(b.read(AREA_AB, len(v2)))
        print('置かれた中身:', '一致' if got == v2 else '違う', flush=True)
        if got != v2:
            errs.append('v2 の中身が違う')
        f = read_fields(b)
        print('v2 の画面:', f'アドレス {f["addr"]:08X} 結果 {f["result"]:02X}' if f['addr'] is not None
              else '読めない', flush=True)
        if f['addr'] is None:
            errs.append('v2 の画面が出ていない')
    print('合格' if not errs else '不合格:\n  ' + '\n  '.join(errs))
    return 1 if errs else 0


if __name__ == '__main__':
    sys.exit(main())
