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
            shiny = None       # 通常色と色違いの差が小さい（色の違いが少ない種類など）→ 判定しない
        return {"species": best, "shiny": shiny, "scores": scores}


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
