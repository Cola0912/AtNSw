"""常駐コード（B+SELECT で v2 を開く VBlank の仕掛け）を、実機と同じ ROM・セーブの mGBA で確かめる。

  python frlg_debug_system/tests/emu/run_emu_resident.py
mGBA の窓が 1 分ほど開く。実機には触らない。tests/harness/run_harness5.py が部品ごとの試験なのに対し、
こちらは本物のゲームの中で通しで動かす試験。
"""
import sys
import time
from pathlib import Path

SYS = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(SYS / 'tools' / 'emu'), str(SYS / 'tools' / 'installer'), str(SYS / 'tests' / 'harness')]
import install_resident as IR  # noqa: E402
import run_harness  # noqa: E402
from bench import Bench, B_, SELECT, START, CB1, FIELD_CB1, patch_keyinput  # noqa: E402

HOLD = 90        # 常駐コードが開くまでのフレーム数


def syms():
    elf = run_harness.B / 'resident_device.elf'
    return {n: int(a, 16) for a, _, n in (l.split() for l in run_harness.tool('nm', elf).splitlines())}


def main():
    code, n = patch_keyinput(IR.build(trace=False))
    if n != 1:
        raise SystemExit(f'KEYINPUT の定数が {n} 個（1 個のはず）')
    s = syms()
    errs = []
    t0 = time.time()
    with Bench() as b:
        b.to_field()
        print(f'フィールドまで {time.time() - t0:.0f} 秒  位置 {b.pos()}', flush=True)
        b.hold_hw(0)
        b.write(IR.BASE, code)
        if b.read(IR.BASE, len(code)) != code:
            errs.append('書き込んだコードが読み返せない')
        b.u32w(IR.VBLANK_SLOT, IR.BASE | 1)
        b.run(0.5)
        if b.u32(CB1) != FIELD_CB1:
            errs.append(f'入れただけでフィールドが壊れた（cb1 {b.u32(CB1):08X}）')

        b.hold_hw(B_ | SELECT)
        b.run(60 / 59.73)
        held60 = b.u32(s['held'])
        if not 50 <= held60 <= 66:
            errs.append(f'60 フレームでの数え {held60}')
        if b.u32(s['state']) != 0:
            errs.append('60 フレームで早く開いた')
        b.run(50 / 59.73)
        if b.u32(s['state']) != 1:
            errs.append(f'{HOLD} フレーム押しても開かない（state {b.u32(s["state"])}）')
        if b.u32(CB1) != FIELD_CB1:
            errs.append(f'開いた後の cb1 が戻っていない（{b.u32(CB1):08X}）')
        png = b.shot()
        print('v2 の画面', png, flush=True)
        if png is None:
            errs.append('画面を保存できない')

        # v2 が開いている間は数えは止まったまま（仕様）。START だけ押すと v2 は命令 00 = 終了
        b.hold_hw(0)
        b.v2_press(0x00, cmd=True)        # 命令 00 = 終了（UP+START）
        b.run(0.4)
        if b.u32(s['state']) != 0:
            errs.append(f'v2 が閉じない（state {b.u32(s["state"])}）')
        b.run(0.5)
        if b.u32(s['held']) != 0:
            errs.append(f'閉じた後に数えが戻らない（{b.u32(s["held"])}）')
        if b.u32(CB1) != FIELD_CB1:
            errs.append(f'閉じた後の cb1（{b.u32(CB1):08X}）')
    print('合格' if not errs else '不合格:\n  ' + '\n  '.join(errs))
    return 1 if errs else 0


if __name__ == '__main__':
    sys.exit(main())
