"""fastboot の信頼性を実機で確かめる（Phase 8-3）。

  python frlg_debug_system/tests/device/run_device_reliability.py [--big 4096]

試すこと: 全 256 種類の値 / 同じ値の連続 / ランダム / 全 00 / 全 FF /
          ハッシュ不一致の拒否 / 写し先が範囲外の拒否 / 大きさが変の拒否 / 送り直し / 大きめの転送
"""
import argparse
import random
import struct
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

DEST = 0x0203A880
STAGE_BIG = 0x02030000      # 大きめの転送用（空きを確かめてから使う）


def raw(io, h, entry, msg, stage, size, slot_ms=33):
    """ヘッダーを自分で組んで送る（わざと壊した値も送れる）。戻り値 = fastboot の戻り値"""
    h.goto(entry)
    budget = int(len(msg) * slot_ms * fastio.FPS / 1000) + 240
    args = (stage.to_bytes(4, 'little') + size.to_bytes(4, 'little')
            + budget.to_bytes(4, 'little') + bytes(4))
    h.push(list(args))
    h._press(0x08, cmd=True)
    time.sleep(0.25)
    d = io.pad.d
    phase = 0
    for v in msg:
        phase ^= 1
        d.send_state(slot_ms, fastio.mask_for(v, phase))
    d.send_state(60, 0)
    d.wait_all(timeout=60 + len(msg) * slot_ms / 1000)
    time.sleep(0.5)
    r = h.read()
    for _ in range(12):
        if r['result'] == 0xCA:
            break
        time.sleep(1.0); r = h.read()
    if r['result'] != 0xCA:
        raise RuntimeError('fastboot が戻らない')
    return r['value']


def hdr(data, flags, dest, h=None):
    return struct.pack('<HHII', len(data), flags, dest, fnv(data) if h is None else h) + bytes(data)


def main():
    ap = argparse.ArgumentParser(); ap.add_argument('--big', type=int, default=0)
    a = ap.parse_args()
    io = box_ace.Io(note='fastboot の信頼性を確かめる')
    errs, rows = [], []
    try:
        io.pad.d.press('B', 'MINUS', ms=1700, release_ms=200, wait=True); time.sleep(1.6)
        h = Hexpad2(io); h.read(); h.clear()
        entry = fastio.ensure_boot(io, h)

        def case(name, data, flags=1, dest=DEST, bad_hash=None, stage=fastio.STAGE,
                 size=fastio.STAGE_SIZE, want=None):
            v = raw(io, h, entry, hdr(data, flags, dest, bad_hash), stage, size)
            exp = want if want is not None else len(data)
            ok = (v == exp)
            if ok and want is None and flags & 1:
                ok = bytes(h.dump(dest, len(data))) == bytes(data)
            rows.append((name, v, ok))
            print(f'{name}: 戻り値 {v:08X} {"合格" if ok else "不合格"}', flush=True)
            if not ok:
                errs.append(name)

        case('全 256 種類の値', bytes(range(256)))
        case('同じ値の連続（0x00 を 128）', bytes(128))
        case('同じ値の連続（0xFF を 128）', b'\xff' * 128)
        case('ランダム 200', bytes(random.Random(7).randrange(256) for _ in range(200)))
        case('ハッシュ不一致', bytes(32), bad_hash=0x12345678, want=0xE0000005)
        case('写し先が範囲外（ROM）', bytes(32), dest=0x08000000, want=0xE0000006)
        case('仮置き場が小さい', bytes(300), want=0xE0000003)
        case('長さ 0', b'', want=0xE0000003)
        if a.big:
            big = bytes(random.Random(1).randrange(256) for _ in range(a.big))
            t0 = time.time()
            case(f'大きめ {a.big} バイト', big, dest=DEST, stage=STAGE_BIG, size=a.big + 64)
            print(f'  {a.big} バイトに {time.time() - t0:.0f} 秒', flush=True)
        h.exit()
    finally:
        io.close()
    print('\n合格' if not errs else '\n不合格: ' + '、'.join(errs))
    return 1 if errs else 0


if __name__ == '__main__':
    sys.exit(main())
