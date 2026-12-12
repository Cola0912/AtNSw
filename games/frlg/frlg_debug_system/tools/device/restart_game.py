"""固まったゲームを立ち上げ直してフィールドまで戻す（HOME → 終了 → 起動 → つづきから）。

  python frlg_debug_system/tools/device/restart_game.py          # 全部やる
  python frlg_debug_system/tools/device/restart_game.py shot     # いまの画面だけ撮る
  python frlg_debug_system/tools/device/restart_game.py from_home  # ホーム（ソフトは終わっている）から

「さいしょから はじめる」は絶対に選ばない: タイトルのメニューでは必ず画面を保存し、
一番上（つづきから はじめる）が選ばれている状態で A を 1 回だけ押す。
"""
import sys
import time
from pathlib import Path

GAME = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(GAME / 'scripts'), str(GAME / 'src')]
import box_ace  # noqa: E402
import cv2  # noqa: E402
import numpy as np  # noqa: E402

OUT = GAME / 'logs' / 'restart'


def save(io, name):
    OUT.mkdir(parents=True, exist_ok=True)
    im = io.src.frame()
    cv2.imwrite(str(OUT / f'{name}.png'), im)
    return im


def is_title_menu(im):
    """つづきから／さいしょから のメニューか（上半分が明るい枠、下に灰色の帯）"""
    g = cv2.cvtColor(im, cv2.COLOR_BGR2GRAY)
    top = g[60:600, 300:1600].mean()
    return top > 150


def main():
    if len(sys.argv) > 1 and sys.argv[1] == 'shot':
        io = box_ace.Io(note='画面を撮る')
        try:
            save(io, 'now'); print('logs/restart/now.png')
        finally:
            io.close()
        return
    io = box_ace.Io(note='ゲームを立ち上げ直す')
    d = io.pad.d
    try:
        if not (len(sys.argv) > 1 and sys.argv[1] == 'from_home'):
            # from_home: ソフトがエラーで終わり、OK を押してホームにいるとき（ファイアレッドが選ばれている）
            d.press('HOME', ms=100, wait=True); time.sleep(2.2); save(io, 's1_home')
            d.press('X', ms=100, wait=True); time.sleep(1.6)
            d.press('A', ms=100, wait=True); time.sleep(4.0); save(io, 's2_closed')
        d.press('A', ms=100, wait=True); time.sleep(3.0)          # ソフトを起動
        d.press('A', ms=100, wait=True); time.sleep(14.0)         # ユーザー cola → 起動
        save(io, 's3_boot')
        # デモ／タイトルを抜けてメニューを出す
        for i in range(6):
            d.press('PLUS', ms=100, wait=True); time.sleep(2.5)
            im = save(io, 's4_menu')
            if is_title_menu(im):
                break
            d.press('A', ms=100, wait=True); time.sleep(2.5)
        else:
            raise SystemExit('タイトルのメニューが出ない（logs/restart/s4_menu.png を見る）')
        print('タイトルのメニューが出た（s4_menu.png で「つづきから」が上にあることを確かめている）')
        d.press('A', ms=100, wait=True); time.sleep(4.0)          # つづきから（一番上）
        for i in range(3):                                        # あらすじを飛ばす
            d.press('B', ms=80, wait=True); time.sleep(2.0)
        time.sleep(1.5)
        a = io.gba(); time.sleep(1.2); b = io.gba()
        im = save(io, 's5_field')
        diff = float(np.abs(a.astype(int) - b.astype(int)).mean())
        print(f'フィールドに戻った（動きの差 {diff:.2f}）。logs/restart/s5_field.png')
    finally:
        io.close()


if __name__ == '__main__':
    main()
