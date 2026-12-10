"""実機の ROM を画面経由で読み出す（v2 が開いていて、romdump が RAM に置いてあること）。

  python frlg_debug_system/tools/installer/dump_rom.py <romdump のアドレス> [始め] [長さ] [出力]
既定: 0x08000000 から 8 MB を data/research/rom/switch_jp_fr.gba へ（ゲーム由来なので git に入れない）。
途中までの結果は .part に残り、やり直すとそこから続ける。最後に 1 MB ごとに v2 のハッシュ（実機で計算）と比べる。
"""
import pickle
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
GAME = HERE.parents[2]
sys.path.insert(0, str(HERE)); sys.path.insert(0, str(GAME / 'scripts')); sys.path.insert(0, str(GAME / 'src'))
import box_ace  # noqa: E402
import hexpad2_io  # noqa: E402
import romdump_io  # noqa: E402


def fnv(b):
    h = 0x811C9DC5
    for x in b:
        h = ((h ^ x) * 0x01000193) & 0xFFFFFFFF
    return h


def main():
    code = int(sys.argv[1], 0)
    start = int(sys.argv[2], 0) if len(sys.argv) > 2 else 0x08000000
    n = int(sys.argv[3], 0) if len(sys.argv) > 3 else 0x800000
    out = Path(sys.argv[4]) if len(sys.argv) > 4 else GAME / 'data/research/rom/switch_jp_fr.gba'
    out.parent.mkdir(parents=True, exist_ok=True)
    part = out.with_suffix('.part')
    got = pickle.load(open(part, 'rb')) if part.exists() else {}
    log = open(GAME / 'logs/frlg_debug_system/dump_rom.txt', 'a', encoding='utf-8')
    io = box_ace.Io(); h = hexpad2_io.Hexpad2(io, log=log); rd = romdump_io.RomDump(h, log=log)
    P = romdump_io.PAGE; R = romdump_io.ROW
    t0 = time.time()
    try:
        pages_total = -(-n // P)
        p = 0
        while p < pages_total:
            ps = start + p * P
            if all(ps + i * R in got for i in range(19)):
                p += 1; continue
            k = 1                                   # 足りないページから続けて最大 400 ページ
            while p + k < pages_total and k < 400:
                k += 1
            for tries in range(3):
                try:
                    rd.chunk(code, ps, k, 3, got); break
                except hexpad2_io.Hexpad2Error as e:
                    print(f'{ps:08X} やり直し: {e}', file=log, flush=True); time.sleep(1)
            p += k
            pickle.dump(got, open(part, 'wb'))
            msg = f'{(p * P) / n * 100:5.1f}% 行 {len(got)} / {pages_total * 19}  {time.time() - t0:.0f} 秒'
            print(msg, flush=True); print(msg, file=log, flush=True)
        # 足りない行を読み直す
        for _ in range(5):
            miss_pages = sorted({start + (ra - start) // P * P for ra in range(start, start + n, R) if ra not in got})
            if not miss_pages: break
            print(f'足りないページ {len(miss_pages)}', flush=True)
            for ps in miss_pages:
                try: rd.chunk(code, ps, 1, 6, got)
                except hexpad2_io.Hexpad2Error as e: print(f'{ps:08X}: {e}', file=log, flush=True)
            pickle.dump(got, open(part, 'wb'))
        data = b''.join(got.get(ra, b'\xEE' * R) for ra in range(start, start + n, R))[:n]
        out.write_bytes(data)
        # 1 MB ごとにハッシュで確かめる
        MB = 0x100000
        bad = []
        for i in range(0, n, MB):
            seg = data[i:i + MB]
            v = h.hash(start + i, len(seg))
            ok = v == fnv(seg)
            print(f'{start + i:08X} ハッシュ {v:08X} {"一致" if ok else "不一致"}', flush=True)
            print(f'{start + i:08X} ハッシュ {v:08X} {"一致" if ok else "不一致"}', file=log, flush=True)
            if not ok: bad.append(start + i)
        print('完了' if not bad else f'ハッシュが合わない MB: {[hex(b) for b in bad]}', flush=True)
    finally:
        io.close()


if __name__ == '__main__':
    main()
