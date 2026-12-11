"""fastin（高速入力の受信モジュール）を組み立てる／実機の RAM に入れる（Phase 8-3）。

  python frlg_debug_system/tools/installer/install_fastin.py        # 組み立てて大きさを出すだけ
v2 が開いている状態で --write を付けると RAM に書く（セーブには残らない）。
"""
import argparse
import json
import sys
from pathlib import Path

GAME = Path(__file__).resolve().parents[3]
ROOT = GAME / 'frlg_debug_system'
sys.path.insert(0, str(GAME / 'scripts')); sys.path.insert(0, str(GAME / 'src'))
sys.path.insert(0, str(Path(__file__).parent)); sys.path.insert(0, str(ROOT / 'tests' / 'harness'))
import run_harness as rh  # noqa: E402

SRC = ROOT / 'src/ram_writer/fastboot.s'
BASE = 0x0203A600        # 空きを目印で確かめた EWRAM（帯 0x0203A400+336 の後ろ、旧トレース領域）


def build(base=BASE, tag='device', auto_stage=0x0203A200, auto_size=512, auto_budget=1800):
    p = json.load(open(ROOT / 'profiles/switch_jp_fr/profile.json', encoding='utf-8'))
    syms = {'ReadKeys': int(p['rom']['ReadKeys']['addr'], 16) | 1,
            'GMAIN': int(p['gMain']['addr'], 16),
            'AUTO_STAGE': auto_stage, 'AUTO_SIZE': auto_size, 'AUTO_BUDGET': auto_budget}
    defs = []
    for k, v in syms.items():
        defs += ['--defsym', f'{k}={v:#x}']
    o = rh.B / f'fastboot_{tag}.o'; elf = rh.B / f'fastboot_{tag}.elf'; out = rh.B / f'fastboot_{tag}.bin'
    rh.tool('as', '-mcpu=arm7tdmi', '-mthumb', *defs, '-o', o, SRC)
    rh.tool('ld', '-Ttext', f'{base:#x}', '-e', f'{base:#x}', '-o', elf, o)
    rh.tool('objcopy', '-O', 'binary', elf, out)
    return out.read_bytes()


def symbols(tag='device'):
    elf = rh.B / f'fastboot_{tag}.elf'
    return {n: int(a, 16) for a, _, n in (l.split() for l in rh.tool('nm', elf).splitlines())}


if __name__ == '__main__':
    ap = argparse.ArgumentParser(); ap.add_argument('--base', type=lambda s: int(s, 0), default=BASE)
    a = ap.parse_args()
    code = build(a.base)
    print(f'fastboot {len(code)} バイト（{a.base:08X}〜{a.base + len(code) - 1:08X}）')
