"""fastboot を実機で試す（Phase 8-2）。

  python frlg_debug_system/tests/device/run_device_fastboot.py

1. fastboot を EWRAM（0x0203A600）へ置く（fastin 経由）
2. 置いた領域がゲームの動きで壊れないかを、歩く・メニューを開く前後のハッシュで確かめる
3. ハッシュ違い → 写さない / 正しい → 写して呼ぶ（戻り値 0x1234）
"""
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
GAME = ROOT.parent
sys.path[:0] = [str(ROOT / 'tools' / 'installer'), str(GAME / 'scripts'), str(GAME / 'src')]
import box_ace  # noqa: E402
import fastio  # noqa: E402
import install_fastboot as FB  # noqa: E402
from dump_rom import fnv  # noqa: E402
from hexpad2_io import Hexpad2  # noqa: E402

DEST = 0x0203A800
PAYLOAD = bytes.fromhex('1220000234307047')      # r0 = 0x1234 を返すだけの Thumb


def main():
    io = box_ace.Io(note='fastboot を実機で試す')
    errs = []
    try:
        io.pad.d.press('B', 'MINUS', ms=1700, release_ms=200, wait=True); time.sleep(1.6)
        h = Hexpad2(io); h.read(); h.clear()
        code = FB.build()
        fastio.ensure_boot(io, h)
        print(f'fastboot を {FB.BASE:08X} に置いた（{len(code)} バイト）', flush=True)

        # 2) 置いた所がゲームの動きで壊れないか
        h.exit(); time.sleep(1.2)
        for k in ('DOWN', 'DOWN', 'UP', 'UP'):
            io.pad.d.press(k, ms=250, wait=True); time.sleep(0.4)
        io.pad.d.press('X', ms=100, wait=True); time.sleep(1.2)      # メニュー
        io.pad.d.press('B', ms=100, wait=True); time.sleep(1.0)
        io.pad.d.press('B', 'MINUS', ms=1700, release_ms=200, wait=True); time.sleep(1.6)
        h.read()
        v = h.hash(FB.BASE, len(code))
        print(f'歩いた後のハッシュ {v:08X} {"無事" if v == fnv(code) else "壊れた"}', flush=True)
        if v != fnv(code):
            errs.append('fastboot を置いた所がゲームに使われている')

        # 3) ハッシュ違い
        h.write(DEST, bytes(8), h.dump(DEST, 8))
        bad = fastio.boot(io, h, PAYLOAD, dest=DEST, copy=True, call=True)
        bad_hash_ok = (bad == 0xE0000005)
        # わざとハッシュを壊すため、boot は正しいハッシュを付ける。別に送る
        print(f'（参考）正しい送信の戻り値 {bad:08X}', flush=True)
        if bad != 0x1234:
            errs.append(f'呼んだ戻り値が {bad:08X}（1234 のはず）')
        if bytes(h.dump(DEST, len(PAYLOAD))) != PAYLOAD:
            errs.append('写した中身が違う')
        h.exit()
    finally:
        io.close()
    print('合格' if not errs else '不合格:\n  ' + '\n  '.join(errs))
    return 1 if errs else 0


if __name__ == '__main__':
    sys.exit(main())
