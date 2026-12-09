"""フィールドのメニュー画面を読む（START メニュー・手持ち画面・手持ちの小メニュー）。

座標は GBA の 240x160（localize.to_gba の画像）。実機の撮影（2026-12-06、トキワのポケモンセンター）で測った。
- START メニュー: 右上の白い枠。項目は ずかん / ポケモン / バッグ / (主人公の名前) / レポート / せってい / とじる
  （ずかんを持つ前は ずかん が無い）。カーソル ▶ は x 176..180、項目の中心 y = 15 + 15*i
- 手持ち画面: 左に先頭（大きい枠）、右に 2〜6 番目（横長の枠、上端 y = 13 + 24*(i-1)）。
  選んでいる枠は橙の縁。名前・レベルは小さい字形（pokefirered graphics/fonts/japanese_small.png、1マス 8x16）
- 手持ちの小メニュー: 右下の白い枠（下端 y=154）。項目の中心は 16 ずつ。カーソル ▶ は x 160..164
  項目は つよさをみる / ならびかえ / もちもの / やめる（覚えている「ひでんわざ」などがあると上に増える）

字形は pokefirered（分解して作り直されたソース）のフォント画像を使う。ゲームの画像は保存しない。
"""
from functools import lru_cache

import numpy as np
from PIL import Image

from recognition import names, ocr
from common.paths import PFR

START_ITEMS_FULL = ("ずかん", "ポケモン", "バッグ", "NAME", "レポート", "せってい", "とじる")
PARTY_ACTIONS = ("つよさをみる", "ならびかえ", "もちもの", "やめる")

# ---------- 共通 ----------


def _bright(gba):
    return gba.astype(np.int32).mean(axis=2)


def read_dark_line(gba, x0, x1, yc, min_score=0.6):
    """白地に濃い字の1行（メニューの項目）を読む。yc: 行の中心。戻り値 (文字列, スコア)"""
    y0, y1 = yc - 8, yc + 8
    m = np.zeros((y1 - y0, gba.shape[1]), dtype=bool)
    m[:, x0:x1] = ocr.fg_mask(gba[y0:y1, x0:x1])
    r = ocr.fit_line(m, (x0, x1), fonts=("normal",), y_range=range(0, y1 - y0 - ocr.GLYPH_H + 1))
    if r is None:
        return "", 0.0
    sc, _font, _p, _x, _y, cells = r
    text = "".join(ch if (ch == " " or s >= min_score) else "?" for ch, s in cells).strip()
    return text, round(float(sc), 3)


def _arrow_rows(gba, x0, x1, y0, y1, dark=120):
    """▶ の行の範囲（枠の白地の中の、x0..x1 の濃い画素の行）。無ければ None"""
    br = _bright(gba[y0:y1, x0:x1])
    rows = np.nonzero((br < dark).sum(axis=1) >= 1)[0]
    if len(rows) < 4:
        return None
    # いちばん長く続く行のかたまり
    best, cur = None, [rows[0]]
    for r in rows[1:]:
        if r == cur[-1] + 1:
            cur.append(r)
        else:
            if best is None or len(cur) > len(best):
                best = cur
            cur = [r]
    if best is None or len(cur) > len(best):
        best = cur
    if not 5 <= len(best) <= 13:
        return None
    return y0 + best[0], y0 + best[-1]


# ---------- START メニュー ----------
START_PANEL = (174, 4, 238, 116)


def start_menu(gba):
    """START メニューが開いていれば {"items": [...], "cursor": i, "cursor_text": ...}、無ければ None"""
    x0, y0, x1, y1 = START_PANEL
    br = _bright(gba[y0:y1, x0 + 8:x1])
    if (br > 190).mean() < 0.55:          # 白い枠が無い
        return None
    items = []
    for i in range(7):
        yc = 15 + 15 * i
        t, s = read_dark_line(gba, 181, 234, yc)
        items.append(t if s >= 0.8 else "")
    if sum(1 for t in items if t) < 4:
        return None
    ar = _arrow_rows(gba, 175, 182, y0, y1)
    cur = None
    if ar:
        yc = (ar[0] + ar[1]) / 2
        cur = int(round((yc - 15) / 15))
        if not 0 <= cur < 7:
            cur = None
    return {"items": items, "cursor": cur, "cursor_text": items[cur] if cur is not None else None}


# ---------- 手持ちの小メニュー ----------
SUBMENU = (157, 40, 238, 155)


