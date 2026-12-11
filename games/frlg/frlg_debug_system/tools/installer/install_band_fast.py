"""直した帯（v2 が開いている間は描かない版）を fastin 経由で実機に入れる。

  python frlg_debug_system/tools/installer/install_band_fast.py [--off]

v2 の遅い経路なら 336 バイトで約 2 分。fastin 経由なら約 11 秒。書くのは RAM だけ。
"""
import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
GAME = ROOT.parent
sys.path[:0] = [str(Path(__file__).parent), str(GAME / 'scripts'), str(GAME / 'src')]
import box_ace  # noqa: E402
import fastio  # noqa: E402
import install_band as IB  # noqa: E402
from dump_rom import fnv  # noqa: E402
from hexpad2_io import Hexpad2  # noqa: E402


def main():
    ap = argparse.ArgumentParser(); ap.add_argument('--off', action='store_true')
    a = ap.parse_args()
    io = box_ace.Io(note='帯を fastin で入れ直す')
    try:
        io.pad.d.press('B', 'MINUS', ms=1700, release_ms=200, wait=True); time.sleep(1.6)
        h = Hexpad2(io); h.read()
        slot = int.from_bytes(h.dump(IB.VBLANK_SLOT, 4), 'little')
        print(f'いまの VBlank の枠 {slot:08X}')
        if a.off:
            if slot != (IB.BASE | 1):
                raise SystemExit('帯が入っていない')
            nxt = int.from_bytes(h.dump(IB.symbols()['nextptr'], 4), 'little')
            h.write(IB.VBLANK_SLOT, nxt.to_bytes(4, 'little'), slot.to_bytes(4, 'little'))
            print(f'外した（{nxt:08X} に戻した）'); h.exit(); return 0
        if slot == (IB.BASE | 1):
            raise SystemExit('すでに帯が入っている（--off で外してから）')
        st = IB.state_of(slot, h.dump(slot & ~1, 216) if 0x03000000 <= (slot & ~1) < 0x03008000 else None)
        print(f'常駐コードの state = {st:08X}' if st else '常駐コードを見分けられない（state 判定なし）')
        if not st:
            raise SystemExit('state が分からないと v2 と画面を取り合うので止める')
        code = IB.build(slot, state_addr=st)
        fastio.ensure(h)
        print(f'帯 {len(code)} バイトを送る…')
        fastio.send(io, h, IB.BASE, code)
        h.write(IB.VBLANK_SLOT, (IB.BASE | 1).to_bytes(4, 'little'), slot.to_bytes(4, 'little'))
        print('入れた')
        h.exit()
    finally:
        io.close()
    return 0


if __name__ == '__main__':
    sys.exit(main())
