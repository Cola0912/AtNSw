"""dex_flag（図鑑の旗を立てる飛び台）を組み立てる。"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'tests' / 'harness'), str(Path(__file__).parent)]
import dex  # noqa: E402
import run_harness as rh  # noqa: E402

SRC = ROOT / 'src' / 'ram_writer' / 'dex_flag.s'
BASE = 0x0203A820          # 区画 D のうしろ半分（gift_mon は 0x0203A700、ポケモンは 0x0203A780）
MARK = 0x0203A904          # gift_mon の印（0x0203A900）の次


def build(species, base=BASE, mark=MARK, owned=True, tag='dexflag'):
    off, bit = dex.bit_of(species)
    defs = []
    for k, v in (('OFF', off), ('BIT', bit), ('SB1PTR', dex.SB1PTR), ('SB2PTR', dex.SB2PTR),
                 ('OWNED', dex.OWNED), ('SEEN', dex.SEEN), ('SEEN1', dex.SEEN1),
                 ('SEEN2', dex.SEEN2), ('WANT_OWNED', 1 if owned else 0), ('MARK', mark)):
        defs += ['--defsym', f'{k}={v:#x}']
    o, elf, out = (rh.B / f'{tag}.o', rh.B / f'{tag}.elf', rh.B / f'{tag}.bin')
    rh.tool('as', '-mcpu=arm7tdmi', '-mthumb', *defs, '-o', o, SRC)
    rh.tool('ld', '-Ttext', hex(base), '-e', hex(base), '-o', elf, o)
    rh.tool('objcopy', '-O', 'binary', elf, out)
    return out.read_bytes()


if __name__ == '__main__':
    b = build(151)
    print(f'dex_flag {len(b)} バイト')
