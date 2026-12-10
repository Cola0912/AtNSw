"""dense（src/ram_writer/dense.s）の画面を読む: 1 画面 4476 バイト（0〜18 行目、1 マス = 4×4 区画 × 4 ビット）。

  v2 が開いている状態で、dense を RAM に置いてコマンド 08 で呼ぶ。区画は 2×2 ドットなので、映像の中の位置と 1 ドットの大きさを
  中身の分かっている所で測ってから使う（find_geom）。
"""
import json
import sys
import time
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from hexpad2_io import le4, Hexpad2Error  # noqa: E402

ROWS, COLS = 19, 30
ROWB = 240
DATA = ROWS * 236 - 8       # 4476


def page_of_row(row):
    """行の確かめる値から逆算した、その行のページの先頭アドレス（32 ビット）。
    s1 = 上 16 ビット + 和、s2 = アドレス + Σ(上 16 ビット + 途中までの和)"""
    c = np.cumsum(np.frombuffer(row[:236], np.uint8).astype(np.int64))
    s1 = int.from_bytes(row[236:238], 'little'); s2 = int.from_bytes(row[238:240], 'little')
    hi = (s1 - int(c[-1])) & 0xFFFF
    lo = (s2 - 236 * hi - int(c.sum())) & 0xFFFF
    return hi << 16 | lo


GEOM = Path(__file__).resolve().parents[3] / 'data/research/ace/dense_geom.json'