def party_submenu(gba):
    """手持ち画面の小メニュー（つよさをみる…）。{"items": [...], "cursor": i} または None"""
    x0, y0, x1, y1 = SUBMENU
    items, centers = [], []
    yc = 145
    while yc > y0:
        t, s = read_dark_line(gba, 166, 234, yc)
        if s < 0.8 or not t:
            break
        items.insert(0, t)
        centers.insert(0, yc)
        yc -= 16
    if not items or items[-1] != "やめる":
        return None
    ar = _arrow_rows(gba, 159, 166, centers[0] - 8, 155)
    cur = None
    if ar:
        c = (ar[0] + ar[1]) / 2
        cur = min(range(len(centers)), key=lambda i: abs(centers[i] - c))
        if abs(centers[cur] - c) > 5:
            cur = None
    return {"items": items, "cursor": cur, "cursor_text": items[cur] if cur is not None else None}


# ---------- 手持ち画面 ----------
MAIN_BOX = (6, 25, 90, 78)
MAIN_NAME = (39, 35)      # 名前の1マス目の左上（字形の表の 8x16 のマス）
MAIN_LEVEL_Y = 46
MAIN_HP_BAR = (32, 60, 80, 63)
MAIN_GENDER = (70, 46, 82, 58)


def right_box(i):
    """2〜6 番目（i=1..5）の枠 (x0, y0, x1, y1)"""
    t = 13 + 24 * (i - 1)
    return 95, t - 2, 239, t + 20


def _right_parts(i, t=None):
    t = 13 + 24 * (i - 1) if t is None else t
    return {"name": (128, t - 1), "level_y": t + 8, "level_x": (130, 160), "hp_bar": (184, t + 6, 232, t + 9),
            "gender": (158, t + 8, 170, t + 20), "hp_label": (168, t + 3, 184, t + 11),
            "box": (95, t - 2, 239, t + 20)}


def _left_parts(top):
    """左の大きい枠（窓の上端 top）の各部。1 匹並びの先頭は top=24（MAIN_BOX などと同じ）"""
    return {"box": (6, top + 1, 90, top + 54), "name": (39, top + 11), "level_y": top + 22, "level_x": (44, 70),
            "hp_bar": (32, top + 36, 80, top + 39), "gender": (70, top + 22, 82, top + 34),
            "hp_label": (19, top + 34, 30, top + 40)}


# ダブルバトルの手持ち画面（pokefirered sDoublePartyMenuWindowTemplate）: 左に 2 つ（窓の上端 8・64）、右に 4 つ（8・40・72・104）。
# 1 匹並び（sSinglePartyMenuWindowTemplate）は 左に 1 つ（24）、右に 5 つ（8・32・56・80・104）
def _layout_parts(layout):
    if layout == "double":
        return [_left_parts(8), _left_parts(64)] + [_right_parts(0, t=13 + 32 * k) for k in range(4)]
    return [_left_parts(24)] + [_right_parts(i) for i in range(1, 6)]


def _tag_px(gba, rect):
    x0, y0, x1, y1 = rect
    lab = gba[y0:y1, x0:x1].astype(int)
    return int(((lab[..., 2] > 170) & (lab[..., 1] > 110) & (lab[..., 0] < 110)).sum())


def party_layout(gba):
    """手持ち画面の並び。"single"（左に 1 つ）/ "double"（ダブルバトル中: 左に 2 つ）。左の枠の「HP」の札（橙）の位置で決める。
    1 匹並びの先頭の札は y 59..63（実機 logs/party_sel0.png）。2 匹並びは窓が 16 上（43..47）と 40 下（99..103）"""
    single = _tag_px(gba, _left_parts(24)["hp_label"])
    double = max(_tag_px(gba, _left_parts(8)["hp_label"]), _tag_px(gba, _left_parts(64)["hp_label"]))
    return "double" if double >= 6 and double > single else "single"


@lru_cache(None)
def small_glyphs(kind="name"):
    """japanese_small の字形 [(文字, bool 16x8)]。kind: name（カタカナ・ー）/ digit（0-9 と /）"""
    f = np.array(Image.open(PFR / "graphics" / "fonts" / "japanese_small.png"))
    out = []
    for code, ch in ocr.charmap().items():
        if code == 0 or code >= 0xF0:
            continue
        if kind == "name" and not ("ァ" <= ch <= "ヶ" or ch in "ー♂♀"):
            continue
        if kind == "digit" and ch not in "0123456789/":
            continue
        r, c = code // 32, code % 32
        if r * 16 + 16 > f.shape[0]:
            continue
        g = f[r * 16:r * 16 + 16, c * 8:c * 8 + 8] == 1
        if g.sum() >= 2:
            out.append((ch, g))
    return out


