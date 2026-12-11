"""fastboot（検証つきの受信 → 写す → 呼ぶ）をエミュレーターで試す（Phase 8-2）。

  python frlg_debug_system/tests/emu/run_emu_fastboot.py
"""
import struct
import sys
from pathlib import Path

SYS = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(SYS / 'tools' / 'emu'), str(SYS / 'tools' / 'installer'), str(SYS / 'tests' / 'harness'),
                str(SYS / 'tests' / 'emu')]
import install_fastboot as FB  # noqa: E402
import install_resident as IR  # noqa: E402
from bench import A, B_, L, R, SELECT, START, Bench, V2_DIRS, patch_keyinput, v2_keys  # noqa: E402
from bench_v2_write import FPS, read_fields, send  # noqa: E402
from dump_rom import fnv  # noqa: E402

STAGE = 0x0203A200          # 仮置き場
DEST = 0x0203A800           # 写す先
# r0 = 0x1234 を返すだけの Thumb の小さな関数
PAYLOAD = bytes.fromhex('1220000234307047')


def slot_keys(v, phase):
    k = V2_DIRS[v >> 5]
    for bit, m in ((0, A), (1, B_), (2, R), (3, L), (4, SELECT)):
        if v >> bit & 1:
            k |= m
    return k | (START if phase else 0)


def stream(b, data, slot=2):
    seq = [v2_keys(0x08, True)] * 6 + [0] * 4
    phase = 0
    for v in data:
        phase ^= 1
        seq += [slot_keys(v, phase)] * slot
    seq += [0] * 10
    b.stream(seq)


def msg(n_payload, flags, dest, h):
    return struct.pack('<HHII', len(n_payload), flags, dest, h) + n_payload


def main():
    code, _ = patch_keyinput(IR.build(trace=False))
    fb = FB.build()
    errs = []
    with Bench() as b:
        b.to_field(); b.hold_hw(0)
        b.write(IR.BASE, code); b.u32w(IR.VBLANK_SLOT, IR.BASE | 1)
        b.write(FB.BASE, fb)
        b.write(STAGE, b'\x00' * 256); b.write(DEST, b'\x00' * 64)
        b.hold_hw(B_ | SELECT); b.run(95 / FPS); b.hold_hw(0); b.run(0.3)
        if read_fields(b)['addr'] is None:
            raise SystemExit('v2 が開かない')
        sy = FB.symbols()

        def call(args, data):
            for v in sy['fastboot'].to_bytes(4, 'little'):
                send(b, v, False, 6, 6)
            send(b, 0x02, True, 6, 6)
            for v in args:
                send(b, v, False, 6, 6)
            stream(b, data)
            return read_fields(b)

        args = (STAGE.to_bytes(4, 'little') + (256).to_bytes(4, 'little')
                + (1200).to_bytes(4, 'little') + b'\0\0\0\0')

        # 1) ハッシュが合わないとき: 写さない・呼ばない
        f = call(args, msg(PAYLOAD, 3, DEST, 0xDEADBEEF))
        print(f'ハッシュ違い → 結果 {f["result"]:02X} 値 {f["value"]:08X}', flush=True)
        if f['value'] != 0xE0000005:
            errs.append(f'ハッシュ違いの戻り値が {f["value"]:08X}')
        if any(b.read(DEST, 8)):
            errs.append('ハッシュが合わないのに写してしまった')

        # 2) 正しいとき: 写して呼ぶ（戻り値 0x1234）
        f = call(args, msg(PAYLOAD, 3, DEST, fnv(PAYLOAD)))
        print(f'正しいとき → 結果 {f["result"]:02X} 値 {f["value"]:08X}', flush=True)
        if f['value'] != 0x1234:
            errs.append(f'呼んだ戻り値が {f["value"]:08X}（1234 のはず）')
        if bytes(b.read(DEST, len(PAYLOAD))) != PAYLOAD:
            errs.append('写した中身が違う')

        # 3) 写すだけ（呼ばない）
        b.write(DEST, b'\x00' * 16)
        f = call(args, msg(PAYLOAD, 1, DEST, fnv(PAYLOAD)))
        print(f'写すだけ → 値 {f["value"]:08X}', flush=True)
        if f['value'] != len(PAYLOAD):
            errs.append(f'写すだけの戻り値が {f["value"]:08X}')
        if bytes(b.read(DEST, len(PAYLOAD))) != PAYLOAD:
            errs.append('写すだけで中身が違う')

        send(b, 0x00, True, 6, 10)
    print('合格' if not errs else '不合格:\n  ' + '\n  '.join(errs))
    return 1 if errs else 0


if __name__ == '__main__':
    sys.exit(main())
