"""hexpad v2 を使わずに、常駐コードから fastboot を起動して module を受け取る（Phase 8-6）。

  python frlg_debug_system/tests/emu/run_emu_novtwo.py

常駐コードを CALL_ADDR つきで組み立て、B+SELECT 長押しで fastboot_auto を呼ぶ。
v2 は一切使わない（画面も出ない）。受け取った module を検証して実行し、印が付くかを見る。
"""
import struct
import sys
from pathlib import Path

SYS = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(SYS / 'tools' / 'emu'), str(SYS / 'tools' / 'installer'), str(SYS / 'tests' / 'harness'),
                str(SYS / 'tests' / 'emu')]
import install_fastboot as FB  # noqa: E402
import install_resident as IR  # noqa: E402
import run_harness as rh  # noqa: E402
import run_harness5  # noqa: E402
from bench import A, B_, L, R, SELECT, START, Bench, V2_DIRS, patch_keyinput  # noqa: E402
from bench_v2_write import FPS  # noqa: E402
from dump_rom import fnv  # noqa: E402

MARK = 0x0203A900          # module が印を書く場所
DEST = 0x0203A880          # module を置く場所
HOLD = 95


def build_module():
    """MARK に 0x5A を書くだけの小さな Thumb モジュール"""
    src = rh.B / 'markmod.s'
    src.write_text('.syntax unified\n.thumb\n.align 2\n.global mark\nmark:\n'
                   f'    movs r0, #0x5A\n    ldr r1, =0x{MARK:08X}\n    strb r0, [r1]\n'
                   '    movs r0, #0\n    bx lr\n    .pool\n', encoding='utf-8')
    rh.tool('as', '-mcpu=arm7tdmi', '-mthumb', '-o', rh.B / 'markmod.o', src)
    rh.tool('ld', '-Ttext', f'{DEST:#x}', '-e', f'{DEST:#x}', '-o', rh.B / 'markmod.elf', rh.B / 'markmod.o')
    rh.tool('objcopy', '-O', 'binary', rh.B / 'markmod.elf', rh.B / 'markmod.bin')
    return (rh.B / 'markmod.bin').read_bytes()


def build_resident(call_addr):
    import json
    p = json.load(open(SYS / 'profiles/switch_jp_fr/profile.json', encoding='utf-8'))
    syms = {'KEYINPUT': 0x04000130, 'GMAIN': int(p['gMain']['addr'], 16),
            'SB1PTR': int(p['pointers']['gSaveBlock1Ptr']['addr'], 16),
            'ORIG_VBLANK': IR.ORIG_VBLANK, 'FIELD_CB1': IR.FIELD_CB1, 'CALL_ADDR': call_addr}
    return run_harness5.build_resident(syms, IR.BASE, 'device_call').read_bytes()


def slot_keys(v, phase):
    k = V2_DIRS[v >> 5]
    for bit, m in ((0, A), (1, B_), (2, R), (3, L), (4, SELECT)):
        if v >> bit & 1:
            k |= m
    return k | (START if phase else 0)


def main():
    fb = FB.build()
    sy = FB.symbols()
    mod = build_module()
    res, n = patch_keyinput(build_resident(sy['fastboot_auto'] | 1))
    msg = struct.pack('<HHII', len(mod), 3, DEST, fnv(mod)) + mod
    errs = []
    with Bench() as b:
        b.to_field(); b.hold_hw(0)
        b.write(IR.BASE, res); b.u32w(IR.VBLANK_SLOT, IR.BASE | 1)
        b.write(FB.BASE, fb)
        b.write(MARK, b'\x00' * 4); b.write(DEST, b'\x00' * 64)
        b.write(0x0203A200, b'\x00' * 256)
        b.hold_hw(B_ | SELECT); b.run(HOLD / FPS); b.hold_hw(0)      # B+SELECT 長押しで起動
        b.run(0.4)
        seq = [0] * 6
        phase = 0
        for v in msg:
            phase ^= 1
            seq += [slot_keys(v, phase)] * 2
        seq += [0] * 12
        b.stream(seq)
        b.run(0.3)
        got = b.read(MARK, 1)[0]
        print(f'印 {got:02X}（5A が正しい）  module {len(mod)} バイト', flush=True)
        if got != 0x5A:
            errs.append(f'module が動いていない（印 {got:02X}）')
        if bytes(b.read(DEST, len(mod))) != mod:
            errs.append('写した中身が違う')
        if b.u32(CB1 := 0x030022E0) == 0:
            pass
    print('合格' if not errs else '不合格:\n  ' + '\n  '.join(errs))
    return 1 if errs else 0


if __name__ == '__main__':
    sys.exit(main())
