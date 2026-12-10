"""hexpad v2（src/ram_writer/hexpad2.s）を、画面の色のマスを読みながら操作する。

画面（GBA の 8 ドットのマス = 3 倍画像の 24 ドット、30×20 マス。1 マス = 4 ビットを 16 色で表す）:
  0 行目: アドレス(0-7) / 入力の個数(9-10) / 結果(12-13) / 値(15-22)
  1 行目: 入力欄 0〜11 バイト(0-23)、2 行目: 入力欄 12〜15 バイト(0-7)
  3〜19 行目: 行アドレスの下 4 けた(0-3) / 12 バイト(4-27) / 12 バイトの和(28-29)（1 画面 204 バイト）
色: 0 白, 1 黒, 2 赤, 3 緑, 4 青, 5 黄, 6 水色, 7 赤紫, 8 灰, 9 暗い赤, A 暗い緑, B 暗い青, C 橙, D 紫, E 黄緑, F 空色
入力: 1 回の押下で 1 バイト。バイト = 方向(↑0 ↗1 →2 ↘3 ↓4 ↙5 ←6 ↖7) | A<<3 | B<<4 | R<<5 | L<<6 | SELECT<<7、
      START も押せばコマンド。色の見本（カメラを通した色）は calibrate() で data/research/ace/hexpad2_colors.json に作る。
"""
import json
import sys
import time
from pathlib import Path

import numpy as np

GAME = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(GAME / 'scripts')); sys.path.insert(0, str(GAME / 'src'))
CAL = GAME / 'data/research/ace/hexpad2_colors.json'
CELL = 24
SHIFT_X = 2          # 映像は GBA のマス目より 2 ドット左にずれている（v1 と同じ）
PAGE = 204
# 色の表 14 の 1〜15 番（BGR555）と 0（白）。カメラの見本が無いときの目安（B, G, R）
_PAL = [0x7FFF, 0x0000, 0x001F, 0x03E0, 0x7C00, 0x03FF, 0x7FE0, 0x7C1F,
        0x4210, 0x0010, 0x0200, 0x4000, 0x021F, 0x7C10, 0x03F0, 0x7E00]
NOMINAL = np.array([[((c >> 10) & 31) * 8.2, ((c >> 5) & 31) * 8.2, (c & 31) * 8.2] for c in _PAL], np.float32)
DIRS = {0: ('UP',), 1: ('UP', 'RIGHT'), 2: ('RIGHT',), 3: ('DOWN', 'RIGHT'),
        4: ('DOWN',), 5: ('DOWN', 'LEFT'), 6: ('LEFT',), 7: ('UP', 'LEFT')}
RESULTS = {0x00: 'なし', 0xAD: 'アドレス', 0x0A: '書いた', 0x4A: 'ハッシュ', 0xCA: '呼んだ', 0xC0: '写した',
           0xE0: '十字キーが変', 0xBF: '入力欄がいっぱい', 0xEC: '個数が違う', 0xEA: '書けない場所',
           0xEE: '変更前が違う', 0xEF: '読み直しが違う', 0xEB: '知らないコマンド'}


class Hexpad2Error(RuntimeError):
    pass


def keys_for(b, cmd=False):
    k = list(DIRS[b & 7])
    for bit, name in ((3, 'A'), (4, 'B'), (5, 'R'), (6, 'L'), (7, 'MINUS')):
        if b >> bit & 1: k.append(name)
    if cmd: k.append('PLUS')
    return k


def le4(v):
    return list((v & 0xFFFFFFFF).to_bytes(4, 'little'))


