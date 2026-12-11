"""実機で、hexpad v2 を使わずに常駐コードから fastboot を起動する（優先順位 1）。

  python frlg_debug_system/tests/device/run_device_novtwo.py

1. 常駐コードを「呼び先を差し替えられる版」（196 バイト）に入れ替える（RAM だけ。セーブは触らない）
2. 呼び先 = fastboot_auto にする
3. v2 を閉じ、フィールドで B+SELECT 長押し → fastboot が受信待ちに入る
4. module を送る（ヘッダー＋本体、ハッシュ付き）。module は印を書き、呼び先を 0 に戻す
5. B+SELECT で v2 が開くことを確かめ、印を読む（起動→転送→実行→終了→復旧がひと続きで通る）
"""
import struct
import subprocess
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
import open_v2  # noqa: E402
import run_harness as rh  # noqa: E402
from dump_rom import fnv  # noqa: E402
from hexpad2_io import Hexpad2, Hexpad2Error  # noqa: E402

MARK = 0x0203A900          # 印を書く所（安全と確かめた窓の中）
MOD_AT = 0x0203A880        # module を置く所


def build_module(mark, targetw, base):
    src = rh.B / 'novtwo_mod.s'
    src.write_text('.syntax unified\n.thumb\n.align 2\n.global m\nm:\n'
                   f'    ldr r0, =0x{mark:08X}\n    movs r1, #0x5A\n    strb r1, [r0]\n'
                   f'    ldr r0, =0x{targetw:08X}\n    movs r1, #0\n    str r1, [r0]\n'
                   '    movs r0, #0\n    bx lr\n    .pool\n', encoding='utf-8')
    rh.tool('as', '-mcpu=arm7tdmi', '-mthumb', '-o', rh.B / 'novtwo_mod.o', src)
    rh.tool('ld', '-Ttext', hex(base), '-e', hex(base), '-o', rh.B / 'novtwo_mod.elf', rh.B / 'novtwo_mod.o')
    rh.tool('objcopy', '-O', 'binary', rh.B / 'novtwo_mod.elf', rh.B / 'novtwo_mod.bin')
    return (rh.B / 'novtwo_mod.bin').read_bytes()


def open_hexpad(io):
    io.pad.d.press('B', 'MINUS', ms=1700, release_ms=200, wait=True); time.sleep(2.0)
    h = Hexpad2(io)
    try:
        h.read(); return h
    except Hexpad2Error:
        return open_v2.quick(io, at=1)


def main():
    io = box_ace.Io(note='v2 なしで fastboot を起動する（実機）')
    errs = []
    try:
        h = open_hexpad(io)
        code = IR.build(targetw=True)
        targetw = IR.sym('target', targetw=True)
        state = IR.sym('state', targetw=True)
        ncode = IR.sym('saved', targetw=True) - IR.BASE      # saved 以降は実行時のデータ（比べない）
        print(f'差し替え版の常駐コード {len(code)} バイト（target = {targetw:08X}、state = {state:08X}）', flush=True)
        fastio.ensure(h)
        entry = fastio.ensure_boot(io, h)
        h.write(MARK, bytes(4), h.dump(MARK, 4))                       # 印を消す

        if h.dump(IR.BASE, ncode) != code[:ncode]:
            if int.from_bytes(h.dump(state, 4), 'little') == 1:
                raise SystemExit('state が 1（踏み台から v2 が呼ばれている）。書き換えると戻り先が変わる。'
                                 ' パソコン経由（open_v2.quick）で開き直してから実行すること')
            cur = h.dump(IR.VBLANK_SLOT, 4)
            h.write(IR.VBLANK_SLOT, IR.ORIG_VBLANK.to_bytes(4, 'little'), old=cur)   # いったん外す
            print('常駐コードをいったん外して書き換える', flush=True)
            fastio.send(io, h, IR.BASE, code)
            if h.hash(IR.BASE, len(code)) != fnv(code):
                raise SystemExit('常駐コードのハッシュが合わない。割り込みの表は戻さない')
            h.write(IR.VBLANK_SLOT, (IR.BASE | 1).to_bytes(4, 'little'),
                    old=IR.ORIG_VBLANK.to_bytes(4, 'little'))
            print('常駐コードを入れ替えて掛け直した', flush=True)

        mod = build_module(MARK, targetw, MOD_AT)
        h.write(targetw, (FB.symbols()['fastboot_auto'] | 1).to_bytes(4, 'little'), old=h.dump(targetw, 4))
        print(f'呼び先を fastboot_auto（{FB.symbols()["fastboot_auto"] | 1:08X}）にした', flush=True)
        h.exit(); time.sleep(1.5)

        # --- ここから v2 は使わない ---
        msg = struct.pack('<HHII', len(mod), 3, MOD_AT, fnv(mod)) + mod
        print(f'B+SELECT 長押し → fastboot（module {len(mod)} バイト、全体 {len(msg)} バイト）', flush=True)
        io.pad.d.press('B', 'MINUS', ms=1700, release_ms=200, wait=True)
        time.sleep(0.6)
        d = io.pad.d
        phase = 0
        t0 = time.time()
        for v in msg:
            phase ^= 1
            d.send_state(fastio.SLOT_MS, fastio.mask_for(v, phase))
        d.send_state(60, 0)
        d.wait_all(timeout=60 + len(msg) * fastio.SLOT_MS / 1000)
        dt = time.time() - t0
        print(f'  {len(msg)} バイトを {dt:.1f} 秒で送った', flush=True)
        time.sleep(2.0)

        # --- 戻ってこられるか ---
        h2 = open_hexpad(io)
        got = h2.dump(MARK, 1)[0]
        tgt = int.from_bytes(h2.dump(targetw, 4), 'little')
        print(f'印 {got:02X}（5A が正しい）／呼び先 {tgt:08X}（0 に戻っているのが正しい）', flush=True)
        if got != 0x5A:
            errs.append(f'module が動いていない（印 {got:02X}）')
        if tgt != 0:
            errs.append(f'呼び先が戻っていない（{tgt:08X}）')
        if h2.hash(IR.BASE, ncode) != fnv(code[:ncode]):
            errs.append('常駐コードの機械語が壊れた')
        if bytes(h2.dump(MOD_AT, len(mod))) != mod:
            errs.append('写した module の中身が違う')
        h2.exit()
    finally:
        io.close()
    print('\n合格' if not errs else '\n不合格:\n  ' + '\n  '.join(errs))
    return 1 if errs else 0


if __name__ == '__main__':
    sys.exit(main())
