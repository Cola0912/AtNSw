"""エミュレーター: 独自 NPC の通し試験（RamScript に置いたスクリプトを NPC が実行する）。

  python frlg_debug_system/tests/emu/run_emu_npc.py

ACE は使わず、台から直接 RAM に書いて確かめる（実機の前の最終確認）。
  1. 区画 D に飛び台を置く
  2. SB1 の RamScript に「文章を出す → callasm」スクリプトを置く
  3. その NPC のところまで歩いて A
  4. 印 0x5A が立ち、画面に文章が出ていること
"""
import sys
from pathlib import Path

SYS = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(SYS / 'tools' / 'emu'), str(SYS / 'tools' / 'installer'), str(SYS / 'tests' / 'harness')]
import install_npc as NPC  # noqa: E402
import objects as OBJ  # noqa: E402
import ramscript as RS  # noqa: E402
import walk as W  # noqa: E402
from bench import A, Bench, DOWN, LEFT, RIGHT, UP  # noqa: E402

TEXT = 'でばっぐシステム\nおきてるよ'
KEY = {'LEFT': LEFT, 'RIGHT': RIGHT, 'UP': UP, 'DOWN': DOWN}


def here(b):
    raw = bytes(b.read(OBJ.BASE, OBJ.SIZE * 8))
    p = OBJ.player([OBJ.parse(raw, i) for i in range(8)])
    return (p['x'], p['y'])


def walk(b, px, py, nx, ny):
    tx, ty, face = W.side(px, py, nx, ny)
    print(f'  ({px},{py}) → ({tx},{ty}) に立って {face} を向く', flush=True)
    ok = W.walk_to(lambda: here(b), lambda k: b.press(KEY[k], frames=18, after=14), tx, ty, limit=120)
    print(f'  いま {here(b)}', flush=True)
    b.press(KEY[face], frames=4, after=10)
    return ok


def main(obj=0):
    mod = NPC.build(launch=False, tag='emu_npc')
    errs = []
    with Bench() as b:
        b.to_field()
        sb1 = b.u32(0x03004238)
        raw = bytes(b.read(OBJ.BASE, OBJ.SIZE * 8))
        objs = [OBJ.parse(raw, i) for i in range(8)]
        OBJ.show(objs)
        me = OBJ.player(objs)
        tgt = next((o for o in OBJ.npcs(objs) if o['id'] == obj), None) if obj else OBJ.nearest(objs)
        if me is None or tgt is None:
            print('不合格: 主人公か NPC が見つからない'); return 1
        b.write(NPC.BASE, mod)
        b.write(NPC.MARK, bytes(4))
        script = RS.talk(sb1, text=TEXT, asm=NPC.BASE | 1)
        blk = RS.build(script, tgt['map_group'], tgt['map_num'], tgt['id'])
        b.write(sb1 + RS.OFF_SUM, blk)
        print(f'NPC {tgt["id"]} に {len(script)} バイトのスクリプトを結びつけた', flush=True)
        walk(b, me['x'], me['y'], tgt['x'], tgt['y'])
        b.press(A, frames=8, after=90)
        b.run(1.0)
        waiting = b.u32(NPC.MARK) & 0xFF
        print(f'  文章の途中: 印 {waiting:02X}（文章を出していれば、まだ 00 のはず）', flush=True)
        for _ in range(3):                      # 文章を送って閉じる
            b.press(A, frames=8, after=50)
        b.run(1.0)
        mark = b.u32(NPC.MARK) & 0xFF
        print(f'印 {mark:02X}（5A なら callasm が動いた）', flush=True)
        if mark != 0x5A:
            errs.append('callasm が動いていない')
        hdr = bytes(b.read(sb1 + RS.OFF_HDR, 4))
        print(f'RamScript の見出し: {hdr.hex(" ")}', flush=True)
        if hdr[0] != 0x33:
            errs.append('RamScript が消された（検査値が合っていない）')
    print('合格' if not errs else '不合格:\n  ' + '\n  '.join(errs))
    return 1 if errs else 0


if __name__ == '__main__':
    sys.exit(main(int(sys.argv[1]) if len(sys.argv) > 1 else 0))
