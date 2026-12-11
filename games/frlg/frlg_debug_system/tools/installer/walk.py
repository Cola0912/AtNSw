"""NPC のとなりまで歩く。地図は持っていないので、ぶつかった所を壁として覚えながら進む。

read_pos()  … いまの (x, y)
step(key)   … 'LEFT'/'RIGHT'/'UP'/'DOWN' を 1 歩ぶん押す

向きが違うときの 1 回目は向きを変えるだけなので、同じ向きを 2 回押して動かなければ壁とみなす。
分かっている壁を避けて幅優先で道を引き直すので、行き止まりでも回り込める。
"""
from collections import deque

DELTA = {'LEFT': (-1, 0), 'RIGHT': (1, 0), 'UP': (0, -1), 'DOWN': (0, 1)}


def side(px, py, nx, ny):
    """NPC のとなりで、主人公に近い側の立ち位置と、そこで向く方向"""
    if abs(px - nx) >= abs(py - ny):
        return (nx + (1 if px > nx else -1), ny, 'LEFT' if px > nx else 'RIGHT')
    return (nx, ny + (1 if py > ny else -1), 'UP' if py > ny else 'DOWN')


def plan(start, goal, walls, span=24):
    """分かっている壁だけ避けて、幅優先で最初の 1 手を決める"""
    lo = (min(start[0], goal[0]) - span, min(start[1], goal[1]) - span)
    hi = (max(start[0], goal[0]) + span, max(start[1], goal[1]) + span)
    q, came = deque([start]), {start: None}
    while q:
        cur = q.popleft()
        if cur == goal:
            break
        for k, (dx, dy) in DELTA.items():
            nxt = (cur[0] + dx, cur[1] + dy)
            if nxt in came or (cur, k) in walls:
                continue
            if not (lo[0] <= nxt[0] <= hi[0] and lo[1] <= nxt[1] <= hi[1]):
                continue
            came[nxt] = (cur, k)
            q.append(nxt)
    if goal not in came:
        return None
    cur, first = goal, None
    while came[cur] is not None:
        cur, first = came[cur]
    return first


def walk_to(read_pos, step, tx, ty, limit=60, log=print):
    """(tx, ty) まで歩く。着いたら True"""
    walls = set()
    p = read_pos()
    for _ in range(limit):
        if p == (tx, ty):
            return True
        k = plan(p, (tx, ty), walls)
        if k is None:
            log(f'  ({p[0]},{p[1]}) から道がない')
            return False
        step(k)
        q = read_pos()
        if q == p:
            step(k)                       # 1 回目は向きを変えただけかもしれない
            q = read_pos()
        if q == p:
            walls.add((p, k))
        p = q
    log(f'  歩数が足りない（いま {p}）')
    return p == (tx, ty)
