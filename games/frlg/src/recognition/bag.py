"""バッグの画面を読む（実機 2026-12-09 で確かめた GBA の座標。scripts/bag_tool.py から移した）

- 右の一覧に 6 行（行の中心 y = 18 + 16*i）。名前は x 97〜190、個数は「×」の右の小さな数字（x 210〜232）。
  左の ▶ が選んでいる行。最後の行は「とじる」。ポケットは 左右 で切り替わり、端で止まる（どうぐ が左端）
- 道具を選ぶと右下に小メニュー（行の中心 y = 98, 114, 130, 146）
- ball_choice: 戦闘でボールを投げる前に、選んでいる行が投げてよいボールか・数が記録と合うかを決める
"""
import numpy as np

from recognition import hpdigits, menus, ocr

ROW_Y = [18 + 16 * i for i in range(6)]
NAME_X = (97, 190)
COUNT_X = (210, 232)
ARROW_X = (88, 99)
CTX_Y = (98, 114, 130, 146)

def _norm(s):
    return (s or "").replace(" ", "").replace("?", "")


def read_count(gba, yc):
    y0 = yc - 2
    x0 = COUNT_X[0] - 12
    band = gba[y0 - 3:y0 + 10, x0:COUNT_X[1]]
    m = np.zeros(gba.shape[:2], bool)
    m[y0 - 3:y0 + 10, x0:COUNT_X[1]] = ocr.fg_mask(band)
    best = None
    for yy in (y0 - 1, y0, y0 + 1):
        # 2 けたの数（×30）の上のけたは COUNT_X の左の端より少し左から始まる（2026-12-10 実機 戦闘中のバッグ）。
        # 3 けた（×901）は x 200 から始まり、「×」は x 193〜197 に寄る（2026-12-10 実機）。
        # 2 けたの窓（x 206〜）と 3 けたの窓（x 199〜）で読み、けたの多い方を採る
        for xa in (COUNT_X[0] - 4, COUNT_X[0] - 11):
            t, s = hpdigits.read_digits(m, yy, xa, COUNT_X[1])
            if t and t.isdigit() and s >= 0.8 and (best is None or (len(t), s) > (len(best[0]), best[1])):
                best = (t, s)
    return int(best[0]) if best else None


def bag_screen(gba):
    """バッグの一覧が開いていれば {"rows": [(名前, 個数), ...], "cursor": 行, "names": [...]}、無ければ None"""
    rows, cursor = [], None
    for i, yc in enumerate(ROW_Y):
        t, s = menus.read_dark_line(gba, NAME_X[0], NAME_X[1], yc)
        if s < 0.75 or not _norm(t):
            rows.append(("", None))
            continue
        rows.append((_norm(t), read_count(gba, yc)))
        a, sa = menus.read_dark_line(gba, ARROW_X[0], NAME_X[1], yc)
        if a.startswith("▶") and sa >= 0.7:
            cursor = i
    names = [r[0] for r in rows if r[0]]
    if len(names) < 1:
        return None
    if not any(r[1] is not None for r in rows) and "とじる" not in names:
        return None
    return {"rows": rows, "cursor": cursor, "names": names}


def bag_any(gba):
    """バッグが開いているか（どのポケットでも）。たいせつなもの は個数が無く bag_screen では分からないので、
    一覧の行（x 88〜215）が 3 行以上はっきり読め、どれかに ▶ があるかでも見る"""
    if bag_screen(gba):
        return True
    good, arrow = 0, False
    for yc in ROW_Y:
        t, sc = menus.read_dark_line(gba, 88, 215, yc)
        t = _norm(t)
        if sc >= 0.9 and len(t) >= 2:
            good += 1
            arrow = arrow or t.startswith("▶")
    return good >= 3 and arrow


def item_menu(gba):
    """道具の小メニュー（つかう/…/やめる）。{"items": [...], "cursor": i} または None"""
    items = []
    for yc in CTX_Y:
        t, s = menus.read_dark_line(gba, 182, 232, yc)
        items.append(_norm(t) if s >= 0.8 else "")
    while items and not items[0]:
        items.pop(0)
    if not items or items[-1] != "やめる" or "つかう" not in items:
        return None
    off = len(CTX_Y) - len(items)
    cur = None
    cands = []
    for i, yc in enumerate(CTX_Y[off:]):
        a, sa = menus.read_dark_line(gba, 168, 232, yc)
        # 戦闘中の小メニューでは ▶ の前に枠の線を 1 文字に読むことがある（2026-12-10 実機: 'N▶つかう'）。
        # ただし 2 文字目まで許すと、フィールドの小メニューで別の行の字を ▶ と読んで取り違えた（2026-12-10 実機:
        # つかう にいるのに もたせる と読んだ）。先頭が ▶ の行を先に、同じなら読みの良い行を選ぶ
        if "▶" in a[:2]:
            cands.append((a.index("▶"), -sa, i))
    if cands:
        cur = min(cands)[2]
    return {"items": items, "cursor": cur}



ALLOWED_BALLS = ("モンスターボール",)          # 投げてよいボール（記録 balls が数えているのはこれだけ）
FORBIDDEN_BALLS = ("マスターボール",)          # 決して投げない


def ball_name(name):
    """一覧の名前 → ボールの名前（末尾の欠片を許す）。ボールでなければ そのまま"""
    n = _norm(name)
    for b in ALLOWED_BALLS + FORBIDDEN_BALLS + ("スーパーボール", "ハイパーボール", "サファリボール", "ネットボール",
                                                 "ダイブボール", "ネストボール", "リピートボール", "タイマーボール",
                                                 "ゴージャスボール", "プレミアボール"):
        if n.startswith(b) and len(n) - len(b) <= 2:
            return b
    return n


def ball_choice(bs, recorded=None):
    """ボールのポケットの一覧（bag_screen の結果）から、次にすることを決める。
    ("ok", 名前, 個数) / ("move", 押すボタン, 回数) / ("stop", 理由)。
    - 選んでいる行がマスターボールなど許していないボール・読めない → 許したボールの行へ動かす（無ければ stop）
    - 個数が読めない → stop
    - 記録の数（recorded）と画面の数が違う → ("ok", …) を返す（呼ぶ側が読み直して画面の数に合わせる）"""
    if not bs or bs.get("cursor") is None:
        return ("stop", "ボールのポケットの一覧・カーソルが読めない")
    rows = bs["rows"]
    cur = bs["cursor"]
    names = [ball_name(r[0]) if r[0] else "" for r in rows]
    if names[cur] in ALLOWED_BALLS:
        cnt = rows[cur][1]
        if cnt is None:
            return ("stop", f"{names[cur]} の個数が読めない")
        if cnt <= 0:
            return ("stop", f"{names[cur]} の個数が {cnt}")
        return ("ok", names[cur], cnt)
    ok_rows = [i for i, n in enumerate(names) if n in ALLOWED_BALLS]
    if not ok_rows:
        return ("stop", f"ボールのポケットに投げてよいボールが見えない（選んでいる行: {names[cur] or '読めない'}、一覧: {[n for n in names if n]}）")
    k = min(ok_rows, key=lambda i: abs(i - cur))
    return ("move", "DOWN" if k > cur else "UP", abs(k - cur))