class Hexpad2:
    def __init__(self, io, log=None):
        self.io = io
        self.log = log
        self.ref = np.array(json.load(open(CAL))['bgr'], np.float32) if CAL.exists() else NOMINAL.copy()

    # ------------------------------------------------------------ 画面
    def patches(self):
        """30×20 マスの真ん中 12×12 ドットの色の平均（B, G, R）"""
        im = self.io.big()
        im = np.pad(im, ((0, 0), (SHIFT_X, 0), (0, 0)), mode='edge')[:, :720].astype(np.float32)
        g = im[:480].reshape(20, CELL, 30, CELL, 3)[:, 6:18, :, 6:18, :]
        return g.mean(axis=(1, 3))       # (20, 30, 3)

    def classify(self, p):
        d = ((p[:, :, None, :] - self.ref[None, None]) ** 2).sum(-1)    # (20, 30, 16)
        o = np.sort(d, axis=-1)
        nib = d.argmin(-1)
        margin = np.sqrt(o[..., 1]) - np.sqrt(o[..., 0])                 # 2 番目に近い色との差
        return nib, margin

    def _read_once(self):
        nib, margin = self.classify(self.patches())
        hx = lambda r, a, b: ''.join('0123456789ABCDEF'[x] for x in nib[r, a:b])
        try:
            addr = int(hx(0, 0, 8), 16); cnt = int(hx(0, 9, 11), 16)
            res = int(hx(0, 12, 14), 16); val = int(hx(0, 15, 23), 16)
            buf = bytes.fromhex(hx(1, 0, 24) + hx(2, 0, 8))
        except ValueError:
            return None
        rows, ok_all = [], True
        for r in range(3, 20):
            ra = addr + (r - 3) * 12
            b = bytes.fromhex(hx(r, 4, 28))
            ok = int(hx(r, 0, 4), 16) == ra & 0xFFFF and (sum(b) & 0xFF) == int(hx(r, 28, 30), 16)
            ok_all &= ok
            rows.append((ra, b, ok))
        return {'addr': addr, 'count': cnt, 'result': res, 'value': val, 'buf': buf[:cnt], 'rows': rows,
                'ok': ok_all, 'worst': float(margin.min())}

    def read(self, tries=10, need_rows=True):
        last = None
        for _ in range(tries):
            r = self._read_once()
            if r and (r['ok'] or not need_rows):
                return r
            last = r; time.sleep(0.08)
        raise Hexpad2Error(f'v2 の画面が読めない（{"行の和が合わない" if last else "0 行目が読めない"}）')

    # ------------------------------------------------------------ 入力
    def _press(self, b, cmd=False):
        self.io.pad.d.press(*keys_for(b, cmd), ms=90, release_ms=80, wait=True)

    def cmd(self, c, wait=0.15):
        self._press(c, cmd=True); time.sleep(wait)
        return self.read()

    def clear(self):
        for _ in range(4):
            r = self.cmd(0x01)
            if r['count'] == 0 and r['result'] == 0: return r
        raise Hexpad2Error('入力欄が消えない')

    def push(self, data):
        """入力欄に data を入れる（最初に消す）。入った中身を読んで確かめる"""
        data = bytes(data)
        if len(data) > 16: raise Hexpad2Error('入力欄は 16 バイトまで')
        for _ in range(4):
            self.clear()
            for b in data:
                self._press(b); time.sleep(0.02)
            time.sleep(0.1)
            r = self.read()
            if r['count'] == len(data) and r['buf'] == data and r['result'] == 0:
                return r
            if self.log: print(f'入力のやり直し: {r["count"]} {r["buf"].hex()} 結果 {r["result"]:02X}', file=self.log, flush=True)
        raise Hexpad2Error(f'入力欄に入らない: {data.hex()}')

    def run(self, c, data, expect, timeout=1.0):
        self.push(data)
        r = self.cmd(c)
        t_end = time.time() + timeout       # 時間のかかるコマンド（大きなハッシュ・呼ぶ）は、結果が出るまで待つ
        while r['result'] == 0 and expect != 0 and time.time() < t_end:
            time.sleep(0.2); r = self.read()
        if r['result'] != expect:
            raise Hexpad2Error(f'コマンド {c:02X}: 結果 {r["result"]:02X}（{RESULTS.get(r["result"], "?")}）')
        return r

    # ------------------------------------------------------------ 操作
    def goto(self, addr):
        r = self.run(0x02, le4(addr), 0xAD)
        if r['addr'] != addr: raise Hexpad2Error(f'アドレスが {r["addr"]:08X}（{addr:08X} のはず）')
        return r

    def page(self, addr):
        r = self.goto(addr)
        return b''.join(b for _, b, _ in r['rows'])

    def dump(self, addr, n):
        out = bytearray()
        r = self.goto(addr)
        while True:
            out += b''.join(b for _, b, _ in r['rows'])
            if len(out) >= n: return bytes(out[:n])
            r = self.cmd(0x03)
            if r['addr'] != addr + len(out): raise Hexpad2Error('次のページへ進まない')

    def write(self, addr, data, old):
        """変更前を確かめて書く（コマンド 06、8 バイトずつ）"""
        data, old = bytes(data), bytes(old)
        self.goto(addr)
        for i in range(0, len(data), 8):
            pairs = [x for j in range(i, min(i + 8, len(data))) for x in (old[j], data[j])]
            r = self.run(0x06, pairs, 0x0A)
            if r['addr'] != addr + i + len(pairs) // 2: raise Hexpad2Error('書いた後のアドレスが違う')
            if self.log: print(f'{addr + i:08X} {old[i:i + 8].hex()} -> {data[i:i + 8].hex()}', file=self.log, flush=True)
        return self.dump(addr, len(data)) == data

    def write_zero(self, addr, data):
        """0 の所に書く（コマンド 05、16 バイトずつ）"""
        data = bytes(data)
        self.goto(addr)
        for i in range(0, len(data), 16):
            r = self.run(0x05, data[i:i + 16], 0x0A)
            if r['addr'] != addr + i + len(data[i:i + 16]): raise Hexpad2Error('書いた後のアドレスが違う')
            if self.log: print(f'{addr + i:08X} 0 -> {data[i:i + 16].hex()}', file=self.log, flush=True)
        return self.dump(addr, len(data)) == data

    def hash(self, addr, n):
        self.goto(addr)
        return self.run(0x07, le4(n), 0x4A, timeout=2.0 + n / 0x40000)['value']

    def call(self, addr, r0=0, r1=0, r2=0, r3=0):
        self.goto(addr)
        return self.run(0x08, le4(r0) + le4(r1) + le4(r2) + le4(r3), 0xCA)['value']

    def copy(self, dst, src, n):
        self.goto(dst)
        return self.run(0x09, le4(src) + le4(n), 0xC0)

    def exit(self):
        self._press(0x00, cmd=True)

    # ------------------------------------------------------------ 色の見本
    def calibrate(self, addr, known):
        """中身の分かっている所（known）を 1 画面出して、16 色それぞれのカメラでの色を測る"""
        self.ref = NOMINAL.copy()
        # 色がまだ読めないので、確かめずに押す（消す → アドレスの 4 バイト → コマンド 02）
        self._press(0x01, cmd=True); time.sleep(0.1)
        for b in le4(addr):
            self._press(b); time.sleep(0.02)
        self._press(0x02, cmd=True); time.sleep(0.4)
        p = self.patches()
        sums = np.zeros((16, 3)); cnt = np.zeros(16)
        def add(rr, c, v):
            sums[v] += p[rr, c]; cnt[v] += 1
        for k in range(8): add(0, k, addr >> (28 - 4 * k) & 15)
        for row in range(17):
            ra = addr + row * 12
            for k in range(4): add(3 + row, k, ra >> (12 - 4 * k) & 15)
            seg = known[row * 12:row * 12 + 12]
            for j, b in enumerate(seg):
                add(3 + row, 4 + 2 * j, b >> 4); add(3 + row, 5 + 2 * j, b & 15)
            s = sum(seg) & 0xFF
            add(3 + row, 28, s >> 4); add(3 + row, 29, s & 15)
        if (cnt == 0).any(): raise Hexpad2Error(f'出てこない色がある: {[i for i in range(16) if cnt[i] == 0]}')
        self.ref = (sums / cnt[:, None]).astype(np.float32)
        CAL.parent.mkdir(parents=True, exist_ok=True)
        json.dump({'bgr': self.ref.tolist(), 'count': cnt.tolist()}, open(CAL, 'w'))
        return self.ref, cnt
