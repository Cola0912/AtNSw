"""実機: 解放した RamScript に独自スクリプトを置き、NPC に話しかけて動かす（優先順位 7）。

  python frlg_debug_system/tests/device/run_device_npc.py --obj 1
  python frlg_debug_system/tests/device/run_device_npc.py --obj 1 --walk   （看護師まで歩く）
  python frlg_debug_system/tests/device/run_device_npc.py --clear          （元に戻す）

話しかけたときに
  1. 「でばっぐシステム／おきてるよ」と出す（msgbox）
  2. 区画 D の飛び台を呼ぶ（callasm）→ 印 0x5A が立つ
"""
import argparse
import sys
import time
from pathlib import Path

SYS = Path(__file__).resolve().parents[2]
GAME = SYS.parent
sys.path[:0] = [str(SYS / 'tools' / 'installer'), str(GAME / 'scripts'), str(GAME / 'src')]
import boot  # noqa: E402
import box_ace  # noqa: E402
import fastio  # noqa: E402
import install_npc as NPC  # noqa: E402
import modules  # noqa: E402
import objects as OBJ  # noqa: E402
import ramscript as RS  # noqa: E402
import walk as W  # noqa: E402
from dump_rom import fnv  # noqa: E402

MARK = NPC.MARK
TEXT = 'でばっぐシステム\nおきてるよ'


def shot(io, name):
    import cv2
    p = GAME / 'logs' / 'npc'
    p.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(p / f'{name}.png'), io.src.frame())


DIRS = {'LEFT': (-1, 0), 'RIGHT': (1, 0), 'UP': (0, -1), 'DOWN': (0, 1)}


def step(io, key, n=1):
    for _ in range(n):
        io.pad.d.press(key, ms=110, wait=True)
        time.sleep(0.28)


