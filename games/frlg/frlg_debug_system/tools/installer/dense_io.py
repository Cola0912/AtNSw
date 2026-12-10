"""dense（src/ram_writer/dense.s）の画面を読む: 1 画面 2588 バイト（1〜11 行目、1 マス = 4×4 区画 × 4 ビット）。

  v2 が開いている状態で、dense を RAM に置いてコマンド 08 で呼ぶ。区画は 2×2 ドットなので、映像のずれ（dx, dy、GBA のドット単位）を
  中身の分かっている所で測ってから使う（find_offset）。
"""
import sys
import time
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from hexpad2_io import le4, Hexpad2Error  # noqa: E402

ROWS, COLS = 11, 30
ROWB = 240
DATA = ROWS * 236 - 8       # 2588


def _sums(row):
    """(s1, ページの先頭アドレスを足す前の s2)"""
    a = np.frombuffer(row[:236], np.uint8).astype(np.int64)
    c = np.cumsum(a)
    return int(c[-1]) & 0xFFFF, int(c.sum()) & 0xFFFF


class Dense:
    def __init__(self, h, dx=-0.67, dy=-1.33, log=None):
        self.h = h; self.io = h.io; self.log = log; self.ref = h.ref
        from recognition.localize import gba_rect
        f = self.io.src.frame()
        self.rect = gba_rect(f.shape[1])
        self.set_offset(dx, dy)

    def set_offset(self, dx, dy):
        x, y, rw, rh = self.rect
        sx, sy = rw / 240.0, rh / 160.0
        # 区画 (行 r, マス c, by, bx) の真ん中。区画の並び = 行ごとに [マス c][by][bx]
        gx = np.array([8 * c + 2 * bx + 1 + dx for c in range(COLS) for bx in range(4)])          # (120,)
        gy = np.array([8 * (r + 1) + 2 * by + 1 + dy for r in range(ROWS) for by in range(4)])    # (44,)
        o = np.array([-0.35, 0.0, 0.35])
        self.xs = np.clip((x + (gx[:, None] + o[None]) * sx).astype(int), 0, None)   # (120, 3)
        self.ys = np.clip((y + (gy[:, None] + o[None]) * sy).astype(int), 0, None)   # (44, 3)
        self.dx, self.dy = dx, dy

    def nibbles(self, f):
        p = f[self.ys[:, :, None, None], self.xs[None, None, :, :]].astype(np.float32)   # (44, 3, 120, 3, 3)
        p = p.mean(axis=(1, 3))                                                         # (44, 120, 3)
        d = ((p[:, :, None, :] - self.ref[None, None]) ** 2).sum(-1)
        return d.argmin(-1)                                                             # (44, 120)

    def decode(self, f):
        """行ごとのバイト（確かめる値が合った行だけ）と見出しのアドレス（合わなければ None）"""
        n = self.nibbles(f).reshape(ROWS, 4, COLS, 4)          # [r][by][c][bx]
        n = n.transpose(0, 2, 1, 3).reshape(ROWS, COLS * 16)    # 行ごとに [c][by][bx]
        b = (n[:, 0::2] << 4 | n[:, 1::2]).astype(np.uint8)    # (11, 240)
        rows = {}
        for r in range(ROWS):
            row = bytes(b[r])
            s1, s2 = _sums(row)
            if s1 == int.from_bytes(row[236:238], 'little'):
                rows[r] = (row, (int.from_bytes(row[238:240], 'little') - s2) & 0xFFFF)   # 行が言うページの先頭（下 16 ビット）
        addr = None
        if 0 in rows:
            a = int.from_bytes(rows[0][0][:4], 'little')
            if a ^ 0xFFFFFFFF == int.from_bytes(rows[0][0][4:8], 'little') and rows[0][1] == a & 0xFFFF:
                addr = a
        if addr is None:
            return None, {}
        return addr, {r: row for r, (row, lo) in rows.items() if lo == addr & 0xFFFF}

    def page_rows(self, addr, rows):
        """見出しの分かったページの行を、中身のアドレス → バイトにする"""
        out = {}
        for r, row in rows.items():
            if r == 0: out[addr] = row[8:236]
            else: out[addr + 228 + (r - 1) * 236] = row[:236]
        return out

    def find_offset(self, code_addr, start, known, step=0.17):
        """中身の分かっている所を 1 ページ出させ、確かめる値の合う行がいちばん多いずれを探す"""
        h = self.h
        h.goto(code_addr)
        h.push(le4(start) + le4(1) + le4(90) + le4(0))
        h._press(0x08, cmd=True); time.sleep(0.8)
        f = self.io.src.frame()
        best = (-1, 0, 0)
        for dy in np.arange(-2.0, 0.51, step):
            for dx in np.arange(-1.5, 0.51, step):
                self.set_offset(dx, dy)
                addr, rows = self.decode(f)
                score = len(rows) + (2 if addr == start else 0)
                if score > best[0]: best = (score, dx, dy)
        time.sleep(1.5)
        h.read()
        self.set_offset(best[1], best[2])
        return best

    def chunk(self, code_addr, start, pages, fpp=3, got=None):
        got = {} if got is None else got
        end = start + pages * DATA
        h = self.h
        h.goto(code_addr)
        h.push(le4(start) + le4(pages) + le4(fpp) + le4(0))
        h._press(0x08, cmd=True)
        t_end = time.time() + 1.0 + pages * fpp / 59.7 + 2.0
        seen = set()
        while time.time() < t_end:
            f = self.io.src.frame()
            if f is None: continue
            addr, rows = self.decode(f)
            if addr is None or not (start <= addr < end): continue
            seen.add(addr)
            for a, row in self.page_rows(addr, rows).items():
                got.setdefault(a, row)
            if addr + DATA >= end and len(rows) == ROWS: break
        time.sleep(0.3)
        r = h.read()
        if r['result'] != 0xCA or r['value'] != end:
            raise Hexpad2Error(f'dense から戻らない（結果 {r["result"]:02X} 値 {r["value"]:08X}）')
        return got, len(seen)
