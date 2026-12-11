"""EWRAM の空きを調べる（Phase 8-4「使用可能な RAM 領域の特定」）。

  python frlg_debug_system/tools/analysis/probe_ewram.py --start 0x0203A980 --end 0x02040000

GBA 側で決まった並びを書き込む小さなモジュール（fill）を fastboot で送って実行し、
1 KiB ごとのハッシュを取る。そのあとゲームを動かして（歩く・メニュー・パソコン）、
もう一度ハッシュを取り、変わらなかった所を「ゲームが使っていない」と判断する。
0 で埋まっているかどうかでは判断しない。
"""
import argparse
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
GAME = ROOT.parent
sys.path[:0] = [str(ROOT / 'tools' / 'installer'), str(GAME / 'scripts'), str(GAME / 'src'),
                str(ROOT / 'tests' / 'harness')]
import box_ace  # noqa: E402
import fastio  # noqa: E402
from dump_rom import fnv  # noqa: E402
from hexpad2_io import Hexpad2  # noqa: E402

AS = ROOT.parents[2] / 'external/toolchains/armgnu/bin/arm-none-eabi-as.exe'
LD = ROOT.parents[2] / 'external/toolchains/armgnu/bin/arm-none-eabi-ld.exe'
OC = ROOT.parents[2] / 'external/toolchains/armgnu/bin/arm-none-eabi-objcopy.exe'
B = ROOT / 'build'
CHUNK = 1024
SEED = 0x12345679
MULT = 1664525


def build_fill(start, end, seed, base):
    B.mkdir(exist_ok=True)
    o, e, b = B / 'fill.o', B / 'fill.elf', B / 'fill.bin'
    subprocess.run([str(AS), '-mcpu=arm7tdmi', '-mthumb',
                    f'--defsym=FILL_START={start}', f'--defsym=FILL_END={end}',
                    f'--defsym=FILL_SEED={seed}', '-o', str(o),
                    str(ROOT / 'src/ram_writer/fill.s')], check=True)
    subprocess.run([str(LD), '-Ttext', hex(base), '-e', hex(base), '-o', str(e), str(o)], check=True)
    subprocess.run([str(OC), '-O', 'binary', str(e), str(b)], check=True)
    return b.read_bytes()


def expect(start, end, seed):
    """PC 側で同じ並びを作る"""
    out = bytearray()
    x = seed
    for _ in range((end - start) // 4):
        out += x.to_bytes(4, 'little')
        x = (x * MULT) & 0xFFFFFFFF
    return bytes(out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--start', type=lambda s: int(s, 0), default=0x0203A980)
    ap.add_argument('--end', type=lambda s: int(s, 0), default=0x02040000)
    ap.add_argument('--dest', type=lambda s: int(s, 0), default=0x0203A800)   # fill を置く所
    a = ap.parse_args()
    start, end = a.start & ~3, a.end & ~3
    data = expect(start, end, SEED)
    io = box_ace.Io(note='EWRAM の空きを調べる')
    try:
        h = Hexpad2(io); h.read()
        fastio.ensure_boot(io, h)
        code = build_fill(start, end, SEED, a.dest)
        print(f'fill {len(code)} バイトを送って {start:08X}〜{end:08X} を埋める', flush=True)
        r = fastio.boot(io, h, code, dest=a.dest, copy=True, call=True)
        if r != 0:
            raise SystemExit(f'fill の戻り値が {r:08X}')
        before = {}
        for off in range(0, end - start, CHUNK):
            n = min(CHUNK, end - start - off)
            got = h.hash(start + off, n)
            before[off] = (got, fnv(data[off:off + n]))
        bad = [f'{start + o:08X}' for o, (g, w) in before.items() if g != w]
        print(f'埋めた直後に合わない所: {len(bad)}（{" ".join(bad[:6])}）', flush=True)
        h.exit(); time.sleep(1.0)
        print('ゲームを動かす（歩く・メニュー・パソコンの出入り）…', flush=True)
        # A や UP でパソコン・人に話しかけない（会話に入ると v2 を開けなくなる）
        for k in ('DOWN', 'DOWN', 'LEFT', 'RIGHT', 'UP'):
            io.pad.d.press(k, ms=250, wait=True); time.sleep(0.4)
        io.pad.d.press('PLUS', ms=100, wait=True); time.sleep(1.6)     # メニュー（START）
        io.pad.d.press('B', ms=100, wait=True); time.sleep(1.6)
        io.pad.d.press('B', ms=100, wait=True); time.sleep(1.2)
        io.pad.d.press('B', 'MINUS', ms=1700, release_ms=200, wait=True); time.sleep(2.0)
        try:
            h.read()
        except Exception:
            import cv2
            cv2.imwrite(str(GAME / 'logs/restart/probe_fail.png'), io.src.frame())
            raise SystemExit('動かしたあと v2 が開かない（logs/restart/probe_fail.png を見る）')
        rows = []
        for off in range(0, end - start, CHUNK):
            n = min(CHUNK, end - start - off)
            got = h.hash(start + off, n)
            rows.append((start + off, n, got == before[off][1]))
        free = [r for r in rows if r[2]]
        print(f'\n1 KiB ごと {len(rows)} 区画のうち、動かしても変わらなかったのは {len(free)}', flush=True)
        cur = None
        for addr, n, ok in rows + [(0, 0, None)]:
            if ok and cur is None:
                cur = addr
            elif not ok and cur is not None:
                print(f'  空き候補 {cur:08X}〜{addr - 1:08X}（{addr - cur} バイト）')
                cur = None
        h.exit()
    finally:
        io.close()


if __name__ == '__main__':
    main()
