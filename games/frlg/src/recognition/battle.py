"""戦闘画面から、相手のポケモンの種類と色違いかどうかを判定する。

方法: pokefirered の正面画像（graphics/pokemon/<名前>/front.png、色番号の画像）を、
通常色（normal.pal）と色違い（shiny.pal）の2通りの色で描き、戦闘画面の相手の位置と照合する。
- 色番号0は透明なので、マスクで外して比べる
- 候補は、いるマップの野生データ（wild_encounters）の種類に絞る
- 色違いは「色違いの色で描いた方が、通常色より明らかに合う」ときだけ真とする。迷ったら UNKNOWN（止まる側に倒す）
相手の画像の位置: 正面画像は 64x64 で、中心が画面の x=176 付近（pokefirered の戦闘の配置）。縦位置は種類で違うので探索する。
"""
import sqlite3
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

from common.paths import PFR, DB_PATH

GFX = PFR / "graphics" / "pokemon"
REGION = (128, 0, 224, 96)        # 相手のポケモンを探す範囲（GBA座標 x0,y0,x1,y1）

SPECIAL_DIRS = {"NIDORAN_F": "nidoran_f", "NIDORAN_M": "nidoran_m", "MR_MIME": "mr_mime", "FARFETCHD": "farfetchd",
                "HO_OH": "ho_oh"}


def species_dir(species):
    n = species.replace("SPECIES_", "")
    return GFX / SPECIAL_DIRS.get(n, n.lower())


def _pal(path):
    lines = Path(path).read_text().split()
    n = int(lines[2])
    vals = list(map(int, lines[3:3 + n * 3]))
    return np.array(vals, np.uint8).reshape(n, 3)


def render(species, shiny=False):
    """(BGR画像 64x64, マスク) を返す"""
    d = species_dir(species)
    idx = np.array(Image.open(d / "front.png"))
    if idx.ndim != 2:
        raise ValueError(f"{d}/front.png が色番号の画像ではない")
    pal = _pal(d / ("shiny.pal" if shiny else "normal.pal"))
    rgb = pal[np.clip(idx, 0, len(pal) - 1)]
    bgr = rgb[:, :, ::-1].copy()
    mask = (idx != 0).astype(np.uint8)
    h = idx.shape[0]
    if h > 64:                 # 2コマある画像は1コマ目だけ
        bgr, mask = bgr[:64], mask[:64]
    return bgr, mask


def encounter_species(map_id, version="FIRERED", db_path=DB_PATH):
    con = sqlite3.connect(db_path)
    rows = con.execute("SELECT DISTINCT species FROM wild_encounters WHERE map_id=? AND version=?", (map_id, version)).fetchall()
    con.close()
    return [r[0] for r in rows]


