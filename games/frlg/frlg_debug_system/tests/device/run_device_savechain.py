"""新方式の通し（実機）: ボックス名 ACE → launcher2 → 常駐コード（SB2 版）→ stage1（セーブの中）
→ fastboot → module。v2 も RamScript も使わない経路。

  python frlg_debug_system/tests/device/run_device_savechain.py

前もって migrate_save.py --stage1 --resident でセーブ（RAM 側）に入れておくこと。
"""
import struct
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
GAME = ROOT.parent
sys.path[:0] = [str(ROOT / 'tools' / 'installer'), str(GAME / 'scripts'), str(GAME / 'src'),
                str(ROOT / 'tests' / 'harness')]
import box_ace  # noqa: E402
import fastio  # noqa: E402
import install_fastboot as FB  # noqa: E402
import install_resident as IR  # noqa: E402
import install_stage1 as S1  # noqa: E402
import open_v2  # noqa: E402
import run_harness as rh  # noqa: E402
from dump_rom import fnv  # noqa: E402
from hexpad2_io import Hexpad2, Hexpad2Error  # noqa: E402

AREA_A, AREA_B, AREA_D, MARK = 0x0203A180, 0x0203A380, 0x0203A700, 0x0203A900
SB2PTR, OFF_STAGE1, OFF_RES = 0x0300423C, 0xB20, 0xE74
ORIG_VBLANK = 0x0800071D


def build_module(base):
    src = rh.B / 'savechain_mod.s'
    src.write_text('.syntax unified\n.thumb\n.align 2\n.global m\nm:\n'
                   f'    ldr r0, =0x{MARK:08X}\n    movs r1, #0x5A\n    strb r1, [r0]\n'
                   '    movs r0, #0\n    bx lr\n    .pool\n', encoding='utf-8')
    rh.tool('as', '-mcpu=arm7tdmi', '-mthumb', '-o', rh.B / 'savechain_mod.o', src)
    rh.tool('ld', '-Ttext', hex(base), '-e', hex(base), '-o', rh.B / 'savechain_mod.elf',
            rh.B / 'savechain_mod.o')
    rh.tool('objcopy', '-O', 'binary', rh.B / 'savechain_mod.elf', rh.B / 'savechain_mod.bin')
    return (rh.B / 'savechain_mod.bin').read_bytes()


def to_field(io):
    """どの画面からでもフィールドに戻す（メッセージやメニューを閉じる）"""
    for _ in range(4):
        io.pad.d.press('B', ms=80, wait=True); time.sleep(1.2)
    time.sleep(0.8)


def quick(io):
    to_field(io)
    return open_v2.quick(io, at=1)


def open_hexpad(io):
    io.pad.d.press('B', 'MINUS', ms=1700, release_ms=200, wait=True); time.sleep(2.0)
    h = Hexpad2(io)
    try:
        h.read(); return h
    except Hexpad2Error:
        return quick(io)


def stream(io, msg):
    d = io.pad.d
    t0 = time.time(); phase = 0
    for v in msg:
        phase ^= 1
        d.send_state(fastio.SLOT_MS, fastio.mask_for(v, phase))
    d.send_state(60, 0)
    d.wait_all(timeout=60 + len(msg) * fastio.SLOT_MS / 1000)
    dt = time.time() - t0
    print(f'  {len(msg)} バイトを {dt:.1f} 秒で送った（{len(msg) / dt:.1f} B/s）', flush=True)


def main():
    st1 = S1.build(tag='save')
    res2 = IR.build(sb2=True)
    nres = IR.sym('saved', sb2=True) - IR.BASE
    fb = FB.build(base=AREA_A, auto_stage=AREA_B, auto_size=512, auto_budget=1800, tag='savechain')
    mod = build_module(AREA_D)
    print(f'stage1 {len(st1)}／常駐コード {len(res2)}／fastboot {len(fb)}／module {len(mod)} バイト', flush=True)
    io = box_ace.Io(note='新方式の通し（セーブの中の stage1 から）')
    errs = []
    try:
        h = open_hexpad(io)
        sb2 = int.from_bytes(h.dump(SB2PTR, 4), 'little')
        print(f'SB2 = {sb2:08X}', flush=True)
        if h.hash(sb2 + OFF_STAGE1, len(st1)) != fnv(st1):
            raise SystemExit('セーブの中に stage1 が無い（migrate_save.py --stage1 を先に）')
        if h.hash(sb2 + OFF_RES, len(res2)) != fnv(res2):
            raise SystemExit('セーブの中の常駐コードが SB2 版でない（--resident を先に）')
        print('セーブの中の stage1 と常駐コードを確かめた', flush=True)
        for a in (AREA_A, AREA_B, AREA_D, MARK):
            h.write(a, bytes(8), h.dump(a, 8))
        h.write(IR.VBLANK_SLOT, ORIG_VBLANK.to_bytes(4, 'little'), old=h.dump(IR.VBLANK_SLOT, 4))
        print('割り込みを元の値に戻した（常駐コードを外した）', flush=True)
        h.exit(); time.sleep(1.5)

        print('ボックス名 ACE から入れ直す…', flush=True)
        h = quick(io)
        slot = int.from_bytes(h.dump(IR.VBLANK_SLOT, 4), 'little')
        same = bytes(h.dump(IR.BASE, nres)) == res2[:nres]
        print(f'割り込みの枠 {slot:08X}（{IR.BASE | 1:08X} が正しい）／IWRAM の常駐コード '
              f'{"SB2 版" if same else "違う"}', flush=True)
        if slot != (IR.BASE | 1) or not same:
            errs.append('launcher2 が SB2 版の常駐コードを入れていない')
            raise SystemExit('ここで止める')
        h.exit(); time.sleep(1.5)

        print('B+SELECT → セーブの中の stage1', flush=True)
        io.pad.d.press('B', 'MINUS', ms=1700, release_ms=200, wait=True); time.sleep(0.6)
        stream(io, struct.pack('<HHI', len(fb), 0, fnv(fb)) + fb)
        time.sleep(1.0)
        stream(io, struct.pack('<HHII', len(mod), 3, AREA_D, fnv(mod)) + mod)
        time.sleep(2.0)

        h2 = quick(io)
        mk = h2.dump(MARK, 1)[0]
        print(f'印 {mk:02X}（5A が正しい）', flush=True)
        if mk != 0x5A:
            errs.append(f'module が動いていない（印 {mk:02X}）')
        if h2.hash(AREA_A, len(fb)) != fnv(fb):
            errs.append('Stage 2（fastboot）の中身が違う')
        if bytes(h2.dump(AREA_D, len(mod))) != mod:
            errs.append('module の中身が違う')
        if bytes(h2.dump(IR.BASE, nres)) != res2[:nres]:
            errs.append('常駐コードが壊れた')
        h2.exit()
    finally:
        io.close()
    print('\n合格' if not errs else '\n不合格:\n  ' + '\n  '.join(errs))
    return 1 if errs else 0


if __name__ == '__main__':
    sys.exit(main())
