"""hexpad（src/ram_writer/hexpad.s）を、画面を読みながら操作する。

画面（GBA の 8 ドットのマス = 3 倍画像の 24 ドット、30×20 マス）:
  0 行目: アドレス 8 けた(0-7) / 入力 8 けた赤(9-16) / 入力の個数(18) / 結果 2 けた(20-21)
  1〜19 行目: 行アドレスの下 4 けた(0-3) / 12 バイト(4-27) / 12 バイトの和の下 8 ビット 赤(28-29)
操作: → + (A=1 B=2 L=4 R=8) で 4 ビットを入力、← 入力を消す、
      ↑ 入力 8 けた → アドレス / 入力なし → 228 バイト戻る
      ↓ 入力 4 けた EEVV → 今の値が EE なら VV を書いて +1 / 入力なし → 228 バイト進む
      START 終わる
字の型は flag3 の完成版エディタと同じ（同じ字のタイル）: data/research/ace/fulleditor_glyphs.npz
"""
import sys
import time
from pathlib import Path

import cv2
import numpy as np

GAME = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(GAME / 'scripts')); sys.path.insert(0, str(GAME / 'src'))
GLYPHS = GAME / 'data/research/ace/fulleditor_glyphs.npz'
RED_GLYPHS = GAME / 'data/research/ace/hexpad_red_glyphs.npz'   # 赤い字（影が太い）。実機の画面の行の和から作った
TOP0 = 4         # 0 行目は上の 4 ドットが画面の端で欠けるので、そこを除いて比べる
CELL = 24
SHIFT_X = 2      # 完成版エディタの X0=430（= 18×24 − 2）と同じずれ
PAGE = 228
NIB_KEYS = [(1, 'A'), (2, 'B'), (4, 'L'), (8, 'R')]


def _corr(a, b):
    a = a - a.mean(); b = b - b.mean()
    return float((a * b).sum() / (np.sqrt((a * a).sum() * (b * b).sum()) + 1e-6))


class HexpadError(RuntimeError):
    pass


