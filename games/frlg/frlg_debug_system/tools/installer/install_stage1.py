"""stage1（セーブに置く一段目）を組み立てる。

  python frlg_debug_system/tools/installer/install_stage1.py
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
GAME = ROOT.parent
sys.path[:0] = [str(ROOT / 'tests' / 'harness'), str(Path(__file__).parent)]
import run_harness as rh  # noqa: E402

SRC = ROOT / 'src' / 'ram_writer' / 'stage1.s'
BASE = 0x0203A000          # 試験のとき RAM に置く所（セーブに入れるときは位置に依存しない）
STAGE = 0x0203A180         # 区画 A+B: 二段目の受信バッファ兼実行領域（最大 1024）
MAX = 1024
CACHE = 0x0203A960         # キャッシュの札 16 バイト（窓の最後）
BUDGET = 3600


def build(base=BASE, stage=STAGE, maxlen=MAX, budget=BUDGET, tag='device', cache=CACHE):
    p = json.load(open(ROOT / 'profiles/switch_jp_fr/profile.json', encoding='utf-8'))
    syms = {'ReadKeys': int(p['rom']['ReadKeys']['addr'], 16) | 1,
            'GMAIN': int(p['gMain']['addr'], 16),
            'S1_STAGE': stage, 'S1_MAX': maxlen, 'S1_BUDGET': budget, 'S1_CACHE': cache}
    defs = []
    for k, v in syms.items():
        defs += ['--defsym', f'{k}={v:#x}']
    o, elf, out = rh.B / f'stage1_{tag}.o', rh.B / f'stage1_{tag}.elf', rh.B / f'stage1_{tag}.bin'
    rh.tool('as', '-mcpu=arm7tdmi', '-mthumb', *defs, '-o', o, SRC)
    rh.tool('ld', '-Ttext', f'{base:#x}', '-e', f'{base:#x}', '-o', elf, o)
    rh.tool('objcopy', '-O', 'binary', elf, out)
    return out.read_bytes()


def symbols(tag='device'):
    out = {}
    for line in rh.tool('nm', rh.B / f'stage1_{tag}.elf').splitlines():
        a, _, n = line.split()
        out[n] = int(a, 16)
    return out


if __name__ == '__main__':
    c = build()
    print(f'stage1 {len(c)} バイト（{BASE:08X}〜{BASE + len(c) - 1:08X}、二段目は {STAGE:08X} に {MAX} バイトまで）')
