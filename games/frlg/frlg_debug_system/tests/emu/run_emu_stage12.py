"""2 段ブート（resident → stage1 → fastboot → module）をエミュレーターで通す（優先順位 2）。

  python frlg_debug_system/tests/emu/run_emu_stage12.py

区画の割り当て（docs/bootloader.md）
  A 0x0203A180 512  stage1 の受信バッファ ＝ Stage 2（fastboot 504）の実行領域
  B 0x0203A380 512  fastboot の受信バッファ
  C 0x0203A580 336  この試験では stage1 を置く（本番はセーブの中）
  D 0x0203A700 688  module の実行領域
"""
import struct
import sys
from pathlib import Path

SYS = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(SYS / 'tools' / 'emu'), str(SYS / 'tools' / 'installer'), str(SYS / 'tests' / 'harness'),
                str(SYS / 'tests' / 'emu')]
import install_fastboot as FB  # noqa: E402
import install_resident as IR  # noqa: E402
import install_stage1 as S1  # noqa: E402
import run_harness as rh  # noqa: E402
from bench import A, B_, L, R, SELECT, START, Bench, V2_DIRS, patch_keyinput  # noqa: E402
from bench_v2_write import FPS  # noqa: E402
from dump_rom import fnv  # noqa: E402

AREA_A = 0x0203A180      # Stage 2
AREA_B = 0x0203A380      # fastboot の受信バッファ
AREA_C = 0x0203A580      # stage1（試験用の置き場）
AREA_D = 0x0203A700      # module
MARK = 0x0203A900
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


def build_module(base):
    src = rh.B / 'st12mod.s'
    src.write_text('.syntax unified\n.thumb\n.align 2\n.global m\nm:\n'
                   f'    ldr r0, =0x{MARK:08X}\n    movs r1, #0xA5\n    strb r1, [r0]\n'
                   '    movs r0, #0\n    bx lr\n    .pool\n', encoding='utf-8')
    rh.tool('as', '-mcpu=arm7tdmi', '-mthumb', '-o', rh.B / 'st12mod.o', src)
    rh.tool('ld', '-Ttext', hex(base), '-e', hex(base), '-o', rh.B / 'st12mod.elf', rh.B / 'st12mod.o')
    rh.tool('objcopy', '-O', 'binary', rh.B / 'st12mod.elf', rh.B / 'st12mod.bin')
    return (rh.B / 'st12mod.bin').read_bytes()


def main():
    st1 = S1.build(base=AREA_C, stage=AREA_A, maxlen=512, tag='emu')
    fb = FB.build(base=AREA_A, auto_stage=AREA_B, auto_size=512, auto_budget=1800, tag='emu_chain')
    mod = build_module(AREA_D)
    res, _ = patch_keyinput(IR.build(targetw=True))
    tw = IR.sym('target', targetw=True)
    print(f'stage1 {len(st1)}／fastboot {len(fb)}／module {len(mod)} バイト', flush=True)
    errs = []
    with Bench() as b:
        b.to_field(); b.hold_hw(0)
        b.write(IR.BASE, res); b.u32w(IR.VBLANK_SLOT, IR.BASE | 1)
        b.write(AREA_C, st1)
        b.u32w(tw, AREA_C | 1)                      # 呼び先 = stage1
        for a, n in ((AREA_A, 512), (AREA_B, 512), (AREA_D, 608)):
            b.write(a, b'\x00' * n)
        b.hold_hw(B_ | SELECT); b.run(HOLD / FPS); b.hold_hw(0)
        # 一段目: ヘッダー 8 バイト＋fastboot
        msg1 = struct.pack('<HHI', len(fb), 0, fnv(fb)) + fb
        print(f'一段目に {len(msg1)} バイト送る…', flush=True)
        b.stream([0] * 6 + seq_of(msg1) + [0] * 8)
        b.run(0.3)                      # 最後のバイトを処理して先頭に詰めるまで待つ
        got = bytes(b.read(AREA_A, len(fb)))
        print('Stage 2 が置かれた:', '一致' if got == fb else '違う', flush=True)
        if got != fb:
            print('  いま :', got[:24].hex(), flush=True)
            print('  予定 :', fb[:24].hex(), flush=True)
            d = [i for i in range(len(fb)) if got[i] != fb[i]]
            print(f'  違う位置 {len(d)} 個、最初 {d[:6]}', flush=True)
        if got != fb:
            errs.append('Stage 2 の中身が違う')
        # 二段目（fastboot）が受信待ちに入っているはず: module を送る
        msg2 = struct.pack('<HHII', len(mod), 3, AREA_D, fnv(mod)) + mod
        print(f'二段目に {len(msg2)} バイト送る…', flush=True)
        b.stream(seq_of(msg2) + [0] * 10)
        b.run(0.3)
        mk = b.read(MARK, 1)[0]
        print(f'印 {mk:02X}（A5 が正しい）', flush=True)
        if mk != 0xA5:
            errs.append(f'module が動いていない（印 {mk:02X}）')
        if bytes(b.read(AREA_D, len(mod))) != mod:
            errs.append('module の中身が違う')
    print('合格' if not errs else '不合格:\n  ' + '\n  '.join(errs))
    return 1 if errs else 0


if __name__ == '__main__':
    sys.exit(main())
