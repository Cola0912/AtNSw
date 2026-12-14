"""RamScript を返したあとの復旧路（実機）。セーブに v2 は無い。

  python frlg_debug_system/tests/device/run_device_coldstart.py

  立ち上げ直し → ボックス名 ACE → 簡易版エディタ → SELECT → launcher2（常駐コードを入れる。
  v2 は無いので何もせず戻る）→ B+SELECT → stage1（セーブの中）→ v2 をモジュールとして送る → 開く
"""
import struct
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
GAME = ROOT.parent
sys.path[:0] = [str(ROOT / 'tools' / 'installer'), str(GAME / 'scripts'), str(GAME / 'src')]
import box_ace  # noqa: E402
import cv2  # noqa: E402
import fastio  # noqa: E402
import install_resident as IR  # noqa: E402
import open_v2  # noqa: E402
from dump_rom import fnv  # noqa: E402
from hexpad2_io import Hexpad2, Hexpad2Error  # noqa: E402

AREA_AB = 0x0203A180
SB1PTR = 0x03004238


def ace_install(io):
    """パソコン → ボックス入れ替え → 簡易版「0000 70」→ SELECT で launcher2（常駐コードが入る）"""
    io.press('A', 2.0, 'A', 1.5, 'A', 2.0, 'A', 1.5, 'A', 1.5, gap=0.1)
    io.press('DOWN', 'DOWN', gap=0.4); time.sleep(0.4)
    io.press('A', 3.0, gap=0.1)
    if not open_v2.is_box_screen(io.shot('cold_box.png')):
        raise RuntimeError('ボックス整理の画面が出ていない')
    io.press('UP', 0.8, gap=0.1)
    box_ace.swap_ffc9(io, 1)
    io.press('B', 2.5, 'B', 2.0, gap=0.1)
    io.press('DOWN', 'DOWN', gap=0.4); time.sleep(0.4)
    io.press('A', 2.5, gap=0.1)
    io.press('UP', gap=0.4); time.sleep(0.4)        # スイッチをきる（殿堂入り後は 5 行。上へ回り込む。boot.ensure_resident と同じ）
    io.press('A', 2.5, gap=0.1)
    open_v2.simple(io, open_v2.LAUNCHER_FIRST)      # 「0000 70」。違えば押さずに止める
    io.pad.press('MINUS', ms=60); time.sleep(1.5)   # SELECT → launcher2
    cv2.imwrite(str(GAME / 'logs/restart/cold_after_launcher.png'), io.src.frame())


def main():
    v2 = (ROOT / 'build' / 'hexpad2_switch_jp_fr.bin').read_bytes()
    io = box_ace.Io(note='RamScript を返したあとの復旧路')
    errs = []
    try:
        for _ in range(8):
            io.pad.d.press('B', ms=80, wait=True); time.sleep(1.5)
        time.sleep(1.0)
        print('ボックス名 ACE → launcher2', flush=True)
        ace_install(io)
        print('B+SELECT → stage1 → v2 を送る', flush=True)
        io.pad.d.press('B', 'MINUS', ms=1700, release_ms=200, wait=True); time.sleep(0.6)
        msg = struct.pack('<HHI', len(v2), 0, fnv(v2)) + v2
        d = io.pad.d; t0 = time.time(); ph = 0
        for v in msg:
            ph ^= 1
            d.send_state(fastio.SLOT_MS, fastio.mask_for(v, ph))
        d.send_state(60, 0)
        d.wait_all(timeout=60 + len(msg) * 0.033)
        print(f'  {len(msg)} バイトを {time.time() - t0:.1f} 秒で送った', flush=True)
        time.sleep(1.5)
        h = Hexpad2(io)
        try:
            r = h.read()
            print(f'v2 が開いた（アドレス {r["addr"]:08X} 結果 {r["result"]:02X}）', flush=True)
        except Hexpad2Error as e:
            cv2.imwrite(str(GAME / 'logs/restart/cold_fail.png'), io.src.frame())
            errs.append(f'v2 が開かない: {e}')
            raise SystemExit('logs/restart/cold_fail.png を見る')
        sb1 = int.from_bytes(h.dump(SB1PTR, 4), 'little')
        rs = bytes(h.dump(sb1 + 0x3624, 32))
        print('RamScript の先頭 32:', rs.hex(), flush=True)
        if rs != bytes(32):
            errs.append('RamScript が 0 でない')
        nres = IR.sym('saved', sb2=True) - IR.BASE
        if bytes(h.dump(IR.BASE, nres)) != IR.build(sb2=True)[:nres]:
            errs.append('IWRAM の常駐コードが SB2 版でない')
        if h.hash(AREA_AB, len(v2)) != fnv(v2):
            errs.append('module の v2 の中身が違う')
        h.exit(); time.sleep(1.5)
        cv2.imwrite(str(GAME / 'logs/restart/cold_field.png'), io.src.frame())
    finally:
        io.close()
    print('\n合格' if not errs else '\n不合格:\n  ' + '\n  '.join(errs))
    return 1 if errs else 0


if __name__ == '__main__':
    sys.exit(main())
