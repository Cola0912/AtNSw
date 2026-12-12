"""エミュレーター: ゲーム本来の givemon（命令 0x79）で NPC にポケモンを配らせる。

  python frlg_debug_system/tests/emu/run_emu_givemon.py --species 25 --level 5

自前の gift_mon と違って、手持ちが空いていれば手持ちへ、満杯なら開いているボックスへ入り、
図鑑も自動で立つ。そのかわり性格値はゲームが決める（色違い・性格は選べない）。
"""
import argparse
import sys
from pathlib import Path

SYS = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(SYS / 'tools' / 'emu'), str(SYS / 'tools' / 'installer'), str(SYS / 'tests' / 'harness')]
import dex as D  # noqa: E402
import install_npc as NPC  # noqa: E402
import install_once as ON  # noqa: E402
import objects as OBJ  # noqa: E402
import pokemon as P  # noqa: E402
import ramscript as RS  # noqa: E402
import walk as W  # noqa: E402
from bench import A, Bench, DOWN, LEFT, RIGHT, UP  # noqa: E402

TEXT = 'ポケモンを\nあげよう'
KEY = {'LEFT': LEFT, 'RIGHT': RIGHT, 'UP': UP, 'DOWN': DOWN}


def here(b):
    raw = bytes(b.read(OBJ.BASE, OBJ.SIZE * 8))
    p = OBJ.player([OBJ.parse(raw, i) for i in range(8)])
    return (p['x'], p['y'])


def walk(b, px, py, nx, ny):
    tx, ty, face = W.side(px, py, nx, ny)
    print(f'  ({px},{py}) → ({tx},{ty}) に立って {face} を向く', flush=True)
    W.walk_to(lambda: here(b), lambda k: b.press(KEY[k], frames=18, after=14), tx, ty, limit=120)
    b.press(KEY[face], frames=4, after=10)


def flags(b, sb1, sb2, species):
    off, bit = D.bit_of(species)
    return {'owned': bool(b.read(sb2 + D.OWNED + off, 1)[0] & bit),
            'seen': bool(b.read(sb2 + D.SEEN + off, 1)[0] & bit),
            'seen1': bool(b.read(sb1 + D.SEEN1 + off, 1)[0] & bit),
            'seen2': bool(b.read(sb1 + D.SEEN2 + off, 1)[0] & bit)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--species', type=int, default=25)
    ap.add_argument('--level', type=int, default=5)
    ap.add_argument('--obj', type=int, default=0)
    a = ap.parse_args()
    errs = []
    with Bench() as b:
        b.to_field()
        sb1, sb2 = b.u32(D.SB1PTR), b.u32(D.SB2PTR)
        raw = bytes(b.read(OBJ.BASE, OBJ.SIZE * 8))
        objs = [OBJ.parse(raw, i) for i in range(8)]
        OBJ.show(objs)
        me = OBJ.player(objs)
        tgt = next((o for o in OBJ.npcs(objs) if o['id'] == a.obj), None) if a.obj else OBJ.nearest(objs)
        if me is None or tgt is None:
            print('不合格: 主人公か NPC が見つからない'); return 1
        walk(b, me['x'], me['y'], tgt['x'], tgt['y'])
        # マップをまたぐと SaveBlock が引っ越すので、歩いたあとに読み直す
        sb1, sb2 = b.u32(D.SB1PTR), b.u32(D.SB2PTR)
        raw = bytes(b.read(OBJ.BASE, OBJ.SIZE * 8))
        objs = [OBJ.parse(raw, i) for i in range(8)]
        me = OBJ.player(objs)
        tgt2 = next((o for o in OBJ.npcs(objs) if o['id'] == tgt['id']), None)
        if me is None or tgt2 is None or (me['map_num'], me['map_group']) != (tgt['map_num'], tgt['map_group']):
            print(f'不合格: 歩いている間にマップが変わった（いま {me}）'); return 1
        if abs(me['x'] - tgt2['x']) + abs(me['y'] - tgt2['y']) != 1:
            print(f'不合格: NPC のとなりに立てていない（主人公 {me["x"]},{me["y"]} / NPC {tgt2["x"]},{tgt2["y"]}）')
            return 1
        n0 = b.read(RS.PARTY_COUNT, 1)[0]
        before = flags(b, sb1, sb2, a.species)
        print(f'SB1 {sb1:08X}／手持ち {n0} 匹／図鑑 {before}', flush=True)
        b.write(RS.SPECIAL_VAR_RESULT, bytes(2))
        mod = NPC.build(launch=False, tag='emu_give')      # 走ったか分かるように印を立てる
        b.write(NPC.BASE, mod); b.write(NPC.MARK, bytes(4))
        omod = ON.build()
        b.write(ON.BASE, omod)
        script = RS.talk(sb1, text=TEXT,
                         asm=[NPC.BASE | 1, RS.givemon(a.species, a.level), ON.BASE | 1])
        blk = RS.build(script, tgt2['map_group'], tgt2['map_num'], tgt2['id'])
        b.write(sb1 + RS.OFF_SUM, blk)
        print(f'NPC {tgt2["id"]} に {len(script)} バイトのスクリプトを結びつけた', flush=True)
        b.press(KEY['DOWN'], frames=4, after=10)
        b.press(A, frames=8, after=90)
        b.run(1.0)
        print(f'  話しかけた直後の見出し: {bytes(b.read(sb1 + RS.OFF_HDR, 4)).hex(" ")}', flush=True)
        for _ in range(5):
            b.press(A, frames=8, after=60)
        b.run(1.5)
        hdr = bytes(b.read(sb1 + RS.OFF_HDR, 4))
        print(f'  RamScript の見出し: {hdr.hex(" ")}（00 なら 1 回きりの仕掛けが効いた）', flush=True)
        if hdr[0] == 0x33:
            errs.append('RamScript が消えていない（何度でも配れてしまう）')
        print(f'  印 {b.u32(NPC.MARK) & 0xFF:02X}（5A ならスクリプトが走った）', flush=True)
        res = int.from_bytes(bytes(b.read(RS.SPECIAL_VAR_RESULT, 2)), 'little')
        n1 = b.read(RS.PARTY_COUNT, 1)[0]
        after = flags(b, sb1, sb2, a.species)
        where = {0: '手持ち', 1: 'ボックス', 2: '入らなかった'}.get(res, f'不明 {res}')
        print(f'結果 {res}（{where}）／手持ち {n0} → {n1}', flush=True)
        print(f'図鑑 {after}', flush=True)
        if res == 0:
            got = bytes(b.read(RS.PARTY + (n1 - 1) * 100, 80))
            d = P.decode(got)
            print(f'  入った 1 匹: 種族 {d["species"]}／レベルの経験値 {d["exp"]}'
                  f'／検査値 {"合う" if d["ok"] else "合わない"}', flush=True)
            if d['species'] != a.species:
                errs.append('入った種族が違う')
            if n1 != n0 + 1:
                errs.append('手持ちの数が増えていない')
        elif res != 1:
            errs.append(f'配れなかった（結果 {res}）')
        if not all(after.values()):
            errs.append('図鑑の旗が 4 か所そろっていない')
    print('合格' if not errs else '不合格:\n  ' + '\n  '.join(errs))
    return 1 if errs else 0


if __name__ == '__main__':
    sys.exit(main())
