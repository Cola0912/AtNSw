"""dense で、メモリ（ROM を含む）を画面経由で読み出す（v2 が開いていて、dense が RAM に置いてあること）。

  python frlg_debug_system/tools/installer/dump_dense.py <dense のアドレス> <始め> <長さ> <出力>
行ごとに集め、足りない行のページだけを読み直し、最後に 1 MB ごと（短ければ全体）を v2 のハッシュ（実機で計算）と比べる。
"""
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
GAME = HERE.parents[2]
sys.path.insert(0, str(HERE)); sys.path.insert(0, str(GAME / 'scripts')); sys.path.insert(0, str(GAME / 'src'))
import box_ace  # noqa: E402
import dense_io  # noqa: E402
import hexpad2_io  # noqa: E402
from dump_rom import fnv  # noqa: E402

P = dense_io.DATA


def row_addrs(ps):
    return [ps] + [ps + 228 + i * 236 for i in range(dense_io.ROWS - 1)]


def dump(d, code, start, n, fpp=2, per_call=300, passes=8, log=None):
    """範囲を流して和の合う行を集める。足りないページがあれば、そのページを含む範囲（近いもの同士はまとめる）を流し直す"""
    pages = -(-n // P)
    got = {}
    t0 = time.time()
    for ps_i in range(passes):
        miss = [q for q in range(pages) if any(a not in got for a in row_addrs(start + q * P))]
        if not miss: break
        runs = []                                   # 近い（20 ページ以内）足りないページをまとめる
        for q in miss:
            if runs and q - runs[-1][1] <= 20 and q - runs[-1][0] < per_call: runs[-1][1] = q
            else: runs.append([q, q])
        print(f'{ps_i + 1} 回目: 足りないページ {len(miss)} / {pages}（{len(runs)} か所）  {time.time() - t0:.0f} 秒', flush=True)
        for a_, b_ in runs:
            for tries in range(3):
                try:
                    d.chunk(code, start + a_ * P, b_ - a_ + 1, fpp, got); break
                except hexpad2_io.Hexpad2Error as e:
                    print(f'{start + a_ * P:08X} やり直し: {e}', file=log, flush=True); time.sleep(1)
    out = bytearray()
    for q in range(pages):
        for a in row_addrs(start + q * P):
            out += got.get(a, bytes([0xEE]) * (228 if a == start + q * P else 236))
    return bytes(out[:n])


def main():
    code, start, n = (int(x, 0) for x in sys.argv[1:4])
    out = Path(sys.argv[4])
    log = open(GAME / 'logs/frlg_debug_system/dump_rom.txt', 'a', encoding='utf-8')
    io = box_ace.Io(); h = hexpad2_io.Hexpad2(io, log=log); d = dense_io.Dense(h, log=log)
    try:
        data = dump(d, code, start, n, log=log)
        out.parent.mkdir(parents=True, exist_ok=True); out.write_bytes(data)
        bad = []
        step = min(n, 0x100000)
        for i in range(0, n, step):
            seg = data[i:i + step]; v = h.hash(start + i, len(seg)); ok = v == fnv(seg)
            print(f'{start + i:08X} ハッシュ {v:08X} {"一致" if ok else "不一致"}', flush=True)
            print(f'{start + i:08X} ハッシュ {v:08X} {"一致" if ok else "不一致"}', file=log, flush=True)
            if not ok: bad.append(start + i)
        print('完了' if not bad else f'ハッシュが合わない: {[hex(b) for b in bad]}', flush=True)
    finally:
        io.close()


if __name__ == '__main__':
    main()
