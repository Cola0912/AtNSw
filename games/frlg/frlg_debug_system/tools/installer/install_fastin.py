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

SRC = ROOT / 'src/ram_writer/fastin.s'
BASE = 0x03004940        # 空いている IWRAM（resident＋TRACE 版の後ろ 0x0300493C〜、0x03004A6C には実機で 0 でない値がある）


def build(base=BASE, tag='device'):
    p = json.load(open(ROOT / 'profiles/switch_jp_fr/profile.json', encoding='utf-8'))
    syms = {'ReadKeys': int(p['rom']['ReadKeys']['addr'], 16) | 1,
            'GMAIN': int(p['gMain']['addr'], 16)}
    defs = []
    for k, v in syms.items():
        defs += ['--defsym', f'{k}={v:#x}']
    o = rh.B / f'fastin_{tag}.o'; elf = rh.B / f'fastin_{tag}.elf'; out = rh.B / f'fastin_{tag}.bin'
    rh.tool('as', '-mcpu=arm7tdmi', '-mthumb', *defs, '-o', o, SRC)
    rh.tool('ld', '-Ttext', f'{base:#x}', '-e', f'{base:#x}', '-o', elf, o)
    rh.tool('objcopy', '-O', 'binary', elf, out)
    return out.read_bytes()


def symbols(tag='device'):
    elf = rh.B / f'fastin_{tag}.elf'
    return {n: int(a, 16) for a, _, n in (l.split() for l in rh.tool('nm', elf).splitlines())}


if __name__ == '__main__':
    ap = argparse.ArgumentParser(); ap.add_argument('--base', type=lambda s: int(s, 0), default=BASE)
    a = ap.parse_args()
    code = build(a.base)
    print(f'fastin {len(code)} バイト（{a.base:08X}〜{a.base + len(code) - 1:08X}）')
