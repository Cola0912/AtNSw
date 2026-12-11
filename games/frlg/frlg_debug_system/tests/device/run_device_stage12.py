"""2 段ブート（resident → stage1 → fastboot → module）を実機で通す（優先順位 2）。

  python frlg_debug_system/tests/device/run_device_stage12.py

セーブは触らない（stage1 も RAM に置いて試す）。区画は docs/bootloader.md のとおり。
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

AREA_A = 0x0203A180
AREA_B = 0x0203A380
AREA_C = 0x0203A580
AREA_D = 0x0203A6D0
MARK = 0x0203A900


def build_module(base, targetw):
    src = rh.B / 'dev12mod.s'
    src.write_text('.syntax unified\n.thumb\n.align 2\n.global m\nm:\n'
                   f'    ldr r0, =0x{MARK:08X}\n    movs r1, #0xA5\n    strb r1, [r0]\n'
                   f'    ldr r0, =0x{targetw:08X}\n    movs r1, #0\n    str r1, [r0]\n'
                   '    movs r0, #0\n    bx lr\n    .pool\n', encoding='utf-8')
    rh.tool('as', '-mcpu=arm7tdmi', '-mthumb', '-o', rh.B / 'dev12mod.o', src)
    rh.tool('ld', '-Ttext', hex(base), '-e', hex(base), '-o', rh.B / 'dev12mod.elf', rh.B / 'dev12mod.o')
    rh.tool('objcopy', '-O', 'binary', rh.B / 'dev12mod.elf', rh.B / 'dev12mod.bin')
    return (rh.B / 'dev12mod.bin').read_bytes()


def open_hexpad(io):
    io.pad.d.press('B', 'MINUS', ms=1700, release_ms=200, wait=True); time.sleep(2.0)
    h = Hexpad2(io)
    try:
        h.read(); return h
    except Hexpad2Error:
        return open_v2.quick(io, at=1)


def stream(io, msg, log=print):
    d = io.pad.d
    t0 = time.time()
    phase = 0
    for v in msg:
        phase ^= 1
        d.send_state(fastio.SLOT_MS, fastio.mask_for(v, phase))
    d.send_state(60, 0)
    d.wait_all(timeout=60 + len(msg) * fastio.SLOT_MS / 1000)
    dt = time.time() - t0
    log(f'  {len(msg)} バイトを {dt:.1f} 秒で送った（{len(msg) / dt:.1f} B/s）')


def main():
    io = box_ace.Io(note='2 段ブートを実機で通す')
    errs = []
    try:
        h = open_hexpad(io)
        code = IR.build(targetw=True)
        ncode = IR.sym('saved', targetw=True) - IR.BASE
        tw = IR.sym('target', targetw=True)
        st1 = S1.build(base=AREA_C, stage=AREA_A, maxlen=512, tag='device')
        fb = FB.build(base=AREA_A, auto_stage=AREA_B, auto_size=512, auto_budget=1800, tag='device_chain')
        mod = build_module(AREA_D, tw)
        print(f'stage1 {len(st1)}／fastboot {len(fb)}／module {len(mod)} バイト', flush=True)
        if h.dump(IR.BASE, ncode) != code[:ncode]:
            raise SystemExit('呼び先の語つきの常駐コードが入っていない。run_device_novtwo.py を先に通すこと')
        fastio.ensure(h)
        print(f'stage1 を {AREA_C:08X} に置く…', flush=True)
        fastio.send(io, h, AREA_C, st1)
        for a, n in ((AREA_A, 512), (AREA_B, 64), (AREA_D, 64), (MARK, 4)):
            h.write(a, bytes(min(n, 8)), h.dump(a, min(n, 8)))      # 先頭だけ消す（速さのため）
        h.write(tw, (AREA_C | 1).to_bytes(4, 'little'), old=h.dump(tw, 4))
        print('呼び先を stage1 にした。v2 を閉じる', flush=True)
        h.exit(); time.sleep(1.5)

        io.pad.d.press('B', 'MINUS', ms=1700, release_ms=200, wait=True); time.sleep(0.6)
        msg1 = struct.pack('<HHI', len(fb), 0, fnv(fb)) + fb
        print(f'一段目に {len(msg1)} バイト送る…', flush=True)
        stream(io, msg1)
        time.sleep(1.0)
        msg2 = struct.pack('<HHII', len(mod), 3, AREA_D, fnv(mod)) + mod
        print(f'二段目に {len(msg2)} バイト送る…', flush=True)
        stream(io, msg2)
        time.sleep(2.0)

        h2 = open_hexpad(io)
        mk = h2.dump(MARK, 1)[0]
        tgt = int.from_bytes(h2.dump(tw, 4), 'little')
        print(f'印 {mk:02X}（A5 が正しい）／呼び先 {tgt:08X}（0 が正しい）', flush=True)
        if mk != 0xA5:
            errs.append(f'module が動いていない（印 {mk:02X}）')
        if h2.hash(AREA_A, len(fb)) != fnv(fb):
            errs.append('Stage 2（fastboot）の中身が違う')
        if bytes(h2.dump(AREA_D, len(mod))) != mod:
            errs.append('module の中身が違う')
        if h2.hash(IR.BASE, ncode) != fnv(code[:ncode]):
            errs.append('常駐コードの機械語が壊れた')
        h2.exit()
    finally:
        io.close()
    print('\n合格' if not errs else '\n不合格:\n  ' + '\n  '.join(errs))
    return 1 if errs else 0


if __name__ == '__main__':
    sys.exit(main())
