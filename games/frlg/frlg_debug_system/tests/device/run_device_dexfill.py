"""実機: 図鑑の「見た」「捕まえた」をまとめて埋める。

  python frlg_debug_system/tests/device/run_device_dexfill.py --upto 151
  python frlg_debug_system/tests/device/run_device_dexfill.py --undo     （埋める前に戻す）

旗の置き場所は 4 つ（docs/addresses.md）。「見た」は 3 か所そろっていないと
ゲームが不正とみなすので、必ず 4 つとも同じ並びにする。
RAM にしか書かないので、ゲーム内でレポートを書くまではセーブに残らない。
"""
import argparse
import json
import sys
from pathlib import Path

SYS = Path(__file__).resolve().parents[2]
GAME = SYS.parent
sys.path[:0] = [str(SYS / 'tools' / 'installer'), str(GAME / 'scripts'), str(GAME / 'src')]
import boot  # noqa: E402
import box_ace  # noqa: E402
import dex as D  # noqa: E402

BEFORE = Path(__file__).resolve().parents[3] / 'data' / 'research' / 'save' / 'dexfill_before.json'


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--upto', type=int, default=151, help='ここまでの種族番号を埋める')
    ap.add_argument('--undo', action='store_true', help='控えた並びに戻す')
    a = ap.parse_args()

    io = box_ace.Io(note='図鑑をまとめて埋める')
    try:
        h = boot.open_v2_module(io)
        for name, addr in D.regions(h):
            print(f'  {name} {addr:08X}', flush=True)
        print(f'いまの数（1〜{a.upto}）: {D.counts(h, a.upto)}', flush=True)
        print('ゲーム自身の数え上げ（見た, 捕まえた）: {}'.format(D.kanto_count(h)), flush=True)

        if a.undo:
            if not BEFORE.exists():
                raise SystemExit(f'控えが無い: {BEFORE}')
            was = json.loads(BEFORE.read_text(encoding='utf-8'))
            if was['upto'] != a.upto:
                raise SystemExit(f'控えは --upto {was["upto"]} のもの')
            D.restore(h, was['bytes'], a.upto)
            print(f'戻した後の数: {D.counts(h, a.upto)}', flush=True)
            print('ゲーム自身の数え上げ: {}'.format(D.kanto_count(h)), flush=True)
            BEFORE.unlink()
            return

        was = {'upto': a.upto, 'bytes': D.snapshot(h, a.upto)}
        BEFORE.parent.mkdir(parents=True, exist_ok=True)
        BEFORE.write_text(json.dumps(was, ensure_ascii=False, indent=1), encoding='utf-8')
        print(f'書く前の並びを {BEFORE} に控えた', flush=True)

        added = D.fill(h, a.upto)
        got = D.counts(h, a.upto)
        print(f'足した旗 {added} 個 / 埋めた後の数: {got}', flush=True)
        bad = [k for k, v in got.items() if v != a.upto]
        if bad:
            raise SystemExit(f'揃っていない: {bad}')
        seen, caught = D.kanto_count(h)
        print(f'ゲーム自身の数え上げ: 見た {seen} / 捕まえた {caught}', flush=True)
        if a.upto == 151 and (seen, caught) != (151, 151):
            raise SystemExit('ゲーム側が 151 と数えない（4 か所が食い違っている）')
        print(f'4 か所すべて 1〜{a.upto} が立った', flush=True)
    finally:
        try:
            h.exit()
        except Exception:
            pass
        io.close()


if __name__ == '__main__':
    main()