def walk_to(io, px, py, nx, ny, order='vh', log=print):
    """NPC のとなりまで歩いて、その NPC の方を向く。

    v2 を閉じている間は位置を読めないので、何もない床を通る前提で押し切る（開ループ）。
    うまくいったかは写真と印で確かめる。order で縦横の順番を変えられる。
    """
    tx, ty, face = W.side(px, py, nx, ny)
    log(f'  ({px},{py}) → ({tx},{ty}) に立って {face} を向く')
    moves = [('DOWN' if ty > py else 'UP', abs(ty - py)), ('RIGHT' if tx > px else 'LEFT', abs(tx - px))]
    if order == 'hv':
        moves.reverse()
    for key, n in moves:
        step(io, key, n)
    io.pad.d.press(face, ms=90, wait=True)
    time.sleep(0.5)
    shot(io, 'before_talk')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--obj', type=int, default=0, help='NPC の番号（0 なら近い NPC を選ぶ）')
    ap.add_argument('--walk', action='store_true')
    ap.add_argument('--order', default='vh', choices=('vh', 'hv'), help='縦横どちらから歩くか')
    ap.add_argument('--clear', action='store_true', help='RamScript を消して元に戻す')
    ap.add_argument('--no-text', action='store_true', help='文章を出さず callasm だけ')
    ap.add_argument('--launch', action='store_true', help='飛び台からセーブの stage1 を呼ぶ版にする')
    a = ap.parse_args()

    io = box_ace.Io(note='独自 NPC')
    try:
        h = boot.open_v2_module(io)
        sb1, mg, mn = RS.read_location(h)
        print(f'SB1 {sb1:08X}／マップ {mg}-{mn}', flush=True)
        objs = OBJ.read_all(h)
        OBJ.show(objs)
        me, target = OBJ.player(objs), OBJ.nearest(objs)
        if a.obj == 0:
            if target is None:
                print('不合格: 近くに NPC がいない'); h.exit(); return 1
            a.obj = target['id']
            print(f'  いちばん近い NPC {a.obj} を使う', flush=True)
        if a.clear:
            fastio.ensure(h)
            fastio.send(io, h, sb1 + RS.OFF_SUM, bytes(8))
            print('RamScript の見出しと検査値を消した（話しかけても元の NPC に戻る）', flush=True)
            h.exit(); return 0

        mod = NPC.build(launch=a.launch, tag='dev_l' if a.launch else 'dev')
        fastio.ensure(h)
        fastio.send(io, h, NPC.BASE, mod)
        got = h.hash(NPC.BASE, len(mod))
        print(f'飛び台 {len(mod)} バイト → {NPC.BASE:08X}（{"一致" if got == fnv(mod) else "不一致"}）', flush=True)
        h.write(MARK, bytes(4), bytes(h.dump(MARK, 4)))

        script = RS.talk(sb1, text=None if a.no_text else TEXT, asm=NPC.BASE | 1)
        ok, blk = RS.install(io, h, script, a.obj)
        if not ok:
            print('不合格: RamScript が書けていない'); h.exit(); return 1
        print(f'スクリプト {len(script)} バイト: {script[:14].hex(" ")} …', flush=True)
        h.exit()
        time.sleep(1.0)
        boot.to_field(io, n=4)          # v2 を閉じた拍子にヘルプや会話が開くことがある

        if a.walk:
            tgt = next((o for o in OBJ.npcs(objs) if o['id'] == a.obj), None)
            if tgt is None or me is None:
                print('歩けない（NPC か主人公が見つからない）', flush=True)
            else:
                tx, ty, face = W.side(me['x'], me['y'], tgt['x'], tgt['y'])
                print(f'  ({me["x"]},{me["y"]}) → ({tx},{ty}) に立って {face} を向く', flush=True)
                px, py = me['x'], me['y']
                for i in range(4):
                    if (px, py) == (tx, ty):
                        break
                    moves = [('DOWN' if ty > py else 'UP', abs(ty - py)),
                             ('RIGHT' if tx > px else 'LEFT', abs(tx - px))]
                    if a.order == 'hv':
                        moves.reverse()
                    for key, n in moves:
                        if n:
                            step(io, key, n + (1 if i == 0 else 0))   # 1 回目は向き直りで 1 歩損する
                    h = boot.open_v2_module(io)                        # 位置を読み直す
                    p = OBJ.player(OBJ.read_all(h))
                    h.exit(); time.sleep(0.8)
                    boot.to_field(io, n=4)
                    px, py = p['x'], p['y']
                    print(f'  いま ({px},{py})', flush=True)
                io.pad.d.press(face, ms=90, wait=True)
                time.sleep(0.5)
                shot(io, 'before_talk')
                if (px, py) != (tx, ty):
                    print('  立ち位置が合っていないが、そのまま話しかけてみる', flush=True)
        io.pad.d.press('A', ms=120, wait=True); time.sleep(1.8)
        shot(io, 'talk1')
        for _ in range(3):
            io.pad.d.press('A', ms=120, wait=True); time.sleep(1.2)
        shot(io, 'talk2')

        if a.launch:
            from hexpad2_io import Hexpad2, Hexpad2Error
            time.sleep(1.0)
            try:
                h = Hexpad2(io); h.read()
                print('話しかけただけで v2 が開いた（NPC が起動ボタンになった）', flush=True)
                mark = int.from_bytes(bytes(h.dump(MARK, 4)), 'little')
                print(f'印 {mark:08X}', flush=True)
                h.exit()
                return 0 if (mark & 0xFF) == 0x5A else 1
            except Hexpad2Error as e:
                print(f'v2 は開かなかった: {e}', flush=True)
        h = boot.open_v2_module(io)
        mark = int.from_bytes(bytes(h.dump(MARK, 4)), 'little')
        print(f'印 {mark:08X}（0x5A なら NPC から呼ばれた）', flush=True)
        h.exit()
        return 0 if (mark & 0xFF) == 0x5A else 1
    finally:
        io.close()


if __name__ == '__main__':
    sys.exit(main())
