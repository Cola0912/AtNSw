"""累積の長時間転送試験（優先順位 6）。512 B／1 KiB を繰り返し送って通信経路の信頼性を測る。

  python frlg_debug_system/tests/device/run_device_soak.py --total 16384 --chunk 512

連続した 4 KiB・16 KiB の安全な領域は取れないので（docs/ewram_free.md）、
同じバッファ（区画 B）を使い回して累積で測る。1 回ごとにハッシュで突き合わせる。
"""
import argparse
import random
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
GAME = ROOT.parent
sys.path[:0] = [str(ROOT / 'tools' / 'installer'), str(GAME / 'scripts'), str(GAME / 'src')]
import box_ace  # noqa: E402
import fastio  # noqa: E402
import modules  # noqa: E402
import open_v2  # noqa: E402
from dump_rom import fnv  # noqa: E402
from hexpad2_io import Hexpad2, Hexpad2Error  # noqa: E402

BUF = modules.AREAS['B'][0]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--total', type=int, default=16384)
    ap.add_argument('--chunk', type=int, default=512)
    ap.add_argument('--slot', type=int, default=fastio.SLOT_MS)
    a = ap.parse_args()
    rnd = random.Random(20261211)
    io = box_ace.Io(note=f'累積 {a.total} バイトの転送試験')
    sent = rounds = retries = fails = 0
    t0 = time.time()
    try:
        io.pad.d.press('B', 'MINUS', ms=1700, release_ms=200, wait=True); time.sleep(2.0)
        h = Hexpad2(io)
        try:
            h.read()
        except Hexpad2Error:
            h = open_v2.quick(io, at=1)
        fastio.ensure(h)
        print(f'{BUF:08X} へ {a.chunk} バイトずつ、合計 {a.total} バイト送る', flush=True)
        while sent < a.total:
            n = min(a.chunk, a.total - sent)
            data = bytes(rnd.randrange(256) for _ in range(n))
            lines = []
            try:
                fastio.send(io, h, BUF, data, slot_ms=a.slot, log=lines.append)
                got = h.hash(BUF, n)
                if got != fnv(data):
                    fails += 1
                    print(f'  {rounds}: ハッシュが合わない（{got:08X}）', flush=True)
            except Exception as e:                       # noqa: BLE001
                fails += 1
                print(f'  {rounds}: 失敗 {e}', flush=True)
                time.sleep(2.0); h.read()
            retries += sum('送り直す' in x for x in lines)
            sent += n
            rounds += 1
            if rounds % 4 == 0 or sent >= a.total:
                el = time.time() - t0
                print(f'  累積 {sent} バイト / {rounds} 回 / 送り直し {retries} / 失敗 {fails} '
                      f'/ {el:.0f} 秒 / 実効 {sent / el:.1f} B/s', flush=True)
        h.exit()
    finally:
        io.close()
    el = time.time() - t0
    print(f'\n累積 {sent} バイト、{rounds} 回、送り直し {retries} 回、失敗 {fails} 回、'
          f'{el:.0f} 秒、実効 {sent / el:.1f} B/s')
    return 1 if fails else 0


if __name__ == '__main__':
    sys.exit(main())
