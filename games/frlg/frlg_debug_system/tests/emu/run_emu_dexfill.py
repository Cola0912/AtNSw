"""エミュレーター: 図鑑を 1〜151 まとめて埋めて、ゲーム側の表示が壊れないか見る。

  python frlg_debug_system/tests/emu/run_emu_dexfill.py

旗を 4 か所へ同じ並びで書く → 図鑑を開いて画面を保存する。
GetSetPokedexFlag は「捕まえた」を返すとき 4 か所がそろっているかまで確かめるので、
図鑑画面の「つかまえた」が 151 になれば、4 か所が矛盾なく立っていることになる。
"""
import argparse
import sys
from pathlib import Path

SYS = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(SYS / 'tools' / 'emu'), str(SYS / 'tools' / 'installer')]
import dex as D  # noqa: E402
from bench import A, DOWN, START, Bench  # noqa: E402


class Mem:
    """dex.py が欲しがる h の形に Bench を合わせる"""
    def __init__(self, b):
        self.b = b

    def dump(self, a, n):
        return self.b.read(a, n)

    def write(self, a, d, old):
        assert bytes(self.b.read(a, len(d))) == bytes(old), f'{a:08X} の元の値が違う'
        self.b.write(a, bytes(d))
        return bytes(self.b.read(a, len(d))) == bytes(d)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--upto', type=int, default=151)
    a = ap.parse_args()
    with Bench() as b:
        b.to_field()
        h = Mem(b)
        for name, addr in D.regions(h):
            print(f'  {name} {addr:08X}')
        print(f'前: {D.counts(h, a.upto)}')
        tail = {name: bytes(h.dump(addr + 19, 33)).hex() for name, addr in D.regions(h)}

        added = D.fill(h, a.upto)
        got = D.counts(h, a.upto)
        print(f'足した旗 {added} 個 / 後: {got}')
        assert all(v == a.upto for v in got.values()), got
        assert tail == {name: bytes(h.dump(addr + 19, 33)).hex() for name, addr in D.regions(h)}, \
            '152 番以降を汚した'
        print('152 番以降はそのまま')

        b.run(1.0)
        cb = b.u32(0x030022E0 + 4)       # gMain.callback2
        b.press(START, 10, 50)           # メニュー
        b.press(A, 10, 120)              # ずかん
        b.run(3.0)
        cb2 = b.u32(0x030022E0 + 4)
        print(f'callback2 {cb:08X} -> {cb2:08X}')
        assert cb2 != cb, '図鑑の画面に入っていない'
        DEX_CB2 = 0x08106BD5
        assert cb2 == DEX_CB2, f'図鑑の画面ではない（{cb2:08X}）'
        for i in range(6):               # 一覧を送って、どの頁でも落ちないか
            b.press(DOWN, 12, 30)
        b.run(2.0)
        assert b.u32(0x030022E0 + 4) == DEX_CB2, '図鑑の画面から落ちた'
        print(f'一覧を送った後も図鑑のまま（callback2 {DEX_CB2:08X}）')
        p = b.shot(wait=2.0)             # 撮れたら撮る（mGBA が前面でないと撮れない）
        print(f'画面の保存: {p or "できず（省略）"}')
        print(f'開いた後: {D.counts(h, a.upto)}')
        assert all(v == a.upto for v in D.counts(h, a.upto).values()), '図鑑を開いたら消えた'
    print('合格')


if __name__ == '__main__':
    main()