class MonRecognizer:
    SHINY_MARGIN = 0.025    # 色違いの色の方がこれ以上よく合えば色違い（実機のゼニガメ通常色で差 0.044）
    ACCEPT = 0.6            # 種類を決める下限

    def __init__(self):
        self.cache = {}

    def _tmpl(self, species, shiny):
        k = (species, shiny)
        if k not in self.cache:
            img, m = render(species, shiny)
            self.cache[k] = (img.astype(np.float32), np.repeat(m[:, :, None], 3, axis=2).astype(np.float32))
        return self.cache[k]

    def score(self, gba, species, shiny):
        x0, y0, x1, y1 = REGION
        region = gba[y0:y1, x0:x1].astype(np.float32)
        img, m = self._tmpl(species, shiny)
        r = cv2.matchTemplate(region, img, cv2.TM_CCOEFF_NORMED, mask=m)
        r = np.nan_to_num(r, nan=-1.0, posinf=-1.0, neginf=-1.0)
        return float(np.clip(r.max(), -1, 1))

    def identify(self, gba, candidates):
        """戻り値 dict: species（UNKNOWN あり）, shiny（True/False/None=不明）, scores"""
        scores = {}
        for sp in candidates:
            try:
                scores[sp] = (round(self.score(gba, sp, False), 3), round(self.score(gba, sp, True), 3))
            except (OSError, ValueError):
                continue
        if not scores:
            return {"species": "UNKNOWN", "shiny": None, "scores": scores}
        best = max(scores, key=lambda s: max(scores[s]))
        n, sh = scores[best]
        if max(n, sh) < self.ACCEPT:
            return {"species": "UNKNOWN", "shiny": None, "scores": scores}
        if sh - n >= self.SHINY_MARGIN:
            shiny = True
        elif n - sh >= self.SHINY_MARGIN:
            shiny = False
        else:
            shiny = self._shiny_by_color(gba, best)     # 形の合い方の差が小さい: 平均の色で見分ける（決まらなければ None）
        return {"species": best, "shiny": shiny, "scores": scores}

    COLOR_RATIO = 0.6       # 片方の色との距離が、もう片方の COLOR_RATIO 倍以下なら、そちらの色とみなす

    def _shiny_by_color(self, gba, species):
        """スプライトのある場所（通常色で最もよく合う位置）の、マスク内の平均の色を、通常色・色違いの平均の色と比べる。
        2026-12-09 実機: 灰色のイワーク（色違いは黄色っぽい）で、形の合い方が 0.976 / 0.955 と近く判定できずに止まった"""
        x0, y0, x1, y1 = REGION
        region = gba[y0:y1, x0:x1].astype(np.float32)
        img_n, m = self._tmpl(species, False)
        img_s, _ = self._tmpl(species, True)
        r = cv2.matchTemplate(region, img_n, cv2.TM_CCOEFF_NORMED, mask=m)
        r = np.nan_to_num(r, nan=-1.0, posinf=-1.0, neginf=-1.0)
        _, _, _, (bx, by) = cv2.minMaxLoc(r)
        h, w = img_n.shape[:2]
        patch = region[by:by + h, bx:bx + w]
        mk = m[:, :, 0] > 0
        if patch.shape[:2] != (h, w) or mk.sum() < 50:
            return None
        # 明るさはカメラで変わるので、色合い（B:G:R の比）で比べる（実機のイワーク: 画面 .322/.333/.344、通常色 .322/.333/.343、
        # 色違い .216/.392/.392）
        def chroma(px):
            mu = px.mean(axis=0)
            return mu / max(float(mu.sum()), 1.0)
        got = chroma(patch[mk])
        dn = float(np.linalg.norm(got - chroma(img_n[mk])))
        ds = float(np.linalg.norm(got - chroma(img_s[mk])))
        self.last_color = {"normal": round(dn, 4), "shiny": round(ds, 4)}
        if max(dn, ds) < 0.02:
            return None         # 通常色と色違いの色合いがほとんど同じ種類
        if dn <= ds * self.COLOR_RATIO:
            return False
        if ds <= dn * self.COLOR_RATIO:
            return True
        return None


# 自分のHPバー（GBA座標）。実機の撮影で確認: 長さ48px、x 174..221、y 92..94（16/20 で 38px、11/20 で 26px、6/20 で 14px）
HP_BAR = (174, 92, 222, 95)


# 相手のHPバー（GBA座標）。実機の撮影で確認: 長さ48px、x 52..99、y 34..36（満タンのビードル、2026-12-06）
OPP_HP_BAR = (52, 34, 100, 37)


def opp_hp_fraction(gba):
    """相手のHPの割合（0〜1）。自分のバーと同じ測り方。読めなければ None"""
    return hp_fraction(gba, OPP_HP_BAR)


def hp_fraction(gba, bar_rect=HP_BAR):
    """自分のHPの割合（0〜1）。バーの色（緑・黄・赤）の画素の割合で測る。読めなければ None"""
    if gba is None:
        return None
    x0, y0, x1, y1 = bar_rect
    bar = gba[y0:y1, x0:x1].astype(np.float32)
    scale = float(np.percentile(gba, 99)) or 1.0
    sat = bar.max(axis=2) - bar.min(axis=2)
    colored = (sat > 0.25 * scale).mean(axis=0) > 0.5     # 列ごとに判定
    return float(colored.mean())


# ---------- ダブルバトル ----------
# HP 枠の位置（pokefirered battle_interface.c の枠の中心）: 1 匹どうし 相手 (44,30)・自分 (158,88)、
# ダブルは 相手の左 (44,19)・右 (32,44)、自分の左 (159,75)・右 (171,100)。1 匹どうしの枠からのずれ (dx, dy) で表す。
# 実機の撮影（2026-12-10 12ばんどうろ? わかいカップル、logs/stops/20261210_050058）で確かめた:
#   相手の左の「HP」の札 x 39..49・y 22..25、右 x 27..37・y 47..51、自分の左 x 162..172・y 80..84、右 x 174..184・y 105..109
SINGLE_TAG = {"opp": (39, 33, 50, 38), "me": (161, 91, 172, 96)}
DOUBLE_OPP = {"L": (0, -11), "R": (-12, 14)}
DOUBLE_ME = {"L": (1, -11), "R": (13, 14)}


