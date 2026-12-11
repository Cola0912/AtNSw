"""RamScript の検査値と見出しの作り方をエミュレーターで確かめる（優先順位 7 の下ごしらえ）。

  python frlg_debug_system/tests/emu/run_emu_ramscript.py

ゲームの GetRamScript（0x0806CE34）を直接呼び、PC 側で組み立てた RamScript が
「受け入れられる」ことを確かめる。NPC に話しかける代わりの試験。
  1. 正しい検査値 → SB1+0x3624 が返る
  2. 検査値を 1 ビット変える → 0 が返る（拒否）
  3. NPC 番号が違う → 0 が返る
"""
import struct
import sys
from pathlib import Path

SYS = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(SYS / 'tools' / 'emu'), str(SYS / 'tools' / 'installer'), str(SYS / 'tests' / 'harness'),
                str(SYS / 'tests' / 'emu')]
import install_resident as IR  # noqa: E402
import install_stage1 as S1  # noqa: E402
import ramscript as RS  # noqa: E402
import run_harness as rh  # noqa: E402
from bench import A, B_, L, R, SELECT, START, Bench, V2_DIRS, patch_keyinput  # noqa: E402
from bench_v2_write import FPS  # noqa: E402
from dump_rom import fnv  # noqa: E402

AREA_AB, AREA_C, MARK = 0x0203A180, 0x0203A580, 0x0203A900
GET_RAM_SCRIPT = 0x0806CE35
HOLD = 95


def slot_keys(v, phase):
    k = V2_DIRS[v >> 5]
    for bit, m in ((0, A), (1, B_), (2, R), (3, L), (4, SELECT)):
        if v >> bit & 1:
            k |= m
    return k | (START if phase else 0)


def seq_of(msg, slot=2):
    out, ph = [], 0
    for v in msg:
        ph ^= 1
        out += [slot_keys(v, ph)] * slot
    return out


def build_probe(base, obj):
    src = rh.B / 'rsprobe.s'
    src.write_text('.syntax unified\n.thumb\n.align 2\n.global m\nm:\n'
                   '    push {r4, lr}\n'
                   f'    ldr r4, =0x{MARK:08X}\n'
                   f'    movs r0, #{obj}\n'
                   '    movs r1, #0\n'
                   f'    ldr r3, =0x{GET_RAM_SCRIPT:08X}\n'
                   '    bl 1f\n'
                   '    str r0, [r4]\n'
                   '    movs r0, #0\n'
                   '    pop {r4, pc}\n'
                   '1:  bx r3\n'
                   '    .align 2\n    .pool\n', encoding='utf-8')
    rh.tool('as', '-mcpu=arm7tdmi', '-mthumb', '-o', rh.B / 'rsprobe.o', src)
    rh.tool('ld', '-Ttext', hex(base), '-e', hex(base), '-o', rh.B / 'rsprobe.elf', rh.B / 'rsprobe.o')
    rh.tool('objcopy', '-O', 'binary', rh.B / 'rsprobe.elf', rh.B / 'rsprobe.bin')
    return (rh.B / 'rsprobe.bin').read_bytes()


def main():
    st1 = S1.build(base=AREA_C, stage=AREA_AB, maxlen=512, budget=900, tag='emu_rs')
    res, _ = patch_keyinput(IR.build(targetw=True))
    tw = IR.sym('target', targetw=True)
    errs = []
    with Bench() as b:
        b.to_field(); b.hold_hw(0)
        b.write(IR.BASE, res); b.u32w(IR.VBLANK_SLOT, IR.BASE | 1)
        b.write(AREA_C, st1); b.u32w(tw, AREA_C | 1)
        sb1 = int.from_bytes(bytes(b.read(RS.SB1PTR, 4)), 'little')
        mg, mn = bytes(b.read(sb1 + 4, 2))
        print(f'SB1 {sb1:08X}／マップ {mg}-{mn}', flush=True)
        script = RS.callasm(0x0203A701) + RS.END

        def run(obj_probe, note, want):
            probe = build_probe(AREA_AB, obj_probe)
            b.write(MARK, bytes(4))
            b.write(AREA_AB, bytes(256))
            b.hold_hw(B_ | SELECT); b.run(HOLD / FPS); b.hold_hw(0)
            msg = struct.pack('<HHI', len(probe), 0, fnv(probe)) + probe
            b.stream([0] * 6 + seq_of(msg) + [0] * 8)
            b.run(0.5)
            got = int.from_bytes(bytes(b.read(MARK, 4)), 'little')
            ok = (got == want)
            print(f'{note}: 返り値 {got:08X}（予定 {want:08X}）{"" if ok else " ← 違う"}', flush=True)
            return ok

        blk = RS.build(script, mg, mn, 1)
        b.write(sb1 + RS.OFF_SUM, blk)
        if not run(1, '1. 正しい検査値・NPC 1', sb1 + RS.OFF_SCRIPT):
            errs.append('正しい RamScript が受け入れられない')
        b.write(sb1 + RS.OFF_SUM, blk)
        if not run(2, '2. NPC 番号が違う', 0):
            errs.append('NPC 番号が違うのに受け入れられた')
        bad = bytearray(blk); bad[0] ^= 1
        b.write(sb1 + RS.OFF_SUM, bytes(bad))
        if not run(1, '3. 検査値を 1 ビット変えた', 0):
            errs.append('検査値が違うのに受け入れられた')
    print('合格' if not errs else '不合格:\n  ' + '\n  '.join(errs))
    return 1 if errs else 0


if __name__ == '__main__':
    sys.exit(main())
