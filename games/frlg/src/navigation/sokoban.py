"""かいりきの岩押し（チャンピオンロード）の解き方を探す。

pokefirered の当たり判定どおりに、主人公の 1 歩・岩の 1 押しを幅優先で探す（2026-12-13）。
- 主人公・岩が入れるマス: 当たり判定 0、北が壁のマス（MB_IMPASSABLE_NORTH）へ南から入らない・そこから北へ出ない、
  高さが合う（IsElevationMismatchAt: 今の高さ 0 なら何でも、行き先の高さ 0/15 なら何でも）、ほかの物がいない
- 岩を押すと岩だけが 1 マス動き、主人公はその場に残る（field_player_avatar.c TryPushBoulder）
- 岩が床のスイッチ（MB_STRENGTH_BUTTON）に乗るとその座標イベントの台本が動く
  （field_control_avatar.c HandleBoulderActivateVictoryRoadSwitch）
- 岩が穴（MB_FALL_WARP）に入ると消え、下の階の岩が現れる（HandleBoulderFallThroughHole）
戻り値の手順は文字列: U/D/L/R は歩く 1 歩、u/d/l/r は岩を押す 1 押し（その方向を向いて押す）
"""
from collections import deque

MB_STRENGTH_BUTTON = 0x20
MB_IMPASSABLE_NORTH = 0x32
MB_FALL_WARP = 0x66
DIRS = {"U": (0, -1), "D": (0, 1), "L": (-1, 0), "R": (1, 0)}


def _enter_ok(m, blocked, elev_obj, fx, fy, tx, ty, d, fall_ok=False):
    if not m.inside(tx, ty) or (tx, ty) in blocked:
        return False
    if fall_ok and int(m.behavior[ty, tx]) == MB_FALL_WARP:
        return True                     # 穴へは当たり判定を見ずに押せる（TryPushBoulder）
    if d == "D" and int(m.behavior[ty, tx]) == MB_IMPASSABLE_NORTH:
        return False
    if d == "U" and int(m.behavior[fy, fx]) == MB_IMPASSABLE_NORTH:
        return False
    te = int(m.elevation[ty, tx])
    if elev_obj not in (0, 15) and te not in (0, 15) and te != elev_obj:
        return False
    return True


def _elev(m, cur, x, y):
    # ObjectEventUpdateElevation: 行き先の高さが 15 なら今の高さのまま、それ以外（0 を含む）はその高さになる。
    # 高さ 0（岩の階段など）に乗ると次はどの高さへも進める（2026-12-13 0 でも前の高さのままにしていて、
    # チャンピオンロード 3F の台地から階段 (25,7) を下りられず、穴へ岩を落とす解き方が見つからなかった）
    te = int(m.elevation[y, x])
    return cur if te == 15 else te


def solve(m, start, boulders, others, closed=(), opened=(), targets=(), max_states=4_000_000, reach=()):
    """m: World のマップ。start: (x, y)。boulders: [(x, y)]。others: 動かない物のマス。
    closed / opened: 台本で塞がる・開くマス（(x, y)）。targets: 岩を入れたいマス（スイッチ・穴）。
    reach: 主人公が着きたいマス（道をふさぐ岩をどかして先へ行く。ルビーの道 B2F など。2026-12-13）。
    戻り値 (手順の文字列, 最後の岩の位置のリスト) か (None, None)"""
    H, W = m.collision.shape
    opened = set(opened)
    blocked = {(x, y) for y in range(H) for x in range(W) if m.collision[y, x] and (x, y) not in opened} | set(closed)
    others = set(others)
    targets = set(targets)
    holes = {t for t in targets if int(m.behavior[t[1], t[0]]) == MB_FALL_WARP}
    reach = {tuple(r) for r in reach}
    # 主人公はワープのマス（はしご・穴・出入口）に乗らない。乗ると別のマップへ運ばれる
    # （2026-12-13 ルビーの道 B3F: はしご (1,4) を通る手順を出し、B2F へ戻った）
    # 矢印のワープ（MB_EAST/WEST/NORTH/SOUTH_ARROW_WARP 0x62〜0x65。出入口の下の段）はその向きに歩いたときだけ働くので、
    # 横切るのはよい（チャンピオンロード 1F の入口 (11,20) を横切る手順がある）
    pwarp = {xy for xy in (getattr(m, "warps", None) or {})
             if xy not in reach and xy != tuple(start) and not 0x62 <= int(m.behavior[xy[1], xy[0]]) <= 0x65}
    arrow_dir = {0x62: "R", 0x63: "L", 0x64: "U", 0x65: "D"}
    parrow = {xy: arrow_dir[int(m.behavior[xy[1], xy[0]])] for xy in (getattr(m, "warps", None) or {})
              if 0x62 <= int(m.behavior[xy[1], xy[0]]) <= 0x65}
    pwarp |= {(x, y) for y in range(H) for x in range(W) if int(m.behavior[y, x]) == MB_FALL_WARP and (x, y) not in reach}
    sx, sy = start
    st0 = (sx, sy, int(m.elevation[sy, sx]), tuple(sorted(boulders)))
    prev = {st0: None}
    q = deque([st0])
    n = 0
    while q:
        st = q.popleft()
        n += 1
        if n > max_states:
            return None, None
        px, py, pe, bs = st
        if any(b in targets for b in bs) or (holes and len(bs) < len(st0[3])) or (px, py) in reach:
            path = []
            while prev[st]:
                st, mv = prev[st]
                path.append(mv)
            return "".join(reversed(path)), list(bs)
        bset = set(bs)
        for k, (dx, dy) in DIRS.items():
            tx, ty = px + dx, py + dy
            if (tx, ty) in others:
                continue
            if (tx, ty) in bset:
                bx, by = tx + dx, ty + dy
                be = int(m.elevation[ty, tx])
                if (bx, by) in bset or (bx, by) in others:
                    continue
                if not _enter_ok(m, blocked, be, tx, ty, bx, by, k, fall_ok=True):
                    continue
                if (bx, by) in holes:
                    nbs = tuple(sorted(b for b in bs if b != (tx, ty)))
                else:
                    nbs = tuple(sorted((b if b != (tx, ty) else (bx, by)) for b in bs))
                ns, mv = (px, py, pe, nbs), k.lower()
            else:
                if (tx, ty) in pwarp or k in (parrow.get((tx, ty)), parrow.get((px, py))) \
                        or not _enter_ok(m, blocked, pe, px, py, tx, ty, k):
                    continue
                ns, mv = (tx, ty, _elev(m, pe, tx, ty), bs), k
            if ns not in prev:
                prev[ns] = (st, mv)
                q.append(ns)
    return None, None


def simulate(moves, start, boulders):
    """手順を順にたどり、各手順のあとの (主人公の位置, 岩の位置) を返す（実行時の確かめ用）"""
    px, py = start
    bs = list(boulders)
    out = []
    for c in moves:
        dx, dy = DIRS[c.upper()]
        if c.islower():
            i = bs.index((px + dx, py + dy))
            bs[i] = (px + 2 * dx, py + 2 * dy)
        else:
            px, py = px + dx, py + dy
        out.append(((px, py), list(bs)))
    return out