def _shift(rect, d):
    x0, y0, x1, y1 = rect
    return x0 + d[0], y0 + d[1], x1 + d[0], y1 + d[1]


def _tag_px(gba, rect, pad=0):
    x0, y0, x1, y1 = rect
    p = gba[max(0, y0 - pad):y1 + pad, max(0, x0 - pad):x1 + pad].astype(int)
    return int(((p[..., 2] > 170) & (p[..., 1] > 110) & (p[..., 1] < 200) & (p[..., 0] < 110)).sum())


def double_field(gba):
    """ダブルバトルの場。ダブルでなければ None。
    戻り値 {"opp": {"L": {"present", "hp"}, "R": {...}}, "me": {"L": {...}, "R": {...}}}。
    倒れて控えがいない側は枠が消える（present False）。枠があるかは「HP」の札か、HP バーの色で見る
    （状態異常のあいだは札が「ねむり」などの印に替わる。2026-12-10 実機: 相手が 2 匹とも眠り、札で探して枠が無いと読んで止まった）。
    自分の枠は行動を選ぶあいだ上下に揺れるので、上下 2 画素まで探す。
    ダブルと決めるのは、相手・自分ともダブルの位置に枠があり、1 匹どうしの HP バーの位置に色が無いとき
    （手元の戦闘コマンドの画像 213 枚で、ダブルの戦闘以外に当たらないことを確かめた）"""
    if gba is None:
        return None
    out = {"opp": {}, "me": {}}
    for side, table, base_bar, base_tag in (("opp", DOUBLE_OPP, OPP_HP_BAR, SINGLE_TAG["opp"]),
                                            ("me", DOUBLE_ME, HP_BAR, SINGLE_TAG["me"])):
        for pos, d in table.items():
            hp = max(hp_fraction(gba, _shift(base_bar, (d[0], d[1] + k))) or 0.0 for k in range(-2, 3))
            present = _tag_px(gba, _shift(base_tag, d), 2) >= 12 or hp > 0.03
            out[side][pos] = {"present": present, "hp": hp if present else None}
    single_opp = (hp_fraction(gba, OPP_HP_BAR) or 0.0) >= 0.05 or _tag_px(gba, SINGLE_TAG["opp"], 0) >= 12
    single_me = (hp_fraction(gba, HP_BAR) or 0.0) >= 0.1 or _tag_px(gba, SINGLE_TAG["me"], 0) >= 12
    any_opp = any(v["present"] for v in out["opp"].values())
    any_me = any(v["present"] for v in out["me"].values())
    if any_opp and any_me and not single_opp and not single_me:
        return out
    return None


def double_opp_name(gba, pos, candidates=None):
    """ダブルバトルの相手（pos "L"/"R"）の名前。opp_name と同じ読み方を、枠のずれの分だけ動かして使う"""
    if gba is None:
        return None
    from recognition import ocr, menus
    dx, dy = DOUBLE_OPP[pos]
    x0, y0, x1, y1 = _shift(OPP_NAME_AREA, (dx, dy))
    x0, y0 = max(0, x0), max(0, y0)
    m = np.zeros(gba.shape[:2], dtype=bool)
    m[y0:y1, x0:x1] = ocr.fg_mask(gba[y0:y1, x0:x1])
    best = None
    for xx in range(OPP_NAME_XS.start + dx - 1, OPP_NAME_XS.stop + dx + 1):
        for yy in range(OPP_NAME_YS.start + dy - 1, OPP_NAME_YS.stop + dy + 1):
            if xx < 0 or yy < 0:
                continue
            nm, sid, sc, gap = menus.match_species_name(m, xx, yy, n=6, candidates=candidates)
            if best is None or (sc, gap) > (best[2], best[3]):
                best = (nm, sid, sc, gap)
    if best is None or best[1] is None or best[2] < OPP_NAME_ACCEPT or best[3] < OPP_NAME_GAP:
        return None
    return {"species": best[1], "name": best[0], "score": best[2], "gap": best[3]}


def double_opp_level(gba, pos):
    from recognition.hpdigits import opp_level
    dx, dy = DOUBLE_OPP[pos]
    return opp_level(gba, dx, dy)


# 相手の名前の枠（GBA座標）。名前の右に ♂（青）・♀（赤）が出る。性別の無い種類は何も出ない
NAME_BOX = (10, 14, 115, 40)


