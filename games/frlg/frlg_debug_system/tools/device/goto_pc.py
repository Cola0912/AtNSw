"""ポケモンセンターの中で、パソコンの真下に立たせる。

  python frlg_debug_system/tools/device/goto_pc.py

ACE（ボックス名）に入るには主人公がパソコンの前に立っている必要がある。
立ち上げ直したあとや、歩き回ったあとはここを通す。

実機で分かったこと（2026-12-12）:
  - 十字キーは 70ms では歩かない。メニューの選択は動くが、フィールドの移動には
    250ms 以上押す必要がある。
  - 画面の切り出しは暗い部屋だと縮むので、位置の判定には使わない。
    代わりに「A を押して画面が変わったか」で、目の前に何かあるかを見る。
"""
import sys
import time
from pathlib import Path

import numpy as np

GAME = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(GAME / 'scripts'), str(GAME / 'src')]

WALK_MS = 300          # 1 歩ぶん押す長さ
WALK_GAP = 0.35


def _frame(io):
    time.sleep(0.6)
    return io.src.frame()


def _changed(a, b, th=24):
    return float((np.abs(a.astype(int) - b.astype(int)).max(2) > th).mean())


def step(io, key, times=1):
    for _ in range(times):
        io.pad.press(key, ms=WALK_MS)
        time.sleep(WALK_GAP)


def talk_here(io):
    """いま向いている先に A。画面が変わったら（会話が出たら）True"""
    a = _frame(io)
    io.pad.press('A', ms=120)
    return _changed(a, _frame(io)) > 0.05


def close(io, n=4):
    for _ in range(n):
        io.pad.press('B', ms=120)
        time.sleep(0.5)


def goto_pc(io, log=print):
    """パソコンの前まで歩いて、会話が出る所で止まる。出せたら True。

    まず右上の角まで詰めてから、左へ 1 歩ずつずらして「上を向いて A」を試す。
    ポケモンセンターのパソコンは受付カウンターの右どなり、壁ぎわにある。
    """
    close(io)
    step(io, 'UP', 8)                 # 壁かカウンターに突き当たるまで
    step(io, 'RIGHT', 8)              # 右の壁まで
    for i in range(5):
        step(io, 'UP', 2)             # 壁ぎわまで上がって上を向く
        if talk_here(io):
            log(f'  右の壁から {i} 歩左でパソコンが開いた')
            return True
        step(io, 'DOWN', 1)
        step(io, 'LEFT', 1)
    log('  パソコンが見つからない（ポケモンセンターの中にいる？）')
    return False


def main():
    import box_ace
    io = box_ace.Io(note='パソコンの前に立つ')
    try:
        ok = goto_pc(io)
        print('パソコンの前に立った' if ok else '立てなかった')
        return 0 if ok else 1
    finally:
        io.close()


if __name__ == '__main__':
    sys.exit(main())
