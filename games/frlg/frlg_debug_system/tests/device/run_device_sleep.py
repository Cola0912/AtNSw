"""実機: スリープから起こしたあと、IWRAM と EWRAM が残っているか（優先順位 5）。

  python frlg_debug_system/tests/device/run_device_sleep.py

HOME → 電源 → スリープ → 起こす → ゲームに戻る、という道を写真を見ながら進む。
明るさなど他の設定には触らない。
"""
import sys
import time
from pathlib import Path

SYS = Path(__file__).resolve().parents[2]
GAME = SYS.parent
sys.path[:0] = [str(SYS / 'tools' / 'installer'), str(GAME / 'scripts'), str(GAME / 'src')]
import boot  # noqa: E402
import box_ace  # noqa: E402
import modules  # noqa: E402
from dump_rom import fnv  # noqa: E402

RES, RES_N = 0x03004864, 172
CARD = modules.AREAS['H'][0]
AB = modules.AREAS['AB'][0]


def shot(io, name):
    import cv2
    p = GAME / 'logs' / 'sleep'
    p.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(p / f'{name}.png'), io.src.frame())
    return p / f'{name}.png'


def marks(h):
    return {
        '常駐コード(IWRAM)': h.hash(RES, RES_N),
        'v2(区画 AB)': h.hash(AB, 992),
        'キャッシュの札(区画 H)': h.hash(CARD, 20),
    }


def main():
    io = box_ace.Io(note='スリープ後に残るか')
    try:
        h = boot.open_v2_module(io)
        before = marks(h)
        for k, v in before.items():
            print(f'  前 {k}: {v:08X}', flush=True)
        h.exit(); time.sleep(1.0)
        boot.to_field(io, n=4)

        io.pad.d.press('HOME', ms=100, wait=True); time.sleep(3.0)
        shot(io, '1_home')
        io.pad.d.press('DOWN', ms=100, wait=True); time.sleep(1.0)
        for _ in range(9):                       # いちばん右が「スリープ」
            io.pad.d.press('RIGHT', ms=90, wait=True); time.sleep(0.35)
        time.sleep(1.0)
        shot(io, '2_power')
        io.pad.d.press('A', ms=120, wait=True)
        print('スリープした', flush=True); time.sleep(20)
        io.pad.d.press('HOME', ms=120, wait=True); time.sleep(4)
        io.pad.d.press('HOME', ms=120, wait=True); time.sleep(4)
        shot(io, '3_wake')
        io.pad.d.press('A', ms=120, wait=True); time.sleep(5)
        shot(io, '4_resume')
        print('ゲームに戻した', flush=True)

        t0 = time.time()
        h = boot.open_v2_module(io)
        dt = time.time() - t0
        after = marks(h)
        bad = [k for k in before if before[k] != after[k]]
        for k, v in after.items():
            print(f'  後 {k}: {v:08X} {"一致" if v == before[k] else "違う"}', flush=True)
        print(f'  v2 が開くまで {dt:.1f} 秒', flush=True)
        h.exit()
        print('合格: スリープしても IWRAM も EWRAM も残る' if not bad else '不合格: ' + '、'.join(bad))
        return 1 if bad else 0
    finally:
        io.close()


if __name__ == "__main__":
    sys.exit(main())
