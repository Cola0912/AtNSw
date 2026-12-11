"""モジュールキャッシュ（stage1 が RAM の札を見て、合えば転送せずに呼ぶ）をエミュレーターで試す。

  python frlg_debug_system/tests/emu/run_emu_cache.py

1. 札が正しい → 転送なしで module が動く
2. 札の大きさを 1 バイト変える（＝ハッシュが合わない）→ 動かない（受け取りに入って時間切れ）
3. 札を消す → 動かない
"""
import sys
from pathlib import Path

SYS = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(SYS / 'tools' / 'emu'), str(SYS / 'tools' / 'installer'), str(SYS / 'tests' / 'harness'),
                str(SYS / 'tests' / 'emu')]
import install_resident as IR  # noqa: E402
import install_stage1 as S1  # noqa: E402
import modules  # noqa: E402
import run_harness as rh  # noqa: E402
from bench import B_, SELECT, Bench, patch_keyinput  # noqa: E402
from bench_v2_write import FPS  # noqa: E402

AREA_AB, AREA_C, MARK = 0x0203A180, 0x0203A580, 0x0203A900
CACHE = modules.AREAS['H'][0]
HOLD = 95


def build_module(base, mark_value):
    src = rh.B / 'cachemod.s'
    src.write_text('.syntax unified\n.thumb\n.align 2\n.global m\nm:\n'
                   f'    ldr r0, =0x{MARK:08X}\n    movs r1, #0x{mark_value:02X}\n    strb r1, [r0]\n'
                   '    movs r0, #0\n    bx lr\n    .pool\n', encoding='utf-8')
    rh.tool('as', '-mcpu=arm7tdmi', '-mthumb', '-o', rh.B / 'cachemod.o', src)
    rh.tool('ld', '-Ttext', hex(base), '-e', hex(base), '-o', rh.B / 'cachemod.elf', rh.B / 'cachemod.o')
    rh.tool('objcopy', '-O', 'binary', rh.B / 'cachemod.elf', rh.B / 'cachemod.bin')
    return (rh.B / 'cachemod.bin').read_bytes()


def main():
    st1 = S1.build(base=AREA_C, stage=AREA_AB, budget=180, tag='emu_cache')  # 試験用に時間切れを 3 秒に
    res, _ = patch_keyinput(IR.build(targetw=True))
    tw = IR.sym('target', targetw=True)
    mod = build_module(AREA_AB, 0x77)
    print(f'stage1 {len(st1)}／module {len(mod)} バイト', flush=True)
    errs = []
    with Bench() as b:
        b.to_field(); b.hold_hw(0)
        b.write(IR.BASE, res); b.u32w(IR.VBLANK_SLOT, IR.BASE | 1)
        b.write(AREA_C, st1); b.u32w(tw, AREA_C | 1)

        def press():
            b.write(MARK, b'\x00')
            b.hold_hw(B_ | SELECT); b.run(HOLD / FPS); b.hold_hw(0); b.run(0.4)
            v = b.read(MARK, 1)[0]
            b.run(4.0)            # 受け取りに入っていたら時間切れまで待つ
            return v

        b.write(AREA_AB, mod)
        b.write(CACHE, modules.card(AREA_AB, mod))
        got = press()
        print(f'1. 正しい札 → 印 {got:02X}（77 が正しい）', flush=True)
        if got != 0x77:
            errs.append('正しい札なのに module が動かない')

        bad = bytearray(modules.card(AREA_AB, mod)); bad[12] ^= 1
        b.write(CACHE, bytes(bad))
        got = press()
        print(f'2. ハッシュを 1 ビット変えた札 → 印 {got:02X}（00 が正しい）', flush=True)
        if got != 0:
            errs.append('ハッシュが合わない札で動いてしまう')

        b.write(CACHE, modules.card(AREA_AB, mod))
        b.write(AREA_AB + 2, bytes([mod[2] ^ 0xFF]))       # module を 1 バイト壊す
        got = press()
        print(f'2b. module を 1 バイト壊した → 印 {got:02X}（00 が正しい）', flush=True)
        if got != 0:
            errs.append('壊れた module が動いてしまう')
        b.write(AREA_AB, mod)

        b.write(CACHE, modules.no_card())
        got = press()
        print(f'3. 札を消した → 印 {got:02X}（00 が正しい）', flush=True)
        if got != 0:
            errs.append('札が無いのに動いてしまう')

        b.write(CACHE, modules.card(AREA_AB, mod))
        got = press()
        print(f'4. 札を戻した → 印 {got:02X}（77 が正しい）', flush=True)
        if got != 0x77:
            errs.append('札を戻しても動かない')
    print('合格' if not errs else '不合格:\n  ' + '\n  '.join(errs))
    return 1 if errs else 0


if __name__ == '__main__':
    sys.exit(main())
