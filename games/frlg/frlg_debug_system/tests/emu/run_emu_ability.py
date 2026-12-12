"""エミュレーター: 常駐コードが戦闘中の特性を書き換える仕掛けだけを確かめる。

  python frlg_debug_system/tests/emu/run_emu_ability.py

第 3 世代は特性をポケモンのデータに持たず、ROM の種族表（gBaseStats+0x16）から引くので、
ヤミラミ（内部 322、特性は するどいめ だけ）に ふしぎなまもり は付けられない。
そこで戦闘用の作業領域 gBattleMons[0].ability（0x02023B40+0x20）を毎フレーム上書きする。

ここでは本物の戦闘は起こさず、gBattleMons の所にそれらしい値を置いて、
常駐コードが 1 フレームで書き換えるか・種族が違うときは触らないかを見る。
本物の戦闘での効き目は実機で確かめる。
"""
import sys
from pathlib import Path

SYS = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(SYS / 'tools' / 'emu'), str(SYS / 'tools' / 'installer')]
import install_resident as IR  # noqa: E402
from bench import Bench  # noqa: E402

SABLEYE, OTHER = 322, 25
AB = IR.BATTLE_MONS + 0x20


def main():
    errs = []
    with Bench() as b:
        b.to_field()
        code = IR.build(ability=(SABLEYE, IR.WONDER_GUARD))
        b.write(IR.BASE, code)
        b.u32w(IR.VBLANK_SLOT, IR.BASE | 1)
        print(f'常駐 {len(code)} バイトを {IR.BASE:08X} に入れた（gBattleMons {IR.BATTLE_MONS:08X}）')

        for species, want, why in ((SABLEYE, IR.WONDER_GUARD, 'ヤミラミなら書き換わる'),
                                   (OTHER, 51, 'ほかの種族なら触らない')):
            b.write(IR.BATTLE_MONS, species.to_bytes(2, 'little'))
            b.write(AB, bytes([51]))                 # するどいめ を入れておく
            b.run(0.3)
            got = b.read(AB, 1)[0]
            print(f'  種族 {species}: 特性 51 → {got}（{why}）')
            if got != want:
                errs.append(f'種族 {species} のとき特性が {got}（{want} のはず）')

        # ほかの battler（1〜3）には触らないこと
        b.write(IR.BATTLE_MONS, SABLEYE.to_bytes(2, 'little'))
        for i in (1, 2, 3):
            b.write(IR.BATTLE_MONS + i * 88 + 0x20, bytes([51]))
        b.run(0.3)
        others = [b.read(IR.BATTLE_MONS + i * 88 + 0x20, 1)[0] for i in (1, 2, 3)]
        print(f'  ほかの battler の特性: {others}（51 のままのはず）')
        if others != [51, 51, 51]:
            errs.append(f'相手の特性まで変えている: {others}')

        # 仕掛けを外したら元に戻せること
        b.u32w(IR.VBLANK_SLOT, IR.ORIG_VBLANK)
        b.write(AB, bytes([51]))
        b.run(0.3)
        off = b.read(AB, 1)[0]
        print(f'  仕掛けを外したあと: {off}（51 のままのはず）')
        if off != 51:
            errs.append(f'外したのに書き換えている（{off}）')
    print('合格' if not errs else '不合格:\n  ' + '\n  '.join(errs))
    return 1 if errs else 0


if __name__ == '__main__':
    sys.exit(main())
