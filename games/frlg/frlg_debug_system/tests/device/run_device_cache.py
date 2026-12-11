"""モジュールキャッシュを実機で通す（優先順位 4）。

  python frlg_debug_system/tests/device/run_device_cache.py [--install] [--save]

キャッシュの札（区画 H）が正しければ、B+SELECT で**転送せずに** v2 が開く。
--install はキャッシュ判定つきの stage1 をセーブ（RAM 側）に書く。--save はそのあとレポートを書く。
"""
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
GAME = ROOT.parent
sys.path[:0] = [str(ROOT / 'tools' / 'installer'), str(GAME / 'scripts'), str(GAME / 'src')]
import box_ace  # noqa: E402
import boot  # noqa: E402
import cv2  # noqa: E402
import fastio  # noqa: E402
import install_stage1 as S1  # noqa: E402
import modules  # noqa: E402
from dump_rom import fnv  # noqa: E402
from hexpad2_io import Hexpad2, Hexpad2Error  # noqa: E402

SB2PTR, OFF_STAGE1, N_SLOT = 0x0300423C, 0xB20, 0x170
CACHE = modules.AREAS['H'][0]


def try_cache(io, round_no):
    """フィールドから B+SELECT → 転送せずに v2 が開くか"""
    boot.to_field(io)
    t0 = time.time()
    io.pad.d.press('B', 'MINUS', ms=1700, release_ms=200, wait=True)
    time.sleep(1.5)
    h = Hexpad2(io)
    try:
        r = h.read()
        print(f'  {round_no} 回目: {time.time() - t0:.1f} 秒で開いた（アドレス {r["addr"]:08X}）', flush=True)
        return h
    except Hexpad2Error as e:
        cv2.imwrite(str(GAME / f'logs/restart/cache_fail{round_no}.png'), io.src.frame())
        print(f'  {round_no} 回目: 開かない（{e}）', flush=True)
        return None


def main():
    install, do_save = '--install' in sys.argv, '--save' in sys.argv
    st1 = S1.build(tag='save')
    v2 = boot.V2.read_bytes()
    io = box_ace.Io(note='モジュールキャッシュ（実機）')
    errs = []
    try:
        boot.to_field(io)
        h = boot.open_v2_module(io)
        sb2 = int.from_bytes(h.dump(SB2PTR, 4), 'little')
        if h.hash(sb2 + OFF_STAGE1, len(st1)) != fnv(st1):
            if not install:
                raise SystemExit('セーブの stage1 が古い（--install を付ける）')
            fastio.ensure(h)
            fastio.send(io, h, sb2 + OFF_STAGE1, st1)
            rest = N_SLOT - len(st1)
            if rest and bytes(h.dump(sb2 + OFF_STAGE1 + len(st1), rest)) != bytes(rest):
                fastio.send(io, h, sb2 + OFF_STAGE1 + len(st1), bytes(rest))
        print(f'セーブの stage1 {len(st1)} バイト: '
              f'{"一致" if h.hash(sb2 + OFF_STAGE1, len(st1)) == fnv(st1) else "不一致"}', flush=True)
        live = h.hash(boot.AREA_AB, len(v2))
        card = modules.card(boot.AREA_AB, v2, vlen=len(v2), vhash=live)
        h.write(CACHE, card, old=h.dump(CACHE, len(card)))
        print(f'札を立てた（RAM の v2 のハッシュ {live:08X}）', flush=True)
        h.exit(); time.sleep(1.5)

        for i in (1, 2):
            h = try_cache(io, i)
            if h is None:
                errs.append(f'{i} 回目にキャッシュから開かない')
                time.sleep(65)      # stage1 の時間切れを待つ
                continue
            if h.hash(boot.AREA_AB, len(v2)) != live:
                errs.append('v2 の中身が変わっている')
            h.exit(); time.sleep(1.5)

        # 札を壊したら転送に戻ることも確かめる
        boot.to_field(io)
        h = boot.open_v2_module(io)
        bad = bytearray(card); bad[12] ^= 1
        h.write(CACHE, bytes(bad), old=h.dump(CACHE, len(bad)))
        print('札のハッシュを 1 ビット変えた', flush=True)
        h.exit(); time.sleep(1.5)
        boot.to_field(io)
        io.pad.d.press('B', 'MINUS', ms=1700, release_ms=200, wait=True); time.sleep(1.5)
        h = Hexpad2(io)
        try:
            h.read()
            errs.append('壊れた札で開いてしまった')
            print('  壊れた札で開いてしまった', flush=True)
        except Hexpad2Error:
            print('  壊れた札では開かない（正しい）', flush=True)
        time.sleep(65)              # stage1 の時間切れを待つ
        boot.to_field(io)
        h = boot.open_v2_module(io)
        h.write(CACHE, card, old=h.dump(CACHE, len(card)))
        print('札を正しい値に戻した', flush=True)
        if do_save:
            h.exit(); time.sleep(1.5)
            boot.to_field(io, n=3)
            box_ace.save_report(io)
        else:
            h.exit()
    finally:
        io.close()
    print('\n合格' if not errs else '\n不合格:\n  ' + '\n  '.join(errs))
    return 1 if errs else 0


if __name__ == '__main__':
    sys.exit(main())