def _text_mask(gba):
    """手持ち画面の白い字（影は濃い）"""
    return _bright(gba) > 190


def read_small(mask, x0, y0, n=5, kind="name", min_px=3):
    """小さい字形を 8 画素ごとに n 文字読む。空白のマスで止める。戻り値 (文字列, [スコア])"""
    G = small_glyphs(kind)
    text, scores = "", []
    for k in range(n):
        best = (0.0, None)
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                ya, xa = y0 + dy, x0 + 8 * k + dx
                m = mask[ya:ya + 16, xa:xa + 8]
                if m.shape != (16, 8) or m.sum() < min_px:
                    continue
                for ch, g in G:
                    u = (m | g).sum()
                    s = (m & g).sum() / u if u else 0.0
                    if s > best[0]:
                        best = (s, ch)
        if best[1] is None:
            break
        text += best[1]
        scores.append(round(float(best[0]), 2))
    return text, scores


def _cell_scores(mask, x0, y0, n, kind="name"):
    """マスごとに {文字: 一致度}（±1画素のずれの最大）と、そのマスに字があるか"""
    G = small_glyphs(kind)
    out, filled = [], []
    for k in range(n):
        sc = {}
        m0 = mask[y0:y0 + 16, x0 + 8 * k:x0 + 8 * k + 8]
        filled.append(m0.shape == (16, 8) and int(m0.sum()) >= 3)
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                ya, xa = y0 + dy, x0 + 8 * k + dx
                m = mask[ya:ya + 16, xa:xa + 8]
                if m.shape != (16, 8) or m.sum() < 3:
                    continue
                for ch, g in G:
                    u = (m | g).sum()
                    s = (m & g).sum() / u if u else 0.0
                    if s > sc.get(ch, 0.0):
                        sc[ch] = float(s)
        out.append(sc)
    return out, filled


def match_species_name(mask, x0, y0, n=6, candidates=None):
    """名前の欄を、ポケモンの名前の一覧と突き合わせる（1字ずつ読むより読み違えにくい）。
    戻り値 (名前, 種類, 平均の一致度, 2番目との差)。candidates: {日本語名: SPECIES_X}（既定は全種類）"""
    cands = candidates or names.species_by_jp()
    cells, filled = _cell_scores(mask, x0, y0, n)
    n_filled = 0
    for f in filled:
        if not f:
            break
        n_filled += 1
    ranked = []
    for jp, sid in cands.items():
        if not jp or len(jp) > n:
            continue
        s = sum(cells[k].get(ch, 0.0) for k, ch in enumerate(jp)) / len(jp)
        # 字のあるマスの数と名前の長さが違えば減点（性別の印などで1マス多く見えることはある）
        s -= 0.15 * max(0, n_filled - len(jp) - 1) + 0.25 * max(0, len(jp) - n_filled)
        ranked.append((s, jp, sid))
    if not ranked:
        return "", None, 0.0, 0.0
    ranked.sort(reverse=True)
    gap = ranked[0][0] - (ranked[1][0] if len(ranked) > 1 else 0.0)
    return ranked[0][1], ranked[0][2], round(ranked[0][0], 3), round(gap, 3)


def read_digits(mask, xa, xb, y0, thr=0.45):
    """幅の決まらない数字を、位置をずらしながら読む（レベル）。戻り値 (文字列, [スコア])"""
    G = small_glyphs("digit")
    cand = []
    for x in range(xa, xb):
        best = (0.0, None)
        for dy in (-1, 0, 1):
            m = mask[y0 + dy:y0 + dy + 16, x:x + 8]
            if m.shape != (16, 8) or m.sum() < 3:
                continue
            for ch, g in G:
                w = int(np.nonzero(g.any(axis=0))[0].max()) + 2
                mm, gg = m[:, :w], g[:, :w]
                u = (mm | gg).sum()
                s = (mm & gg).sum() / u if u else 0.0
                if s > best[0]:
                    best = (s, ch)
        cand.append((x, best[0], best[1]))
    picked = []
    for x, s, ch in sorted(cand, key=lambda t: -t[1]):
        if s < thr:
            break
        if any(abs(x - p[0]) < 5 for p in picked):
            continue
        picked.append((x, s, ch))
    picked.sort()
    return "".join(p[2] for p in picked), [round(float(p[1]), 2) for p in picked]


