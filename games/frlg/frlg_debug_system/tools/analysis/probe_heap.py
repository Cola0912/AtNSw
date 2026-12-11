"""ゲーム内ヒープ（マロック）の地図を実機で作る。

  python frlg_debug_system/tools/analysis/probe_heap.py

ROM の逆アセンブルで分かったこと:
  0x08002954  AllocInternal(heapStart, size)   ブロックは 16 バイトの頭＋中身
  0x08002B05  Alloc(size)        ヒープ先頭は IWRAM 0x03000A38 の指す先
  0x08002B19  Free(ptr)
  0x08002B2D  AllocZeroed(size)
ブロックの頭（実機で確かめた並び）: +0 flag(u16) 0=空き 1=使用中 / +2 目印 0xA3A3 /
+4 大きさ(u32) / +8 前のブロック / +12 次のブロック。最後のブロックの次は先頭に戻る。
"""
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
GAME = ROOT.parent
sys.path[:0] = [str(ROOT / 'tools' / 'installer'), str(GAME / 'scripts'), str(GAME / 'src')]
import box_ace  # noqa: E402
import modules  # noqa: E402
import open_v2  # noqa: E402
from hexpad2_io import Hexpad2, Hexpad2Error  # noqa: E402

HEAP_PTR = 0x03000A38
VARS = (0x03000A38, 0x02020004, 0x02020008, 0x0202000C)   # AllocInternal が読み書きする変数


def u32(b, i=0):
    return int.from_bytes(b[i:i + 4], 'little')


def main():
    io = box_ace.Io(note='ヒープの地図を作る')
    try:
        io.pad.d.press('B', 'MINUS', ms=1700, release_ms=200, wait=True); time.sleep(2.0)
        h = Hexpad2(io)
        try:
            h.read()
        except Hexpad2Error:
            h = open_v2.quick(io, at=1)
        base = None
        for v in VARS:
            x = u32(h.dump(v, 4))
            ok = 0x02000000 <= x < 0x02040000
            print(f'  {v:08X} の中身 = {x:08X}{"  ← ヒープらしい" if ok else ""}', flush=True)
            if ok and base is None:
                base = x
        if base is None:
            raise SystemExit('ヒープの先頭が見つからない')
        print(f'ヒープの先頭 = {base:08X}', flush=True)
        blocks, p, total = [], base, 0
        for _ in range(200):
            hdr = bytes(h.dump(p, 16))
            flag = int.from_bytes(hdr[0:2], 'little')
            magic = int.from_bytes(hdr[2:4], 'little')
            size = u32(hdr, 4)
            nxt = u32(hdr, 12)
            if magic != 0xA3A3:
                print(f'  {p:08X}: 目印が無い（{magic:04X}）ので打ち切り', flush=True)
                break
            blocks.append((p, flag, size, nxt))
            if len(blocks) <= 6 or not flag or size > 4096:
                print(f'  {p:08X}  {"使用中" if flag else "空き  "}  {size:6d} バイト  '
                      f'中身 {p + 16:08X}〜{p + 16 + size:08X}', flush=True)
            total += size + 16
            if nxt == base:
                print('  鎖が先頭に戻った（ここがおしまい）', flush=True)
                break
            if nxt <= p or not (0x02000000 <= nxt < 0x02040000):
                print(f'  おしまい（次 = {nxt:08X}）', flush=True)
                break
            p = nxt
        end = blocks[-1][0] + 16 + blocks[-1][2] if blocks else base
        print(f'\nヒープ全体: {base:08X} 〜 {end:08X}（{end - base} バイト、{len(blocks)} ブロック）', flush=True)
        for k, (a, n) in modules.AREAS.items():
            if k == 'AB':
                continue
            inside = [b for b in blocks if b[0] <= a < b[0] + 16 + b[2]]
            if inside:
                p0, flag, size, _ = inside[0]
                print(f'  区画 {k} {a:08X}+{n}: ヒープの中（{p0:08X} の'
                      f'{"使用中" if flag else "空き"}ブロック {size} バイト）', flush=True)
            elif base <= a < end:
                print(f'  区画 {k} {a:08X}+{n}: ヒープの範囲だがブロックの外', flush=True)
            else:
                print(f'  区画 {k} {a:08X}+{n}: ヒープの外', flush=True)
        h.exit()
    finally:
        io.close()


if __name__ == '__main__':
    main()