def wild_gender(gba, box=NAME_BOX):
    """相手の性別。"M"（♂）/"F"（♀）/None（記号が無い・読めない）。
    実機の撮影で確かめた色（BGR）: ♂ は青（B-R>60 かつ B>140）、♀ は赤み（R-G>50, R>150, B>90, R-B>20）。
    当てはまる色の画素が 16〜17 個、もう一方は 0 個だった（トキワの森のピカチュウ ♀、2026-12-06）"""
    if gba is None:
        return None
    x0, y0, x1, y1 = box
    p = gba[y0:y1, x0:x1].astype(int)
    b, g, r = p[..., 0], p[..., 1], p[..., 2]
    male = int(((b - r > 60) & (b > 140)).sum())
    fem = int(((r - g > 50) & (r > 150) & (b > 90) & (r - b > 20)).sum())
    if max(male, fem) < 6 or min(male, fem) * 3 > max(male, fem):
        return None
    return "M" if male > fem else "F"


# 相手の名前（HP 枠の左上）。字の 8x16 のマスの 1 つめの左上がおよそ (20, 19)（GBA 座標。実機の撮影で確かめた:
# オニスズメ 2026-12-08 一致度 0.83、ゼニガメ 2026-12-05 0.61〜0.76。戦闘でない画面は 0.31 以下）。
# 撮影のずれに備えて ±1 画素の範囲で最もよく合う位置を使う（1 回 0.15 秒ほど）
OPP_NAME_AREA = (12, 12, 80, 40)
OPP_NAME_XS = range(19, 22)
OPP_NAME_YS = range(18, 21)
OPP_NAME_ACCEPT = 0.6         # 名前の一覧との一致度の下限
OPP_NAME_GAP = 0.12           # 2 番目の候補との差の下限


def opp_name(gba, candidates=None):
    """相手の HP 枠の名前を、ポケモンの名前の一覧と突き合わせて読む（1 字ずつ読むより読み違えにくい）。
    戻り値 {"species", "name", "score", "gap"}。読めない・決めきれないときは None。
    名前の欄にはニックネームも出うるが、野生とトレーナー（NPC）の手持ちはニックネームを持たない"""
    if gba is None:
        return None
    from recognition import ocr, menus
    x0, y0, x1, y1 = OPP_NAME_AREA
    m = np.zeros(gba.shape[:2], dtype=bool)
    m[y0:y1, x0:x1] = ocr.fg_mask(gba[y0:y1, x0:x1])
    best = None
    for xx in OPP_NAME_XS:
        for yy in OPP_NAME_YS:
            nm, sid, sc, gap = menus.match_species_name(m, xx, yy, n=6, candidates=candidates)
            if best is None or (sc, gap) > (best[2], best[3]):
                best = (nm, sid, sc, gap)
    if best is None or best[1] is None or best[2] < OPP_NAME_ACCEPT or best[3] < OPP_NAME_GAP:
        return None
    return {"species": best[1], "name": best[0], "score": best[2], "gap": best[3]}


# 捕まえたことのある（図鑑に「捕まえた」と登録された）野生には、相手の HP 枠の「HP」の左にボールの印が出る
# （pokefirered battle_interface.c TryAddPokeballIconToHealthbox。トレーナー戦では出ない）。GBA 座標
CAUGHT_MARK = (20, 32, 28, 40)
CAUGHT_BG = (30, 33, 34, 39)          # 印の右の、枠の地の色（ベージュ）


def caught_mark(gba, box=CAUGHT_MARK):
    """相手が図鑑に「捕まえた」と登録済みか。True / False / None（HP 枠が見えない）。
    実機の撮影（2026-12-06 トキワの森）: 印あり（キャタピー・ピカチュウ・トランセル）は 8x8 の中の暗い画素（明るさ<120）が 21 個、
    印なし（ビードル）は 0 個。枠の地の明るさは 170〜210"""
    if gba is None:
        return None
    g = gba.astype(int).mean(axis=2) if gba.ndim == 3 else gba.astype(int)
    if g[26:40, 13:15].mean() > 110:      # HP 枠の左の縁（濃い線）が無い = 枠が出ていない（倒した後など）
        return None
    x0, y0, x1, y1 = CAUGHT_BG
    if g[y0:y1, x0:x1].mean() < 150 or g[y0:y1, x0:x1].std() > 20:
        return None
    x0, y0, x1, y1 = box
    dark = int((g[y0:y1, x0:x1] < 120).sum())
    if dark >= 12:
        return True
    if dark <= 3:
        return False
    return None