class Dense:
    """映像の中の GBA 画面の位置と 1 ドットの大きさ（X0, Y0, SX, SY: 映像の画素）は、find_geom で測って GEOM に残す。
    2026-12-11 実機（1080p）: gba_rect の枠より 横 +1・縦 +8、1 ドット = 6.484 × 6.435（枠からの 6.5 より少し小さい）"""

    def __init__(self, h, log=None):
        self.h = h; self.io = h.io; self.log = log; self.ref = h.ref
        from recognition.localize import gba_rect
        f = self.io.src.frame()
        x, y, rw, rh = gba_rect(f.shape[1])
        g = json.load(open(GEOM)) if GEOM.exists() else {'X0': x + 1, 'Y0': y + 8, 'SX': 6.48375, 'SY': 6.435}
        self.set_geom(g['X0'], g['Y0'], g['SX'], g['SY'])

    def set_geom(self, X0, Y0, SX, SY):
        gx = np.array([8 * c + 2 * bx + 1 for c in range(COLS) for bx in range(4)], float)          # (120,)
        gy = np.array([8 * r + 2 * by + 1 for r in range(ROWS) for by in range(4)], float)          # (76,)
        o = np.array([-1, 0, 1])                                                                    # 区画（13 画素）の真ん中 3 画素（±2 だと右の端で隣の色が混ざった）
        self.xs = np.clip((X0 + gx * SX).astype(int)[:, None] + o[None], 0, None)    # (120, 3)
        self.ys = np.clip((Y0 + gy * SY).astype(int)[:, None] + o[None], 0, None)    # (76, 3)
        self.geom = {'X0': float(X0), 'Y0': float(Y0), 'SX': float(SX), 'SY': float(SY)}

    def nibbles(self, f, margin=False):
        p = f[self.ys[:, :, None, None], self.xs[None, None, :, :]].astype(np.float32)   # (76, 3, 120, 3, 3)
        p = p.mean(axis=(1, 3))                                                         # (76, 120, 3)
        d = ((p[:, :, None, :] - self.ref[None, None]) ** 2).sum(-1)
        if margin:
            s = np.sqrt(np.sort(d, -1))
            return d.argmin(-1), s[..., 1] - s[..., 0]                                  # 2 番目に近い色との差
        return d.argmin(-1)                                                             # (76, 120)

    def decode(self, f):
        """行ごとのバイト（確かめる値が合った行だけ）と見出しのアドレス（合わなければ None）"""
        n = self.nibbles(f).reshape(ROWS, 4, COLS, 4)          # [r][by][c][bx]
        n = n.transpose(0, 2, 1, 3).reshape(ROWS, COLS * 16)    # 行ごとに [c][by][bx]
        b = (n[:, 0::2] << 4 | n[:, 1::2]).astype(np.uint8)    # (11, 240)
        row0 = bytes(b[0])
        addr = int.from_bytes(row0[:4], 'little')
        if addr ^ 0xFFFFFFFF != int.from_bytes(row0[4:8], 'little') or page_of_row(row0) != addr:
            return None, {}
        rows = {}
        for r in range(ROWS):
            row = bytes(b[r])
            if page_of_row(row) == addr:          # 行の確かめる値が、見出しのページと 32 ビットとも合う行だけ
                rows[r] = row
        return addr, rows

    def page_rows(self, addr, rows):
        """見出しの分かったページの行を、中身のアドレス → バイトにする"""
        out = {}
        for r, row in rows.items():
            if r == 0: out[addr] = row[8:236]
            else: out[addr + 228 + (r - 1) * 236] = row[:236]
        return out

    @staticmethod
    def expected(addr, data):
        """中身 data（4476 バイト）のページを出したときの区画の 4 ビット (76, 120)"""
        exp = np.zeros((ROWS * 4, COLS * 4), int)
        for r in range(ROWS):
            body = (addr.to_bytes(4, 'little') + (addr ^ 0xFFFFFFFF).to_bytes(4, 'little') + data[:228]) if r == 0                 else data[228 + (r - 1) * 236:228 + r * 236]
            c = np.cumsum(np.frombuffer(body, np.uint8).astype(np.int64))
            hi = addr >> 16
            row = body + ((hi + int(c[-1])) & 0xFFFF).to_bytes(2, 'little')                 + ((addr + 236 * hi + int(c.sum())) & 0xFFFF).to_bytes(2, 'little')
            for col in range(COLS):
                for by in range(4):
                    b0, b1 = row[col * 8 + by * 2], row[col * 8 + by * 2 + 1]
                    exp[r * 4 + by, col * 4:col * 4 + 4] = [b0 >> 4, b0 & 15, b1 >> 4, b1 & 15]
        return exp

    def find_geom(self, code_addr, start, known):
        """中身の分かっている所（known, 4476 バイト）を 1 ページ出させ、読み違いがいちばん少ない位置と大きさを探して GEOM に残す"""
        h = self.h
        h.goto(code_addr)
        h.push(le4(start) + le4(1) + le4(90) + le4(0))
        h._press(0x08, cmd=True); time.sleep(0.8)
        f = self.io.src.frame()
        exp = self.expected(start, known)
        g0 = dict(self.geom); best = None
        for SX in np.linspace(g0['SX'] * 0.995, g0['SX'] * 1.005, 5):
            for SY in np.linspace(g0['SY'] * 0.995, g0['SY'] * 1.005, 5):
                for dX in range(-4, 5):
                    for dY in range(-4, 5):
                        self.set_geom(g0['X0'] + dX / 2, g0['Y0'] + dY / 2, SX, SY)
                        n, margin = self.nibbles(f, margin=True)
                        e = (float((n != exp).mean()), int((margin < 40).sum()))   # 読み違い、次に色があいまいな区画の数
                        if best is None or e < best[0]: best = (e, dict(self.geom))
        self.set_geom(**best[1])
        GEOM.parent.mkdir(parents=True, exist_ok=True)
        json.dump(dict(best[1], err=best[0][0], ambiguous=best[0][1]), open(GEOM, 'w'))
        time.sleep(1.0)
        h.read()
        return best

    def chunk(self, code_addr, start, pages, fpp=3, got=None):
        got = {} if got is None else got
        end = start + pages * DATA
        h = self.h
        h.goto(code_addr)
        h.push(le4(start) + le4(pages) + le4(fpp) + le4(0))
        h._press(0x08, cmd=True)
        t0 = time.time()
        t_quiet = t0 + 1.0 + pages * (fpp + 1.5) / 59.7      # この後は v2 の画面に戻ったかも見る
        t_end = t0 + 15.0 + pages * (fpp + 4) / 59.7
        seen = set(); r = None
        while time.time() < t_end:
            f = self.io.src.frame()
            if f is None: continue
            addr, rows = self.decode(f)
            if addr is not None and start <= addr < end:
                seen.add(addr)
                for a, row in self.page_rows(addr, rows).items():
                    got.setdefault(a, row)
                continue
            if time.time() > t_quiet:
                r = h._read_once()                           # dense の画面でなければ、v2 に戻ったかを見る
                if r and r['ok'] and r['result'] == 0xCA: break
                r = None
        if r is None:
            r = h.read()
        if r['result'] != 0xCA or r['value'] != end:
            raise Hexpad2Error(f'dense から戻らない（結果 {r["result"]:02X} 値 {r["value"]:08X}）')
        return got, len(seen)
