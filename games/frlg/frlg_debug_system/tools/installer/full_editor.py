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

    def read(self, tries=12):
        last = None
        for _ in range(tries):
            r = self._read_once()
            if r is not None and last is not None and r['rows'] == last['rows'] and r['cursor'] == last['cursor']:
                self.cursor = r['cursor']
                return r
            if (r is not None and last is not None and r['cursor'] == last['cursor']
                    and [a for a, _ in r['rows']] == [a for a, _ in last['rows']]):
                stable_addr = r                # 値は毎フレーム描き直されるので、カウンターのような動く値は一致しない
            last = r
            time.sleep(0.1)
        if 'stable_addr' in locals():
            self.cursor = stable_addr['cursor']; stable_addr['moving'] = True
            return stable_addr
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


class Writer(FullEditor):
    """書き込み（SELECT = 中身を書いてアドレス +1）。1 バイトごとに、変更前の値・合わせた値・書いた後の値を画面で確かめる。
    A・B は押さない。SELECT は値を確かめた後だけ押す。RAM（0x02/0x03）以外には書かない。"""

    def _value(self):
        r = self.read()
        return r['addr'], r['rows'][CUR_ROW - 1][1], r

    def _to_value_cursor(self):
        for _ in range(8):
            cur = self.read()['cursor']
            if cur == 4: return
            self._press('RIGHT')
        raise RuntimeError('中身の欄にカーソルを動かせない')

    def write(self, addr, data, old=None, log=None):
        """addr から data を書く。old を渡せば、書く前の値がそれと一致するときだけ書く（既定は全部 0 のはず）"""
        if (addr >> 24) not in (2, 3) or ((addr + len(data) - 1) >> 24) not in (2, 3):
            raise RuntimeError(f'{addr:08X} は RAM ではないので書かない')
        old = bytes(len(data)) if old is None else old
        self.goto(addr + 1)                 # いったん動かして戻す（表示の値をメモリの中身で読み直させる）
        self.goto(addr)
        self._to_value_cursor()
        for i, v in enumerate(data):
            a = addr + i
            cur_addr, cur_v, r = self._value()
            if cur_addr != a: raise RuntimeError(f'アドレスがずれた: {cur_addr:08X} 予定 {a:08X}')
            mem_v = cur_v
            if mem_v != old[i]: raise RuntimeError(f'{a:08X} の今の値が {mem_v:02X}（予定 {old[i]:02X}）。書かずに止める')
            for _ in range(6):
                _, cv, _ = self._value()
                if cv == v: break
                d = (v - cv) & 0xFF
                if d > 0x80: d -= 0x100
                hi = (d + 8) // 16
                lo = d - hi * 16          # -8〜+7
                for _ in range(abs(hi)): self._press('R' if hi > 0 else 'L')
                for _ in range(abs(lo)): self._press('DOWN' if lo > 0 else 'UP')
            else:
                raise RuntimeError(f'{a:08X} を {v:02X} にできない')
            self.io.pad.press('MINUS', ms=30); time.sleep(0.45)     # SELECT: 書いて +1
            r = self.read()
            for _ in range(2):              # 取りこぼし: 待って読み直し、まだ進んでいなければ押し直す
                if r['addr'] != a: break
                time.sleep(0.6); r = self.read()
                if r['addr'] == a and r['rows'][CUR_ROW - 1][1] == v:
                    self.io.pad.press('MINUS', ms=30); time.sleep(0.45); r = self.read()
            if r['addr'] != a + 1: raise RuntimeError(f'書いた後のアドレス {r["addr"]:08X}（予定 {a + 1:08X}）')
            got = r['rows'][CUR_ROW - 2][1]
            if r['rows'][CUR_ROW - 2][0] != a or got != v:
                raise RuntimeError(f'{a:08X} に {v:02X} を書いたはずが {got:02X}')
            if log: print(f'{a:08X} {old[i]:02X}->{v:02X}', file=log, flush=True)
        # 最後に、表示の値を今のアドレスの中身のまま残す（次に A/B を誤って押しても変わらないように）
        return True
