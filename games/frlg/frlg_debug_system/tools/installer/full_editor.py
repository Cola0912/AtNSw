"""flag3 の完成版バイナリエディタを、画面を読みながら操作して実機のメモリを読む（読むだけ）。

エディタの操作（flag3 の記事と逆アセンブル）:
  ←/→  選ぶ 2 けたを動かす（0〜3 = アドレスの 4 組、4 = 中身）
  ↓/↑  選んだ 2 けたを ±1、R/L で ±0x10。アドレスは 32 ビットの足し算なので繰り上がる
  A / B / SELECT  表示中の中身をいまのアドレスへ**書き込む**  ← この道具は絶対に押さない
  START  終了してゲームへ戻る
画面: 右側に 20 行。上から 10 行目（index 9）がいまのアドレス。1 行目は画面の端で切れるので読まない。
字は 8 ドットのマス目（3 倍画像で 24 ドット）に乗っている。型は data/research/ace/fulleditor_glyphs.npz（実機の画面から作った）。
"""
import sys
import time
from pathlib import Path

import cv2
import numpy as np

GAME = Path(__file__).resolve().parents[3]          # games/frlg
sys.path.insert(0, str(GAME / 'scripts')); sys.path.insert(0, str(GAME / 'src'))

GLYPHS = GAME / 'data/research/ace/fulleditor_glyphs.npz'
LOG = GAME / 'logs/frlg_debug_system'
X0, Y0, CELL = 430, 0, 24
CUR_ROW = 9
FORBIDDEN = {'A', 'B', 'MINUS', 'X', 'Y', 'ZL', 'ZR', 'HOME', 'CAPTURE'}   # 書き込みや画面外の操作になるもの


def _corr(a, b):
    a = a - a.mean(); b = b - b.mean()
    return float((a * b).sum() / (np.sqrt((a * a).sum() * (b * b).sum()) + 1e-6))


class FullEditor:
    def __init__(self, io):
        self.io = io
        d = np.load(GLYPHS); self.tpl = {k: d[k] for k in d.files}
        self.cursor = None

    # ------------------------------------------------------------ 画面
    def _cell(self, g, r, k):
        return g[Y0 + r * CELL:Y0 + (r + 1) * CELL, X0 + k * CELL:X0 + (k + 1) * CELL]

    def _read_once(self):
        im = self.io.big()
        g = cv2.cvtColor(im, cv2.COLOR_BGR2GRAY).astype(np.float32)
        rows, worst = [], 1.0
        for r in range(1, 20):
            s = ''
            for k in list(range(8)) + [9, 10]:
                c = self._cell(g, r, k)
                sc = sorted(((_corr(c, t), ch) for ch, t in self.tpl.items()), reverse=True)
                if sc[0][0] < 0.8: return None
                worst = min(worst, sc[0][0] - sc[1][0]); s += sc[0][1]
            rows.append((int(s[:8], 16), int(s[8:], 16)))
        # 行のアドレスが 1 ずつ並んでいるか（読み違いの検出）
        for (a, _), (b, _) in zip(rows, rows[1:]):
            if (b - a) & 0xFFFFFFFF != 1: return None
        # 赤い 2 けた（カーソル）
        hsv = im[CUR_ROW * CELL:(CUR_ROW + 1) * CELL]
        red = (hsv[:, :, 2].astype(int) - hsv[:, :, 1] > 80) & (hsv[:, :, 2] > 150)
        score = []
        for p in range(5):
            ks = (2 * p, 2 * p + 1) if p < 4 else (9, 10)
            score.append(int(sum(red[:, X0 + k * CELL:X0 + (k + 1) * CELL].sum() for k in ks)))
        cur = int(np.argmax(score)) if max(score) > 20 else None
        return {'rows': rows, 'addr': rows[CUR_ROW - 1][0], 'cursor': cur, 'margin': worst}

    def read(self, tries=30):
        last = None
        for _ in range(tries):
            r = self._read_once()
            if r is not None and last is not None and r['rows'] == last['rows'] and r['cursor'] == last['cursor']:
                self.cursor = r['cursor']
                return r
            last = r
            time.sleep(0.1)
        raise RuntimeError('完成版エディタの画面が読めない')

    # ------------------------------------------------------------ 操作（書き込みのボタンは押さない）
    def _press(self, key):
        if key in FORBIDDEN:
            raise RuntimeError(f'{key} は書き込みになるので押さない')
        self.io.pad.press(key, ms=30); time.sleep(0.35)

    def _move_cursor(self, want):
        assert 0 <= want <= 3
        for _ in range(10):
            cur = self.read()['cursor']
            if cur == want: return
            if cur is None: raise RuntimeError('カーソルが見えない')
            if cur == 4:   # 中身の欄にいたら、左へ戻す（右へ回すと 0 番に戻るが、念のため左）
                self._press('LEFT'); continue
            self._press('RIGHT' if want > cur else 'LEFT')
        raise RuntimeError('カーソルを動かせない')

    def goto(self, target):
        """アドレスを target にする。ニブル（4 ビット）ごとに -8〜+7 の足し算に分けて、少ない回数で押す"""
        target &= 0xFFFFFFFF
        for _ in range(6):
            cur = self.read()['addr']
            diff = (target - cur) & 0xFFFFFFFF
            if diff == 0: return
            digits = []
            for i in range(8):
                d = diff & 0xF; diff >>= 4
                if d > 7: d -= 16; diff += 1
                digits.append(d)               # digits[i] は 16**i の桁
            for i in range(7, -1, -1):
                d = digits[i]
                if d == 0: continue
                self._move_cursor(3 - i // 2)
                key = ('R' if d > 0 else 'L') if i % 2 else ('DOWN' if d > 0 else 'UP')
                for _ in range(abs(d)):
                    self._press(key)
        if self.read()['addr'] != target:
            raise RuntimeError(f'アドレスを {target:08X} にできない')

    def dump(self, addr, n):
        """addr から n バイトを読む。1 画面で addr-8 … addr+10 が見えるので、addr+8 に合わせて 19 バイトずつ"""
        out = {}
        a = addr
        while a < addr + n:
            self.goto(a + 8)
            r = self.read()
            for ad, v in r['rows']:
                out[ad] = v
            a += 19
        return bytes(out[x] for x in range(addr, addr + n))

    def u32(self, addr):
        return int.from_bytes(self.dump(addr, 4), 'little')
