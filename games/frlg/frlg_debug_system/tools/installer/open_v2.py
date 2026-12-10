"""簡易版エディタ（「0000 F8」が出ている状態）から hexpad v2 を開く（リセット後・フックが外れた後の手順を自動で）。

  1. 簡易版「0000 F8」で SELECT → 完成版エディタ
  2. 完成版で RAM の 0x020399F4（簡易版の飛び先）を 98 0C → 18 0E、gMain.callback1 を元の値 → AD 99 03 02
  3. START → 簡易版がまた出る。表示が「0000 05」（飛び台の先頭 1 バイト）なのを確かめて SELECT → 飛び台（SB2+0xE18）→ v2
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
LAUNCHER_FIRST = 0x05                                   # 飛び台（SB2+0xE18）の先頭 1 バイト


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


if __name__ == '__main__':
    log = open(GAME / 'logs/frlg_debug_system/hexpad_install.txt', 'a', encoding='utf-8')
    print(time.strftime('%F %T'), 'open_v2', file=log, flush=True)
    io = box_ace.Io()
    try:
        h = open_v2(io, log)
        print('v2 が開いた', h.read())
    finally:
        io.close()
