"""エミュレーター: ヤミラミに「ふしぎなまもり」を付けて、野生の攻撃が通らないことを見る。

  python frlg_debug_system/tests/emu/run_emu_wonderguard.py

第 3 世代は特性をポケモンのデータに持たず、ROM の種族表（gBaseStats+0x16）から引く。
ROM は書けないので、常駐コード（VBlank）から戦闘用の gBattleMons[0].ability を毎フレーム
上書きする。ヤミラミは あく／ゴースト で、第 3 世代では弱点が 1 つも無いので、
ふしぎなまもりが付くと damage を与える技が全部通らなくなる。
"""
import argparse
import sys
from pathlib import Path

SYS = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(SYS / 'tools' / 'emu'), str(SYS / 'tools' / 'installer'), str(SYS / 'tests' / 'harness')]
import install_npc as NPC  # noqa: E402
import install_resident as IR  # noqa: E402
import objects as OBJ  # noqa: E402
import pokemon as P  # noqa: E402
import ramscript as RS  # noqa: E402
import species as SP  # noqa: E402
import walk as W  # noqa: E402
from bench import A, Bench, DOWN, LEFT, RIGHT, UP  # noqa: E402

TID, SID = 36768, 59891
SABLEYE = 322
KEY = {'LEFT': LEFT, 'RIGHT': RIGHT, 'UP': UP, 'DOWN': DOWN}
MONS = IR.BATTLE_MONS
SIZE = 88


def mon(b, i):
    r = bytes(b.read(globals()['MONS'] + i * SIZE, 0x2C))
    return {'species': int.from_bytes(r[0:2], 'little'), 'ability': r[0x20],
            'type1': r[0x21], 'type2': r[0x22],
            'hp': int.from_bytes(r[0x28:0x2A], 'little'), 'level': r[0x2A]}


def step_to(b, tx, ty, limit=30):
    """座標を見ながら歩くだけ。ふさがれていたらもう一方の軸、それも駄目なら空いている方へ 1 歩。"""
    def try_move(k):
        p0 = here(b)
        b.press(KEY[k], frames=18, after=14)
        if here(b) != p0:
            return True
        b.press(KEY[k], frames=18, after=14)      # 1 回目は向きを変えるだけのことがある
        return here(b) != p0

    for _ in range(limit):
        x, y = here(b)
        if (x, y) == (tx, ty):
            return True
        want = []
        if y != ty:
            want.append('DOWN' if y < ty else 'UP')
        if x != tx:
            want.append('RIGHT' if x < tx else 'LEFT')
        if not any(try_move(k) for k in want):
            if not any(try_move(k) for k in ('DOWN', 'UP', 'RIGHT', 'LEFT')):
                print(f'  ({x},{y}) から動けない', flush=True)
                return False
    return here(b) == (tx, ty)