def _orange(gba):
    b, g, r = gba[..., 0].astype(int), gba[..., 1].astype(int), gba[..., 2].astype(int)
    return (r > 170) & (g > 60) & (g < 150) & (b < 100)


def _gender(gba, rect):
    x0, y0, x1, y1 = rect
    p = gba[y0:y1, x0:x1].astype(int)
    b, g, r = p[..., 0], p[..., 1], p[..., 2]
    male = ((b - r) > 120) & (b > 195)
    female = ((r - g) > 60) & ((r - b) > 50) & (r > 170) & (b > 90)   # 選択枠の橙（青が少ない）は除く
    nm, nf = int(male.sum()), int(female.sum())
    if nm >= 4 and nm > 2 * nf:
        return "M"
    if nf >= 4 and nf > 2 * nm:
        return "F"
    return None


def _hp_frac(gba, rect):
    x0, y0, x1, y1 = rect
    bar = gba[y0:y1, x0:x1].astype(np.int32)
    sat = bar.max(axis=2) - bar.min(axis=2)
    colored = (sat > 60).mean(axis=0) > 0.5
    return round(float(colored.mean()), 3)


def is_party_screen(gba):
    """手持ち画面か（左の先頭の枠・右の HP バーの並び・下の「えらんで」枠）。"""
    # 先頭の枠の HP バーの位置に、バーの枠（濃い色）か色のついたバーがある。右の枠の左端の色が並ぶ
    o = _orange(gba)
    sel = any(o[y0:y1, x0:x1].sum() > 200 for x0, y0, x1, y1 in
              [p["box"] for p in _layout_parts("single") + _layout_parts("double")])
    if not sel:
        return False
    # 下のメッセージ枠（白）
    br = _bright(gba[136:156, 8:170])
    return (br > 200).mean() > 0.5


def party_screen(gba):
    """手持ち画面を読む。戻り値 {"selected": i, "slots": [{"present", "name", "species", "level", "hp_frac",
    "gender", "scores"}...6]}。手持ち画面でなければ None。
    名前は小さい字形の照合（スコアは 0..1、撮影の具合で 0.5 前後にもなる）。種類は名前から引く（ニックネームは付けない方針）"""
    if not is_party_screen(gba):
        return None
    layout = party_layout(gba)
    parts = _layout_parts(layout)
    o = _orange(gba)
    mask = _text_mask(gba)
    # 選んでいる枠は縁がオレンジになる。枠の中まで数えると、HP の少ないポケモンの赤い HP バーやアイコンの色を
    # 選択と取り違える（2026-12-10 実機: 先頭を選んでいるのに、HP 11/58 のバリヤード（6 番目）を選んでいると読んだ）。縁だけ数える
    # ひんしの枠は地も縁も橙っぽい色（BGR 43,137,175 あたり）になる。選択の縁（50,88,198 あたり）は緑が低いので、緑 < 115 に絞る
    # （2026-12-10 実機: 先頭を選んでいるのに、ひんしのバリヤード（6 番目）を選んでいると読んだ）
    gch = gba[..., 1].astype(int)
    o_sel = o & (gch < 115)

    def _border(x0, y0, x1, y1, w=3):
        sub = o_sel[y0:y1, x0:x1].copy()
        sub[w:-w, w:-w] = False
        return int(sub.sum())
    counts = [_border(*p["box"]) for p in parts]
    selected = int(np.argmax(counts)) if max(counts) > 40 else None
    slots = []
    for i, p in enumerate(parts):
        # 「HP」の札（橙地に黒の字）。空の枠には無い（1 匹並びの先頭はいつもいる）
        present = (i == 0) or _tag_px(gba, p["hp_label"]) >= 6
        if not present:
            slots.append({"present": False})
            continue
        nm, sid, ns, gap = match_species_name(mask, *p["name"])
        lv, ls = read_digits(mask, *p["level_x"], p["level_y"])
        slots.append({"present": True, "name": nm, "species": sid,
                      "level": int(lv) if lv.isdigit() else None, "hp_frac": _hp_frac(gba, p["hp_bar"]),
                      "gender": _gender(gba, p["gender"]), "scores": {"name": ns, "name_gap": gap, "level": ls}})
    return {"selected": selected, "slots": slots, "message": read_party_message(gba), "layout": layout}


def read_party_message(gba):
    """手持ち画面の下の枠の文（「ポケモンを えらんで ください」「どこに いどうしますか?」）"""
    t, s = read_dark_line(gba, 10, 176, 146, min_score=0.5)
    return t if s >= 0.7 else ""
