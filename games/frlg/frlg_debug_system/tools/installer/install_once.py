"""clear_rs（配ったら RamScript を消す飛び台）を組み立てる。"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'tests' / 'harness'), str(Path(__file__).parent)]
import ramscript as RS  # noqa: E402
import run_harness as rh  # noqa: E402

SRC = ROOT / 'src' / 'ram_writer' / 'clear_rs.s'
BASE = 0x0203A8B0          # 区画 D の末尾（dex_flag は 0x0203A820〜0x0203A8A3）


def build(base=BASE, tag='clearrs'):
    defs = []
    for k, v in (('SB1PTR', RS.SB1PTR), ('OFF_SUM', RS.OFF_SUM)):
        defs += ['--defsym', f'{k}={v:#x}']
    o, elf, out = (rh.B / f'{tag}.o', rh.B / f'{tag}.elf', rh.B / f'{tag}.bin')
    rh.tool('as', '-mcpu=arm7tdmi', '-mthumb', *defs, '-o', o, SRC)
    rh.tool('ld', '-Ttext', hex(base), '-e', hex(base), '-o', elf, o)
    rh.tool('objcopy', '-O', 'binary', elf, out)
    return out.read_bytes()


if __name__ == '__main__':
    b = build()
    print(f'clear_rs {len(b)} バイト')