def here(b):
    raw = bytes(b.read(OBJ.BASE, OBJ.SIZE * 8))
    p = OBJ.player([OBJ.parse(raw, i) for i in range(8)])
    return (p['x'], p['y'])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--wild', type=int, default=130, help='相手の種族（既定 130 ギャラドス）')
    ap.add_argument('--level', type=int, default=100)
    ap.add_argument('--turns', type=int, default=8)
    ap.add_argument('--no-ability', action='store_true', help='特性を付けずに試す（比較用）')
    ap.add_argument('--obj', type=int, default=3, help='話しかける NPC の番号')
    ap.add_argument('--keep-party', action='store_true', help='手持ちを差し替えない（切り分け用）')
    ap.add_argument('--no-resident', action='store_true', help='常駐コードを入れない（切り分け用）')
    ap.add_argument('--route', default='11,4 8,4 8,5',
                    help='そこまで通る点（このセーブの部屋は壁が多いので決め打ち）')
    a = ap.parse_args()
    errs = []
    with Bench() as b:
        b.to_field()
        sb1 = b.u32(RS.SB1PTR)

        # --- 常駐コード（特性の上書きつき）
        code = IR.build(ability=None if a.no_ability else (SABLEYE, IR.WONDER_GUARD))
        if not a.no_resident:
            b.write(IR.BASE, code)
            b.u32w(IR.VBLANK_SLOT, IR.BASE | 1)
        print(f'常駐 {len(code)} バイトを {IR.BASE:08X} に入れた'
              f'（特性の上書き {"なし" if a.no_ability else "あり"}）', flush=True)

        # --- 手持ちをヤミラミ Lv100 だけにする
        base = SP.base(SABLEYE)
        m = P.make(SABLEYE, 100, TID, SID, nature=3, ivs=[31] * 6, evs=[6, 252, 0, 252, 0, 0],
                   moves=[89, 247, 185, 19], pp=[10, 15, 20, 15], curve=base['curve'])
        ent = P.party(m, base['stats'], 100)
        if not a.keep_party:
            b.write(RS.PARTY, ent)
            b.write(RS.PARTY_COUNT, bytes([1]))
        back = bytes(b.read(RS.PARTY, 100))
        print(f'  手持ちを読み直す: 一致 {back == ent} 種族 {P.decode(back)["species"]}'
              f' 数 {b.read(RS.PARTY_COUNT, 1)[0]}', flush=True)
        print(f'手持ちをヤミラミ Lv100（HP {P.decode(ent) and ""}）にした'
              f' 実数値 {P.stat_values(base["stats"], 100, [31]*6, [6,252,0,252,0,0], P.decode(ent)["pid"])}',
              flush=True)

        # --- NPC に「戦闘を起こす」スクリプトを結びつける
        raw = bytes(b.read(OBJ.BASE, OBJ.SIZE * 8))
        objs = [OBJ.parse(raw, i) for i in range(8)]
        me = OBJ.player(objs)
        tgt = next((o for o in OBJ.npcs(objs) if o['id'] == a.obj), None)
        if me is None or tgt is None:
            print(f'不合格: 主人公か NPC {a.obj} が見つからない'); return 1
        for pt in a.route.split():
            x, y = map(int, pt.split(','))
            if not step_to(b, x, y):
                print(f'不合格: ({x},{y}) まで歩けない'); return 1
        t2 = None
        for attempt in range(5):          # この NPC は歩き回るので、読み直して詰める
            raw = bytes(b.read(OBJ.BASE, OBJ.SIZE * 8))
            objs = [OBJ.parse(raw, i) for i in range(8)]
            me = OBJ.player(objs)
            t2 = next((o for o in OBJ.npcs(objs) if o['id'] == a.obj), None)
            if t2 is None or abs(me['x'] - t2['x']) + abs(me['y'] - t2['y']) == 1:
                break
            tx, ty, _ = W.side(me['x'], me['y'], t2['x'], t2['y'])
            print(f'  詰める {attempt+1}: 主人公 ({me["x"]},{me["y"]}) NPC ({t2["x"]},{t2["y"]})'
                  f' → ({tx},{ty})', flush=True)
            step_to(b, tx, ty, limit=10)
        raw = bytes(b.read(OBJ.BASE, OBJ.SIZE * 8))
        objs = [OBJ.parse(raw, i) for i in range(8)]
        me = OBJ.player(objs)
        t2 = next((o for o in OBJ.npcs(objs) if o['id'] == a.obj), None)
        if t2 is None or abs(me['x'] - t2['x']) + abs(me['y'] - t2['y']) != 1:
            print(f'不合格: NPC のとなりに立てていない（主人公 {me["x"]},{me["y"]}'
                  f' / NPC {t2 and (t2["x"], t2["y"])}）')
            return 1
        face = W.side(me['x'], me['y'], t2['x'], t2['y'])[2]
        b.press(KEY[face], frames=4, after=10)
        sb1 = b.u32(RS.SB1PTR)
        mod = NPC.build(launch=False, tag='emu_wg')      # 走ったか分かるように印を立てる
        b.write(NPC.BASE, mod); b.write(NPC.MARK, bytes(4))
        script = RS.talk(sb1, text='しょうぶだ',
                         asm=[NPC.BASE | 1, RS.setwildbattle(a.wild, a.level), RS.dowildbattle()])
        b.write(sb1 + RS.OFF_SUM, RS.build(script, t2['map_group'], t2['map_num'], t2['id']))
        b.press(KEY[face], frames=4, after=10)
        print(f'  話しかける前 callback2 {b.u32(0x030022E0 + 4):08X}'
              f' 見出し {bytes(b.read(sb1 + RS.OFF_HDR, 4)).hex()}', flush=True)
        b.press(A, frames=8, after=90)
        b.run(1.0)
        print(f'  話しかけた直後 callback2 {b.u32(0x030022E0 + 4):08X}'
              f' 見出し {bytes(b.read(sb1 + RS.OFF_HDR, 4)).hex()}', flush=True)
        for i in range(6):
            b.press(A, frames=8, after=60)
            b.run(0.5)
            print(f'  A {i+1} 回目 callback2 {b.u32(0x030022E0 + 4):08X}', flush=True)
        b.run(5.0)
        print(f'  いま callback2 {b.u32(0x030022E0 + 4):08X}', flush=True)

        # gBattleMons を探す（種族 322 が u16 で入っている所を全部見る）
        print(f'  callback1 {b.u32(0x030022E0):08X} callback2 {b.u32(0x030022E0 + 4):08X}'
              f' 印 {b.u32(NPC.MARK) & 0xFF:02X}（5A ならスクリプトが走った）', flush=True)
        now = bytes(b.read(RS.PARTY, 100))
        d2 = P.decode(now)
        print(f'  戦闘中の手持ち: 種族 {d2["species"]} 検査値 {d2["ok"]} '
              f'数 {b.read(RS.PARTY_COUNT, 1)[0]} 同じ {now == ent}', flush=True)
        dump = bytes(b.read(0x02023B40, 88 * 4))
        for k in range(4):
            r = dump[k * 88:(k + 1) * 88]
            print(f'   battler{k} 種族 {int.from_bytes(r[0:2],"little")} Lv {r[0x2A]}'
                  f' HP {int.from_bytes(r[0x28:0x2A],"little")}/{int.from_bytes(r[0x2C:0x2E],"little")}'
                  f' 特性 {r[0x20]} 型 {r[0x21]}/{r[0x22]}', flush=True)
        for w in range(10):              # 戦闘の導入が終わるまで待つ
            chunk = bytes(b.read(0x02020000, 0x8000))
            t = SABLEYE.to_bytes(2, 'little')
            n = [0x02020000 + i for i in range(0, len(chunk) - 2, 2) if chunk[i:i+2] == t]
            print(f'  待ち {w+1}: 種族 322 {len(n)} 件 {[f"{x:08X}" for x in n[:4]]}'
                  f' callback2 {b.u32(0x030022E0 + 4):08X}', flush=True)
            if n:
                break
            b.press(A, frames=8, after=60)
            b.run(2.0)
        blob = b''
        for k in range(0, 0x40000, 0x4000):
            blob += bytes(b.read(0x02000000 + k, 0x4000))
        print(f'  EWRAM {len(blob)} バイト読んだ（0 でないバイト {sum(1 for c in blob if c)}）', flush=True)
        iw = bytes(b.read(0x03000000, 0x8000))
        for sp in (SABLEYE, a.wild):
            t = sp.to_bytes(2, 'little')
            n = [0x03000000 + i for i in range(0, len(iw) - 2, 2) if iw[i:i+2] == t]
            print(f'  IWRAM の種族 {sp}: {len(n)} 件 {[f"{x:08X}" for x in n[:6]]}', flush=True)
        for sp in (SABLEYE, a.wild):
            t = sp.to_bytes(2, 'little')
            n = [0x02000000 + i for i in range(0, len(blob) - 44, 2) if blob[i:i+2] == t]
            print(f'  種族 {sp}: {len(n)} 件 {[f"{x:08X}" for x in n[:6]]}', flush=True)
        tgt322 = SABLEYE.to_bytes(2, 'little')
        at = [0x02000000 + i for i in range(0, len(blob) - 44, 2) if blob[i:i+2] == tgt322]
        for x in at[:12]:
            r = blob[x - 0x02000000: x - 0x02000000 + 44]
            print(f'   {x:08X} ' + ' '.join(f'{int.from_bytes(r[k:k+2],"little")}' for k in range(0, 12, 2))
                  + f' | 特性 {r[0x20]} 型 {r[0x21]}/{r[0x22]} HP {int.from_bytes(r[0x28:0x2A],"little")}'
                  f' Lv {r[0x2A]}', flush=True)
        good = [x for x in at
                if blob[x - 0x02000000 + 0x2A] == 100 and blob[x - 0x02000000 + 0x21] in (17, 7)]
        print(f'  それらしいもの: {[f"{x:08X}" for x in good]}', flush=True)
        if good:
            globals()['MONS'] = good[0]
        me0, you0 = mon(b, 0), mon(b, 1)
        print(f'こちら: 種族 {me0["species"]} Lv{me0["level"]} HP {me0["hp"]} '
              f'特性 {me0["ability"]} 型 {me0["type1"]}/{me0["type2"]}', flush=True)
        print(f'あいて: 種族 {you0["species"]} Lv{you0["level"]} HP {you0["hp"]}', flush=True)
        if me0['species'] != SABLEYE:
            print(f'不合格: 戦闘に入れていない（gBattleMons が {MONS:08X} で合っているか）'); return 1
        want = 51 if a.no_ability else IR.WONDER_GUARD
        if me0['ability'] != want:
            errs.append(f'特性が {me0["ability"]}（{want} のはず）')

        hp0 = me0['hp']
        for t in range(a.turns):
            for _ in range(6):
                b.press(A, frames=8, after=40)
            b.run(1.0)
            cur = mon(b, 0)
            print(f'  {t+1} 手目: こちら HP {cur["hp"]} 特性 {cur["ability"]} '
                  f'／あいて HP {mon(b, 1)["hp"]}', flush=True)
            if cur['species'] != SABLEYE:
                print('  戦闘が終わった'); break
        end = mon(b, 0)
        if end['species'] == SABLEYE:
            if a.no_ability and end['hp'] == hp0:
                errs.append('比較用なのに damage を受けていない（相手が攻めていない？）')
            if not a.no_ability and end['hp'] != hp0:
                errs.append(f'ふしぎなまもりなのに HP が減った（{hp0} → {end["hp"]}）')
    print('合格' if not errs else '不合格:\n  ' + '\n  '.join(errs))
    return 1 if errs else 0


if __name__ == '__main__':
    sys.exit(main())
