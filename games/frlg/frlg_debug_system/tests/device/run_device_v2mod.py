"""hexpad v2 を「セーブに置かないモジュール」として stage1 から読み込む（実機）。

  python frlg_debug_system/tests/device/run_device_v2mod.py

これが通れば、RamScript から v2 を消しても PC から 33 秒で呼び戻せる。
"""
import struct
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
GAME = ROOT.parent
sys.path[:0] = [str(ROOT / 'tools' / 'installer'), str(GAME / 'scripts'), str(GAME / 'src')]
import box_ace  # noqa: E402
import fastio  # noqa: E402
import install_resident as IR  # noqa: E402
import install_stage1 as S1  # noqa: E402
import open_v2  # noqa: E402
from dump_rom import fnv  # noqa: E402
from hexpad2_io import Hexpad2, Hexpad2Error  # noqa: E402

AREA_AB = 0x0203A180
AREA_C = 0x0203A580


def main():
    v2 = (ROOT / 'build' / 'hexpad2_switch_jp_fr.bin').read_bytes()
    st1 = S1.build(base=AREA_C, stage=AREA_AB, maxlen=1024, tag='device_v2')
    io = box_ace.Io(note='v2 をモジュールとして読み込む（実機）')
    errs = []
    try:
        io.pad.d.press('B', 'MINUS', ms=1700, release_ms=200, wait=True); time.sleep(2.0)
        h = Hexpad2(io)
        try:
            h.read()
        except Hexpad2Error:
            h = open_v2.quick(io, at=1)
        tw = IR.sym('target', targetw=True)
        fastio.ensure(h)
        if h.hash(AREA_C, len(st1)) != fnv(st1):
            print(f'stage1 {len(st1)} バイトを {AREA_C:08X} へ', flush=True)
            fastio.send(io, h, AREA_C, st1)
        h.write(tw, (AREA_C | 1).to_bytes(4, 'little'), old=h.dump(tw, 4))
        print('呼び先を stage1 にして、いまの v2（RamScript の方）を閉じる', flush=True)
        h.exit(); time.sleep(1.5)

        io.pad.d.press('B', 'MINUS', ms=1700, release_ms=200, wait=True); time.sleep(0.6)
        msg = struct.pack('<HHI', len(v2), 0, fnv(v2)) + v2
        print(f'v2 を module として {len(msg)} バイト送る…', flush=True)
        d = io.pad.d
        t0 = time.time(); phase = 0
        for v in msg:
            phase ^= 1
            d.send_state(fastio.SLOT_MS, fastio.mask_for(v, phase))
        d.send_state(60, 0)
        d.wait_all(timeout=120 + len(msg) * fastio.SLOT_MS / 1000)
        print(f'  {len(msg)} バイトを {time.time() - t0:.1f} 秒で送った', flush=True)
        time.sleep(1.5)

        h2 = Hexpad2(io)
        try:
            r = h2.read()
            print(f'module の v2 が開いた（アドレス {r["addr"]:08X} 結果 {r["result"]:02X}）', flush=True)
        except Hexpad2Error as e:
            errs.append(f'module の v2 が読めない: {e}')
            import cv2
            cv2.imwrite(str(GAME / 'logs/restart/v2mod_fail.png'), io.src.frame())
            raise SystemExit('logs/restart/v2mod_fail.png を見る')
        if h2.hash(AREA_AB, len(v2)) != fnv(v2):
            errs.append('置いた v2 の中身が違う')
        h2.write(tw, bytes(4), old=h2.dump(tw, 4))      # 呼び先を戻す
        print('呼び先を 0 に戻した（次の B+SELECT は RamScript の v2）', flush=True)
        h2.exit()
    finally:
        io.close()
    print('\n合格' if not errs else '\n不合格:\n  ' + '\n  '.join(errs))
    return 1 if errs else 0


if __name__ == '__main__':
    sys.exit(main())
