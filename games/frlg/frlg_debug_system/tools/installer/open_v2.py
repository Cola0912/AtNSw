"""簡易版エディタ（「0000 F8」が出ている状態）から hexpad v2 を開く（リセット後・フックが外れた後の手順を自動で）。

  1. 簡易版「0000 F8」で SELECT → 完成版エディタ
  2. 完成版で RAM の 0x020399F4（簡易版の飛び先）を 98 0C → 18 0E、gMain.callback1 を元の値 → AD 99 03 02
（2026-12-11 以降はこの道具の quick() を使う。ボックス 14 の名前を変えたので、入れ替えたあと SELECT 一回で v2 が開く）

  3. START → 簡易版がまた出る。表示が「0000 70」（飛び台の先頭 1 バイト）なのを確かめて SELECT → 飛び台（SB2+0xE18）→ v2
簡易版の表示の 2 けたは飛び先のメモリの中身（完成版 = F8、飛び台 = 05）。合わせる値ではないので、↑↓→← は押さない。
書くのは RAM だけ（セーブには残らない）。書く前に今の値を確かめ、違えば止める。
"""
import sys
import time
from pathlib import Path

GAME = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(GAME / 'scripts')); sys.path.insert(0, str(GAME / 'src')); sys.path.insert(0, str(Path(__file__).parent))
import numpy as np  # noqa: E402
import box_ace  # noqa: E402
import full_editor  # noqa: E402
import hexpad2_io  # noqa: E402

CB1 = 0x030022E0
CB1_ORIG = bytes.fromhex('05960508')
HOOK = bytes.fromhex('AD990302')
TARGET = 0x020399F4
LAUNCHER_FIRST = 0x70                                   # 飛び台（SB2+0xE18）の先頭 1 バイト


def simple(io, want):
    """簡易版の表示（位置 0000、飛び先の先頭 1 バイト）が want かを確かめる。
    表示の値は飛び先のメモリの中身なので、↑↓→← で変えてはいけない（変えると飛び先が書き換わる）"""
    d = np.load(box_ace.GLYPHS); tpl = {k: d[k] for k in d.files}
    r = box_ace.editor_read(io, tpl)
    if r is None: raise RuntimeError('簡易版エディタが読めない')
    if r != (0, want): raise RuntimeError(f'簡易版の表示が {r[0]:04X} {r[1]:02X}（予定 0000 {want:02X}）。何も押さずに止める')


def open_v2(io, log=None, from_f8=True):
    if from_f8:
        simple(io, 0xF8)
        io.pad.press('MINUS', ms=60); time.sleep(1.5)
    w = full_editor.Writer(io)
    w.read()
    cb = bytes(w.dump(CB1, 4))
    if cb == HOOK:
        pass
    elif cb != CB1_ORIG:
        raise RuntimeError(f'callback1 が予定と違う: {cb.hex()}')
    sb2 = int.from_bytes(w.dump(0x0300423C, 4), 'little')
    want = (Path(__file__).parents[2] / 'build/launcher.bin').read_bytes()
    cur = bytes(w.dump(sb2 + 0xE18, len(want)))
    if cur != want:
        bad = [i for i in range(len(want)) if cur[i] != want[i]]
        if log: print(f'飛び台の違い: {[(hex(i), cur[i], want[i]) for i in bad]}', file=log, flush=True)
        if bad != [0]: raise RuntimeError(f'飛び台が予定と違う（{len(bad)} バイト）。直さずに止める')
        w.write(sb2 + 0xE18, want[:1], old=cur[:1], log=log)      # 簡易版の表示を変えて書き換えた先頭 1 バイトを戻す（RAM だけ）
    t = bytes(w.dump(TARGET, 2))
    if t != bytes.fromhex('180E'):
        w.write(TARGET, bytes.fromhex('180E'), old=bytes.fromhex('980C'), log=log)
    if cb != HOOK:
        w.write(CB1, HOOK, old=CB1_ORIG, log=log)
    io.pad.press('PLUS', ms=60); time.sleep(1.5)        # START: 完成版を閉じる → 簡易版
    simple(io, LAUNCHER_FIRST)
    io.pad.press('MINUS', ms=60); time.sleep(1.5)
    h = hexpad2_io.Hexpad2(io, log=log)
    h.read()
    return h


def is_box_screen(im):
    """ボックス整理の画面か（上の「でもちポケモン」の緑のボタンがあるか。3 倍画像）"""
    b, g, r = im[10:50, 255:445].mean(axis=(0, 1))
    return g - b > 30 and g - r > 30


def quick(io, at=1, log=None):
    """フィールドから: パソコン → ボックスを せいりする → 入れ替え → 閉じる → 「0000 70」を確かめて SELECT。
    ボックス 14 の名前を `ねせ　　おお　　` にしてあるので、完成版エディタを通らずに v2 が開く（docs/quick_launch.md）。
    at = パソコンを開いたときに出るボックスの番号（前回の終わりが 1 番なので既定は 1）"""
    io.press('A', 2.0, 'A', 1.5, 'A', 2.0, 'A', 1.5, 'A', 1.5, gap=0.1)   # パソコン → マサキ → よびだした → メニュー
    io.press('DOWN', 'DOWN', gap=0.4); time.sleep(0.4)
    io.press('A', 3.0, gap=0.1)                                           # ボックスを せいりする
    im = io.shot('quick_box.png')
    if not is_box_screen(im):
        raise RuntimeError('ボックス整理の画面が出ていない（パソコンの前に立っていない？）。入れ替えずに止める')
    io.press('UP', 0.8, gap=0.1)                                          # 見出しへ
    box_ace.swap_ffc9(io, at)                                             # ボックス 3 で入れ替えて戻す（ボックス 1 の見出しで終わる）
    io.press('B', 2.5, 'B', 2.0, gap=0.1)                                 # メニューへ
    io.press('DOWN', 'DOWN', gap=0.4); time.sleep(0.4)
    io.press('A', 2.5, gap=0.1)                                           # さようなら
    io.press('UP', gap=0.4); time.sleep(0.4)                              # 殿堂入り後は 5 行。上へ回り込んで いちばん下
    io.press('A', 2.5, gap=0.1)                                           # スイッチをきる
    simple(io, LAUNCHER_FIRST)                                            # 「0000 70」。違えば押さずに止める
    io.pad.press('MINUS', ms=60); time.sleep(1.5)
    h = hexpad2_io.Hexpad2(io, log=log)
    h.read()
    return h


if __name__ == '__main__':
    log = open(GAME / 'logs/frlg_debug_system/hexpad_install.txt', 'a', encoding='utf-8')
    print(time.strftime('%F %T'), 'open_v2', file=log, flush=True)
    io = box_ace.Io()
    try:
        h = open_v2(io, log)
        print('v2 が開いた', h.read())
    finally:
        io.close()
