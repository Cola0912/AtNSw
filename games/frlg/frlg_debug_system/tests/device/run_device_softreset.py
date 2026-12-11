"""立ち上げ直しの種類ごとに IWRAM が残るかを調べる（優先順位 5）。まずはゲーム内ソフトリセット。

  python frlg_debug_system/tests/device/run_device_softreset.py

ゲーム内ソフトリセット = GBA の A+B+START+SELECT（手元では A+B+PLUS+MINUS）。
前後で IWRAM の常駐コード（0x03004864）と割り込みの枠（gIntrTable[4]）、
EWRAM の区画 A を見比べる。
"""
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
GAME = ROOT.parent
sys.path[:0] = [str(ROOT / 'tools' / 'installer'), str(GAME / 'scripts'), str(GAME / 'src')]
import box_ace  # noqa: E402
import cv2  # noqa: E402
import install_resident as IR  # noqa: E402
import modules  # noqa: E402
import open_v2  # noqa: E402
from dump_rom import fnv  # noqa: E402
from hexpad2_io import Hexpad2, Hexpad2Error  # noqa: E402


def snapshot(h, code, ncode):
    return {
        'VBlank の枠': h.dump(IR.VBLANK_SLOT, 4).hex(),
        '常駐コードの機械語': f'{h.hash(IR.BASE, ncode):08X}（手元 {fnv(code[:ncode]):08X}）',
        '区画 A の先頭 8': h.dump(modules.AREAS['A'][0], 8).hex(),
    }


def main():
    io = box_ace.Io(note='ソフトリセットで IWRAM が残るか')
    try:
        io.pad.d.press('B', 'MINUS', ms=1700, release_ms=200, wait=True); time.sleep(2.0)
        h = Hexpad2(io)
        try:
            h.read()
        except Hexpad2Error:
            h = open_v2.quick(io, at=1)
        code = IR.build(targetw=True)
        ncode = IR.sym('saved', targetw=True) - IR.BASE
        if h.dump(IR.BASE, ncode) != code[:ncode]:
            code = IR.build()
            ncode = IR.sym('saved') - IR.BASE
        before = snapshot(h, code, ncode)
        print('--- ソフトリセットの前 ---', flush=True)
        for k, v in before.items():
            print(f'  {k}: {v}', flush=True)
        h.exit(); time.sleep(1.2)

        print('A+B+START+SELECT（ソフトリセット）', flush=True)
        io.pad.d.press('A', 'B', 'PLUS', 'MINUS', ms=900, release_ms=200, wait=True)
        time.sleep(6.0)
        cv2.imwrite(str(GAME / 'logs/restart/soft1.png'), io.src.frame())
        # タイトル → つづきから → あらすじ
        io.pad.d.press('PLUS', ms=100, wait=True); time.sleep(3.0)
        cv2.imwrite(str(GAME / 'logs/restart/soft2_menu.png'), io.src.frame())
        io.pad.d.press('A', ms=100, wait=True); time.sleep(4.5)
        for _ in range(3):
            io.pad.d.press('B', ms=80, wait=True); time.sleep(2.0)
        time.sleep(1.0)
        cv2.imwrite(str(GAME / 'logs/restart/soft3_field.png'), io.src.frame())

        io.pad.d.press('B', 'MINUS', ms=1700, release_ms=200, wait=True); time.sleep(2.0)
        h2 = Hexpad2(io)
        try:
            h2.read()
            print('B+SELECT で開いた → 常駐コードは残っている', flush=True)
        except Hexpad2Error:
            print('B+SELECT では開かない → パソコン経由で開く', flush=True)
            h2 = open_v2.quick(io, at=1)
        after = snapshot(h2, code, ncode)
        print('--- ソフトリセットの後 ---', flush=True)
        for k, v in after.items():
            print(f'  {k}: {v}（{"同じ" if before[k] == v else "変わった"}）', flush=True)
        h2.exit()
    finally:
        io.close()


if __name__ == '__main__':
    main()
