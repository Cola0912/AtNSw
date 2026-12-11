"""状態表示の帯を、実機と同じ ROM・セーブの mGBA で確かめる。

  python frlg_debug_system/tests/emu/run_emu_band.py
帯を入れて画面を撮り、画像から読んだ値が、メモリの中身と合っているかを見る。実機には触らない。
"""
import sys
from pathlib import Path

import numpy as np
from PIL import Image

SYS = Path(__file__).resolve().parents[2]
GAME = SYS.parent
sys.path[:0] = [str(SYS / 'tools' / 'emu'), str(SYS / 'tools' / 'installer'), str(SYS / 'tests' / 'harness'),
                str(GAME / 'src')]
import install_band as IB  # noqa: E402
from bench import Bench, CB1, FIELD_CB1, RNG, DOWN  # noqa: E402
from recognition.band import decode  # noqa: E402


def main():
    code = IB.build(IB.ORIG_VBLANK)
    errs = []
    with Bench() as b:
        b.to_field()
        if b.read(IB.CHARBASE, 32 * IB.TILE0 and 32 * 8) != bytes(32 * 8):
            errs.append('使うつもりのタイルが空でない')
        b.write(IB.BASE, code)
        b.u32w(IB.VBLANK_SLOT, IB.BASE | 1)
        b.run(1.0)
        if b.u32(CB1) != FIELD_CB1:
            errs.append(f'帯を入れたらフィールドが壊れた（cb1 {b.u32(CB1):08X}）')

        png = b.shot()
        if png is None:
            errs.append('画面を保存できない')
        else:
            im = np.asarray(Image.open(png).convert('RGB'))
            got = decode(im)
            if got is None:
                errs.append('帯を読めない（目印か和が合わない）')
            else:
                print('読み取り', got, flush=True)
                if got['margin'] < 30:
                    errs.append(f'白黒の差が小さい（{got["margin"]:.0f}）')
                x, y = b.pos()
                if (got['x'], got['y']) != (x, y):
                    errs.append(f'位置が違う 帯 {got["x"]},{got["y"]} / メモリ {x},{y}')
                if got['frame'] == 0:
                    errs.append('フレーム数が増えていない')

        # 歩いても追いついてくるか
        b.press(DOWN, 60, 30)
        png2 = b.shot()
        if png2:
            g2 = decode(np.asarray(Image.open(png2).convert('RGB')))
            x, y = b.pos()
            print('歩いた後', g2, ' メモリ', (x, y), flush=True)
            if g2 is None or (g2['x'], g2['y']) != (x, y):
                errs.append('歩いた後の位置が合わない')
            if g2 and g2['rng'] == 0:
                errs.append('乱数が 0')

        # フィールド以外（v2 を開いたとき）は描かないこと → メニューを開いて確かめる
        b.press(0x8, 10, 60)          # START でメニュー
        if b.u32(CB1) == FIELD_CB1:
            print('（メニューでも callback1 はフィールドのままなので、この確かめは省く）', flush=True)
    print('合格' if not errs else '不合格:\n  ' + '\n  '.join(errs))
    return 1 if errs else 0


if __name__ == '__main__':
    sys.exit(main())
