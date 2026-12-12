"""エミュレーター: どの画面を開くと常駐コードの置き場所が消えるか調べる。

  python frlg_debug_system/tests/emu/run_emu_clobber.py

区画 A〜H に目印を書いてから、図鑑を開く／レポートを書く を順に試し、
目印が残っているかを見る。実機で「図鑑を見たあと v2 が開かなくなった」ので、その裏取り。
"""
import sys
from pathlib import Path

SYS = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(SYS / 'tools' / 'emu'), str(SYS / 'tools' / 'installer')]
import install_fastin as IF  # noqa: E402
import install_resident as IR  # noqa: E402
import modules  # noqa: E402
from bench import A, B_, DOWN, START, Bench  # noqa: E402

SPOTS = {**{k: v[0] for k, v in modules.AREAS.items() if k != 'AB'},
         'resident': IR.BASE, 'fastin': IF.BASE}

MARK = bytes(range(16))


def check(b, tag):
    out = {name: bytes(b.read(addr, 16)) == MARK for name, addr in SPOTS.items()}
    print(f'  {tag}: ' + ' '.join(f'{k}={"残" if v else "消"}' for k, v in out.items()), flush=True)
    return out


def put(b):
    for addr in SPOTS.values():
        b.write(addr, MARK)


def main():
    with Bench() as b:
        b.to_field()
        print('見る所:', {k: f'{v:08X}' for k, v in SPOTS.items()})
        put(b); check(b, '書いた直後')

        b.press(START, 10, 50); b.press(A, 10, 120); b.run(3.0)      # ずかん
        check(b, '図鑑を開いた')
        for _ in range(4):
            b.press(DOWN, 12, 30)
        b.press(A, 10, 90); b.run(3.0)                               # 1 匹目の説明
        check(b, '説明を開いた')
        for _ in range(6):
            b.press(B_, 10, 60)                                      # B で戻る
        b.run(2.0)
        check(b, '図鑑を閉じた')

        put(b)
        b.press(START, 10, 50)
        for _ in range(4):
            b.press(DOWN, 10, 30)
        b.press(A, 10, 90); b.press(A, 10, 120); b.press(A, 10, 240) # レポート → はい → はい
        b.run(6.0)
        check(b, 'レポートを書いた')


if __name__ == '__main__':
    main()
