"""実機で NPC のとなりまで歩く。

v2 を閉じている間は座標を読めないので、押し切ってから開いて読み直す（数歩ずつの半開ループ）。
`walk.py` は座標をいつでも読める前提（エミュレーター）なので、実機ではこちらを使う。
"""
import time

import boot
import objects as OBJ
import walk as W


def step(io, key, n=1, ms=110, gap=0.28):
    for _ in range(n):
        io.pad.d.press(key, ms=ms, wait=True)
        time.sleep(gap)


def approach(io, me, target, order='vh', rounds=4, log=print):
    """主人公を target のとなりまで歩かせて、target の方を向かせる。

    me / target は objects.read_all() の 1 要素。戻り値は (着いたか, 立ち位置)。
    数歩押すごとに v2 を開いて座標を読み直し、ずれていれば残りを押し直す。
    """
    tx, ty, face = W.side(me['x'], me['y'], target['x'], target['y'])
    log(f'  ({me["x"]},{me["y"]}) → ({tx},{ty}) に立って {face} を向く')
    px, py = me['x'], me['y']
    for i in range(rounds):
        if (px, py) == (tx, ty):
            break
        moves = [('DOWN' if ty > py else 'UP', abs(ty - py)),
                 ('RIGHT' if tx > px else 'LEFT', abs(tx - px))]
        if order == 'hv':
            moves.reverse()
        for key, n in moves:
            if n:
                step(io, key, n + (1 if i == 0 else 0))   # 1 回目は向き直りで 1 歩損する
        h = boot.open_v2_module(io)
        p = OBJ.player(OBJ.read_all(h))
        h.exit()
        time.sleep(0.8)
        boot.to_field(io, n=4)
        px, py = p['x'], p['y']
        log(f'  いま ({px},{py})')
    io.pad.d.press(face, ms=90, wait=True)
    time.sleep(0.5)
    return (px, py) == (tx, ty), (px, py)
