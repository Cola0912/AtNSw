"""NPC から呼ばれる飛び台（npc_launch）を組み立てる。

  python frlg_debug_system/tools/installer/install_npc.py
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'tests' / 'harness'), str(Path(__file__).parent)]
import run_harness as rh  # noqa: E402

SRC = ROOT / 'src' / 'ram_writer' / 'npc_launch.s'
BASE = 0x0203A700          # 区画 D
MARK = 0x0203A900
SB2PTR = 0x0300423C
STAGE1_OFF = 0xB20


def build(base=BASE, mark=MARK, launch=False, tag='device'):
    defs = []
    for k, v in (('MARK', mark), ('SB2PTR', SB2PTR), ('STAGE1_OFF', STAGE1_OFF)):
        defs += ['--defsym', f'{k}={v:#x}']
    if launch:
        defs += ['--defsym', 'LAUNCH=1']
    o, elf, out = (rh.B / f'npc_{tag}.o', rh.B / f'npc_{tag}.elf', rh.B / f'npc_{tag}.bin')
    rh.tool('as', '-mcpu=arm7tdmi', '-mthumb', *defs, '-o', o, SRC)
    rh.tool('ld', '-Ttext', hex(base), '-e', hex(base), '-o', elf, o)
    rh.tool('objcopy', '-O', 'binary', elf, out)
    return out.read_bytes()


if __name__ == '__main__':
    for lau in (False, True):
        b = build(launch=lau, tag='print' + ('_l' if lau else ''))
        print(f'npc_launch{"（stage1 を呼ぶ）" if lau else "（印だけ）"} {len(b)} バイト')
