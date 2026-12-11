"""空いていそうな RAM に目印を書き、ゲームをひととおり触ったあとで残っているかを見る。

  python frlg_debug_system/tools/analysis/probe_free_ram.py mark    # v2 が開いている状態で目印を書く
  python frlg_debug_system/tools/analysis/probe_free_ram.py check   # v2 が開いている状態で読み直す

目印は 1 か所につき 3 つ（先頭・中ほど・終わり）。常駐コードを置く場所を決めるために使う。
"""
import sys
import time
from pathlib import Path

GAME = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(GAME / 'scripts')); sys.path.insert(0, str(GAME / 'src'))
sys.path.insert(0, str(GAME / 'frlg_debug_system/tools/installer'))
import box_ace  # noqa: E402
import hexpad2_io  # noqa: E402

WINDOWS = [0x03004864, 0x03004924, 0x0203A180, 0x0203A300, 0x02037B60]
OFFSETS = (0, 0x60, 0xB8)


def mark(h):
    for n, w in enumerate(WINDOWS):
        for k, off in enumerate(OFFSETS):
            a = w + off
            m = b'DBG' + bytes([0x30 + n]) + b'MK' + bytes([0x30 + k]) + b'\x00'
            cur = h.dump(a, 8)
            if cur == m: continue
            if cur != bytes(8):
                print(f'{a:08X} が 0 でない: {cur.hex()} → とばす'); continue
            h.write(a, m, old=cur)
        print(f'{w:08X} に目印', flush=True)


def check(h):
    for n, w in enumerate(WINDOWS):
        got = [h.dump(w + off, 8) for off in OFFSETS]
        ok = all(g[:3] == b'DBG' and g[3] == 0x30 + n for g in got)
        print(f'{w:08X} {"残った" if ok else "消えた"}  ' + ' | '.join(g.hex(" ") for g in got))


if __name__ == '__main__':
    what = sys.argv[1] if len(sys.argv) > 1 else 'check'
    io = box_ace.Io()
    try:
        h = hexpad2_io.Hexpad2(io)
        h.read()
        (mark if what == 'mark' else check)(h)
    finally:
        io.close()