class Hexpad:
    def __init__(self, io, log=None):
        self.io = io
        d = np.load(GLYPHS); self.tpl = {k: d[k] for k in d.files}
        d = np.load(RED_GLYPHS); self.red = {k: d[k] for k in d.files}
        self.log = log

    # ------------------------------------------------------------ 画面
    def _digit(self, g, r, k, red=False):
        top = TOP0 if r == 0 else 0
        c = g[r * CELL + top:(r + 1) * CELL, k * CELL:(k + 1) * CELL]
        tpl = self.red if red else self.tpl
        sc = sorted(((_corr(c, t[top:]), ch) for ch, t in tpl.items()), reverse=True)
        self._second[(r, k)] = [(c2, sc[0][0] - v2) for v2, c2 in sc[1:4]]
        return sc[0][1], sc[0][0]

    def _digits(self, g, r, ks, red=False):
        s, worst = '', 1.0
        for k in ks:
            ch, v = self._digit(g, r, k, red); s += ch; worst = min(worst, v)
        return s, worst

    def _read_once(self):
        self._second = {}
        im = self.io.big()
        im = np.pad(im, ((0, 0), (SHIFT_X, 0), (0, 0)), mode='edge')     # 映像は GBA のマス目より 2 ドット左にずれている
        g = cv2.cvtColor(im, cv2.COLOR_BGR2GRAY).astype(np.float32)
        head, w0 = self._digits(g, 0, range(8))
        inp, w1 = self._digits(g, 0, range(9, 17), red=True)
        cnt, w2 = self._digits(g, 0, [18])
        res, w3 = self._digits(g, 0, [20, 21])
        if min(w0, w2, w3) < 0.7: return None
        addr = int(head, 16)
        rows = []
        for r in range(1, 20):
            s, w = self._digits(g, r, range(28))
            sm, ws = self._digits(g, r, [28, 29], red=True)
            if min(w, ws) < 0.5: return None      # 読み違いは行の和で見つける
            b = bytes.fromhex(s[4:])
            ok = (sum(b) & 0xFF) == int(sm, 16)
            if not ok:
                b, sm, ok = self._fix_row(r, s, sm)
            ra = addr + (r - 1) * 12
            if int(s[:4], 16) != ra & 0xFFFF: return None
            rows.append((ra, b, ok))
        return {'addr': addr, 'input': inp, 'count': int(cnt, 16), 'result': int(res, 16), 'rows': rows,
                'input_ok': w1 >= 0.7}

    def _fix_row(self, r, s, sm):
        """和が合わない行: 字を 1 つだけ 2 番目の候補に替えて、和が合う替え方が 1 通りだけならそれにする"""
        cells = [(k, s[k]) for k in range(4, 28)] + [(28, sm[0]), (29, sm[1])]
        fixes = []
        for k, ch in cells:
            for a_ch, margin in self._second.get((r, k), []):
                if margin > 0.6: continue
                s2 = s[:k] + a_ch + s[k + 1:] if k < 28 else s
                sm2 = (a_ch + sm[1] if k == 28 else sm[0] + a_ch) if k >= 28 else sm
                b2 = bytes.fromhex(s2[4:])
                if (sum(b2) & 0xFF) == int(sm2, 16): fixes.append((margin, b2, sm2))
        fixes.sort(key=lambda t: t[0])
        if len(fixes) == 1 or (fixes and fixes[0][0] < 0.03 and fixes[1][0] > fixes[0][0] + 0.06):
            return fixes[0][1], fixes[0][2], True
        return bytes.fromhex(s[4:]), sm, False

    def read(self, tries=12):
        last = None
        for _ in range(tries):
            r = self._read_once()
            if r is not None and all(ok for _, _, ok in r['rows']):
                if last is not None and r['addr'] == last['addr'] and r['count'] == last['count'] \
                        and r['result'] == last['result']:
                    return r
                last = r
            time.sleep(0.08)
        if last is not None:
            return last
        raise HexpadError('hexpad の画面が読めない（和が合わない行がある）')

    # ------------------------------------------------------------ 操作
    def _press(self, *keys, wait=0.25):
        for k in keys:
            if k in ('X', 'Y', 'ZL', 'ZR', 'HOME', 'CAPTURE', 'MINUS'):
                raise HexpadError(f'{k} は使わない')
        self.io.pad.d.press(*keys, ms=80, release_ms=70, wait=True); time.sleep(wait)

    def clear(self):
        self._press('LEFT')

    def push_hex(self, s):
        """入力欄に 16 進の字を入れる。1 字ずつ、入力欄が予定どおりかを確かめる"""
        self.clear()
        want = ''
        for ch in s:
            n = int(ch, 16)
            keys = ['RIGHT'] + [k for bit, k in NIB_KEYS if n & bit]
            for attempt in range(3):
                self._press(*keys)
                r = self.read()
                exp = (want + ch)[-8:].rjust(8, '0')
                if r['input'] == exp and r['count'] == min(len(want) + 1, 8):
                    break
                # 同時押しが割れた: 消して最初から入れ直す
                self.clear()
                for c2 in want:
                    n2 = int(c2, 16)
                    self._press('RIGHT', *[k for bit, k in NIB_KEYS if n2 & bit])
            else:
                raise HexpadError(f'入力欄が {r["input"]}（予定 {exp}）')
            want += ch

    def goto(self, addr):
        addr &= 0xFFFFFFFF
        r = self.read()
        if r['addr'] == addr: return r
        self.push_hex(f'{addr:08X}')
        self._press('UP', wait=0.35)
        r = self.read()
        if r['addr'] != addr or r['result'] != 0xAD:
            raise HexpadError(f'アドレスが {r["addr"]:08X}（予定 {addr:08X}）結果 {r["result"]:02X}')
        return r

    def dump(self, addr, n):
        out = bytearray()
        a = addr
        while len(out) < n:
            r = self.goto(a)
            for ra, b, ok in r['rows']:
                out += b
            a += PAGE
        return bytes(out[:n])

    def write_byte(self, addr, old, new):
        """addr の値が old のときだけ new を書く（hexpad が書く前に確かめ、書いた後に読み直す）"""
        if (addr >> 24) not in (2, 3): raise HexpadError(f'{addr:08X} は RAM ではない')
        r = self.goto(addr)
        if r['rows'][0][1][0] != old:
            raise HexpadError(f'{addr:08X} の今の値は {r["rows"][0][1][0]:02X}（予定 {old:02X}）')
        self.push_hex(f'{old:02X}{new:02X}')
        self._press('DOWN', wait=0.35)
        r = self.read()
        if r['result'] != 0x0A or r['addr'] != addr + 1:
            raise HexpadError(f'書けなかった: 結果 {r["result"]:02X} アドレス {r["addr"]:08X}')
        if self.log: print(f'{addr:08X} {old:02X}->{new:02X}', file=self.log, flush=True)
        r = self.goto(addr)
        if r['rows'][0][1][0] != new: raise HexpadError(f'{addr:08X} を読み直すと {r["rows"][0][1][0]:02X}')

    def write(self, addr, data, old):
        for i, (o, v) in enumerate(zip(old, data)):
            if o != v: self.write_byte(addr + i, o, v)

    def exit(self):
        self._press('PLUS', wait=1.0)


