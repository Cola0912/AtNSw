"""gift_mon（箱の空き枠にポケモンを入れる飛び台）を組み立てる。"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'tests' / 'harness'), str(Path(__file__).parent)]
import run_harness as rh  # noqa: E402

SRC = ROOT / 'src' / 'ram_writer' / 'gift_mon.s'
BASE = 0x0203A700          # 区画 D の先頭（飛び台）
MON = 0x0203A780           # そのうしろに 80 バイトのポケモン
MARK = 0x0203A900
STORAGE_PTR = 0x03004240


def build(base=BASE, mon=MON, box=5, mark=MARK, tag='gift'):
    defs = []
    for k, v in (('SRC', mon), ('BOX_OFF', (box - 1) * 30 * 80), ('STORAGE_PTR', STORAGE_PTR), ('MARK', mark)):
        defs += ['--defsym', f'{k}={v:#x}']
    o, elf, out = (rh.B / f'{tag}.o', rh.B / f'{tag}.elf', rh.B / f'{tag}.bin')
    rh.tool('as', '-mcpu=arm7tdmi', '-mthumb', *defs, '-o', o, SRC)
    rh.tool('ld', '-Ttext', hex(base), '-e', hex(base), '-o', elf, o)
    rh.tool('objcopy', '-O', 'binary', elf, out)
    return out.read_bytes()


if __name__ == '__main__':
    b = build()
    print(f'gift_mon {len(b)} バイト')
