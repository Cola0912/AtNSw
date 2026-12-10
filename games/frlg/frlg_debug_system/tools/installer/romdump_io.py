"""romdump（src/ram_writer/romdump.s）で、メモリ（ROM を含む）を画面経由で速く読み出す。

  v2 が開いている状態で使う。romdump は RAM だけに置く（既定は SB2+0xB20 = v1 の前半の場所。セーブしないこと）。
  1 画面 = 551 バイト（19 行 × 29 バイト + 行の和）。0 行目 = アドレス 4 バイト・ページ番号・和。
  ページは romdump が自分でめくる。こちらはカメラの画像を撮り続けて、和の合う行だけを集める。
"""
import json
import sys
import time
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE)); sys.path.insert(0, str(HERE.parents[1] / 'tests' / 'harness'))
import hexpad2_io  # noqa: E402
from hexpad2_io import le4, Hexpad2Error  # noqa: E402

ROOT = HERE.parents[1]
PAGE = 551
ROW = 29


def build(profile='switch_jp_fr'):
    import run_harness3
    p = json.load(open(ROOT / 'profiles' / profile / 'profile.json', encoding='utf-8'))
    syms = {'ReadKeys': int(p['rom']['ReadKeys']['addr'], 16), 'gMain': int(p['gMain']['addr'], 16),
            'BG0_MAP': 0x0600F800, 'CHAR_C': 0x060091E0,
            'PLTT_U': int(p['ewram']['PLTT_U']['addr'], 16), 'PLTT_F': int(p['ewram']['PLTT_F']['addr'], 16)}
    return run_harness3.build_romdump(syms, profile).read_bytes()


class RomDump:
    def __init__(self, h, log=None):
        self.h = h; self.io = h.io; self.log = log
        from recognition.localize import gba_rect
        f = self.io.src.frame()
        x, y, rw, rh = gba_rect(f.shape[1])
        sx, sy = rw / 240.0, rh / 160.0
        # 半マスの真ん中（映像は GBA のマス目より 2/3 ドット左・4/3 ドット上にずれている: hexpad_io の SHIFT_X・TOP0）
        cx = np.array([8 * c + (2 if k == 0 else 6) - 0.67 for c in range(30) for k in (0, 1)])
        cy = np.array([8 * r + 4 - 1.33 for r in range(20)])
        cy[0] += 1.0                                              # 0 行目は上が欠けているので下寄り
        off = np.array([-1, 0, 1])
        self.ys = (y + (cy[:, None] + off[None] * 0.8) * sy).astype(int)     # (20, 3)
        self.xs = (x + (cx[:, None] + off[None] * 0.6) * sx).astype(int)     # (60, 3)
        self.ref = h.ref

    def halves(self, f):
        p = f[self.ys[:, :, None, None], self.xs[None, None, :, :]].astype(np.float32)   # (20, 3, 60, 3, 3)
        return p.mean(axis=(1, 3))                                                       # (20, 60, 3)

    def decode(self, f):
        p = self.halves(f)
        d = ((p[:, :, None, :] - self.ref[None, None]) ** 2).sum(-1)
        nib = d.argmin(-1)                                  # (20, 60)
        b = (nib[:, 0::2] << 4 | nib[:, 1::2]).astype(np.uint8)   # (20, 30)
        head = bytes(b[0, :6])
        if (sum(head[:5]) & 0xFF) != head[5]:
            return None, {}
        addr = int.from_bytes(head[:4], 'big')
        rows = {}
        for r in range(1, 20):
            row = bytes(b[r, :29])
            if (sum(row) & 0xFF) == b[r, 29]:
                rows[addr + (r - 1) * ROW] = row
        return (addr, head[4]), rows

    def chunk(self, code_addr, start, pages, fpp=4, got=None):
        """romdump を 1 回呼んで pages ページ流し、和の合う行を集める（got: 行アドレス → 29 バイト）"""
        got = {} if got is None else got
        end = start + pages * PAGE
        h = self.h
        h.goto(code_addr)
        h.push(le4(start) + le4(pages) + le4(fpp) + le4(0))
        h._press(0x08, cmd=True)
        t_end = time.time() + 1.0 + pages * fpp / 59.7 + 2.0
        seen = set(); last = None
        while time.time() < t_end:
            f = self.io.src.frame()
            if f is None: continue
            key, rows = self.decode(f)
            if key is None or not (start <= key[0] < end): continue
            seen.add(key)
            for a, row in rows.items():
                if a not in got: got[a] = row
            if key[0] + PAGE >= end and all(key[0] + i * ROW in got for i in range(19)):
                break
        time.sleep(0.3)
        r = h.read()
        if r['result'] != 0xCA:
            raise Hexpad2Error(f'romdump から戻らない（結果 {r["result"]:02X}）')
        if r['value'] != end:
            raise Hexpad2Error(f'romdump の戻り値 {r["value"]:08X}（{end:08X} のはず）')
        return got, len(seen)

    def read(self, code_addr, start, n, fpp=4, pages_per_call=200, progress=None):
        """start から n バイトを読む。足りない行は、その行を含むページだけを読み直す"""
        got = {}
        a = start
        while a < start + n:
            pages = min(pages_per_call, -(-(start + n - a) // PAGE))
            self.chunk(code_addr, a, pages, fpp, got)
            a += pages * PAGE
            if progress: progress(a - start, len(got) * ROW)
        for _ in range(5):
            miss = [ra for ra in range(start, start + n, ROW) if ra not in got]
            if not miss: break
            if self.log: print(f'足りない行 {len(miss)}', file=self.log, flush=True)
            done_pages = set()
            for ra in miss:
                ps = start + (ra - start) // PAGE * PAGE
                if ps in done_pages: continue
                done_pages.add(ps)
                self.chunk(code_addr, ps, 1, max(fpp, 6), got)
        miss = [ra for ra in range(start, start + n, ROW) if ra not in got]
        if miss:
            raise Hexpad2Error(f'読めない行が残った: {len(miss)} 行（最初 {miss[0]:08X}）')
        return b''.join(got[ra] for ra in range(start, start + n, ROW))[:n]