def _nib_keys(n):
    return ['RIGHT'] + [k for bit, k in NIB_KEYS if n & bit]


class FastWriter(Hexpad):
    """v1 で、0 の所（または old の値の所）へ速く書く。1 バイトごとに結果とアドレスだけ確かめ、最後に全体を読み直す"""

    def _tap(self, *keys):
        self.io.pad.d.press(*keys, ms=70, release_ms=60, wait=True); time.sleep(0.03)

    def write_fast(self, addr, data, old=None, progress=None):
        old = bytes(len(data)) if old is None else old
        if (addr >> 24) not in (2, 3) or ((addr + len(data) - 1) >> 24) not in (2, 3):
            raise HexpadError(f'{addr:08X} は RAM ではない')
        self.goto(addr)
        i = 0
        while i < len(data):
            j = i
            while j < len(data) and data[j] == old[j]: j += 1
            if j - i >= 4:              # 変えない所が 4 バイト以上続くなら飛ばす
                if j == len(data): break
                i = j; self.goto(addr + i)
            a = addr + i
            for tries in range(4):
                self._tap('LEFT')
                for ch in f'{old[i]:02X}{data[i]:02X}':
                    self._tap(*_nib_keys(int(ch, 16)))
                self._tap('DOWN'); time.sleep(0.12)
                r = self.read()
                if r['addr'] == a + 1 and r['result'] == 0x0A:
                    break
                if r['result'] == 0xEE and r['addr'] == a:
                    raise HexpadError(f'{a:08X} の今の値が {old[i]:02X} ではない')
                self.goto(a)        # 押し損ね（個数が違う・ページが動いた）: 戻してやり直す
            else:
                raise HexpadError(f'{a:08X} に書けない（結果 {r["result"]:02X}）')
            if self.log: print(f'{a:08X} {old[i]:02X}->{data[i]:02X}', file=self.log, flush=True)
            i += 1
            if progress and i % 50 == 0: progress(i)
        got = self.dump(addr, len(data))
        bad = [j for j in range(len(data)) if got[j] != data[j]]
        for j in bad:                   # 違う値が書けてしまった所は、今の値を確かめて直す
            self.write_byte(addr + j, got[j], data[j])
        if bad:
            got = self.dump(addr, len(data))
        if got != bytes(data):
            raise HexpadError('全体の読み直しが合わない')
        return len(bad)
