"""画面の種類を判定する（フィールド・会話・はい/いいえ・戦闘メッセージ・戦闘コマンド・暗転）。

方法: GBA画面（240x160）の決まった位置にある枠を、見本画像との相関（ピアソン相関、マスク付き）で調べる。
- 相関は明るさ・コントラストの違いを打ち消すので、Switch 側の暗い表示でも同じ基準で判定できる（設定は変更しない）
- 見本は実機の画面（リポジトリ最上位の work/ の撮影画像）から切り出す。ゲーム画面由来なので data/templates/ui/ に置き、公開しない
- 文字の部分は毎回変わるので、マスクで外して枠だけを比べる
"""
import json
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np

from common.paths import TEMPLATES

UI_DIR = TEMPLATES / "ui"
from common.paths import WORK  # noqa: E402

# 見本の切り出し: 名前 → 部品のリスト [(元画像, 範囲 x0,y0,x1,y1（GBA座標）, マスクで外す矩形のリスト)]
# 撮影ごとに切り出しの位置と倍率がわずかに違う（数px）。枠全体を1枚で比べると端がずれるので、
# 左端と右端を別々の部品にして、それぞれ位置のずれを許して照合し、低い方をスコアにする。
# 枠の外（背景）は場面ごとに変わるので、枠の外周ぴったりで切り出す（範囲は画素値の並びで確認した）
SPECS = {
    # 白い会話ウィンドウ（g2: 研究所でオーキド博士と会話中。外周 x 5..234, y 116..157）。
    # 角は丸く背景が透けるので使わず、上・下・左・右の辺だけを細長い部品にする（文字は辺にかからない）
    "dialog": [("g2.png", (20, 116, 110, 121), []), ("g2.png", (20, 154, 110, 158), []),
               ("g2.png", (5, 121, 10, 153), []), ("g2.png", (230, 121, 235, 153), [])],
    # 戦闘のメッセージ枠（紺地・金枠。外周 x 0..239, y 113..159）。上下の辺を、内側の紺の行まで含めて使う
    "battle_box": [("battle_log/220318.png", (16, 112, 120, 123), []),
                   ("battle_log/220318.png", (16, 150, 120, 160), [])],
    # 戦闘コマンド（たたかう/バッグ/ポケモン/にげる。外周 x 136..239）。左端は矢印の列を外す。右端の文字は毎回同じ
    "battle_menu": [("battle_log/220334.png", (128, 112, 152, 160), [(140, 116, 152, 156)]),
                    ("battle_log/220334.png", (216, 112, 240, 160), [])],
    # はい/いいえ（s_r1: レポートの上書き確認。外周 x 161..223, y 66..112）。
    # 2択の枠は選択肢の文字の長さで左端が変わる（ポケモンセンターの「あずける/やめる」は x 153 から）が、
    # 右端と上下の位置は同じ。上・下・右の辺だけを部品にする（文字は辺にかからない）
    "yesno": [("s_r1.png", (182, 66, 223, 71), []), ("s_r1.png", (182, 107, 223, 112), []),
              ("s_r1.png", (218, 70, 223, 108), [])],
    # 戦闘中の はい/いいえ（技を覚える「わすれさせますか?」など。2026-12-06 育成22: Lv15 の ねむりごな の問い）。
    # 戦闘の枠（紺地）の上に、右へ寄った別の枠で出る（外周 x 185..238, y 66..111）。会話の はい/いいえ の見本では
    # 右辺の位置が 15px ずれて当たらず（0.33..0.44）、戦闘の文として B（いいえ）を押し続けていた。上・下・右の辺を部品にする
    "yesno_b": [("battle_log/yesno_battle.png", (190, 66, 236, 71), []),
                ("battle_log/yesno_battle.png", (190, 106, 236, 112), []),
                ("battle_log/yesno_battle.png", (232, 70, 240, 106), [])],
}
# はい/いいえ・戦闘コマンドの矢印の位置（GBA座標の矩形）。暗い画素が多い方に矢印がある
ARROWS = {
    "yesno": {"yes": (169, 76, 177, 86), "no": (169, 91, 177, 101)},
}


def _gba_of(path):
    from recognition.localize import to_gba
    return to_gba(cv2.imread(str(path)))


def build_templates(work=WORK, out=UI_DIR, names=None):
    """実機の撮影画像から見本とマスクを作る。names を渡すと、その見本だけ作り直す（ほかの見本はそのまま）"""
    out.mkdir(parents=True, exist_ok=True)
    meta = {}
    if names is not None and (out / "templates.json").exists():
        meta = json.loads((out / "templates.json").read_text(encoding="utf-8"))
    for name, parts in SPECS.items():
        if names is not None and name not in names:
            continue
        meta[name] = []
        for i, (src, (x0, y0, x1, y1), holes) in enumerate(parts):
            g = _gba_of(work / src)
            crop = g[y0:y1, x0:x1]
            mask = np.full(crop.shape[:2], 255, np.uint8)
            for hx0, hy0, hx1, hy1 in holes:
                mask[hy0 - y0:hy1 - y0, hx0 - x0:hx1 - x0] = 0
            cv2.imwrite(str(out / f"{name}_{i}.png"), crop)
            cv2.imwrite(str(out / f"{name}_{i}_mask.png"), mask)
            meta[name].append({"file": f"{name}_{i}.png", "source": src, "rect": [x0, y0, x1, y1], "holes": holes})
    (out / "templates.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    return meta


def _corr(a, b, m):
    a = a[m].astype(np.float32).ravel()
    b = b[m].astype(np.float32).ravel()
    a -= a.mean()
    b -= b.mean()
    d = float(np.sqrt((a * a).sum() * (b * b).sum()))
    return float((a * b).sum() / d) if d > 1e-6 else 0.0


@dataclass
class ScreenState:
    kind: str                     # field / dialog / yesno / battle_menu / battle / black / unknown
    scores: dict = field(default_factory=dict)
    cursor: str | None = None     # はい/いいえ の矢印の位置（yes/no）


class ScreenClassifier:
    THRESH = {"yesno": 0.75, "battle_menu": 0.75, "battle_box": 0.75, "dialog": 0.8, "yesno_b": 0.8}

    SHIFT = 4   # 撮影ごとの切り出し位置のずれ（数px）を許す
    BLUR = 0.8

    def __init__(self, ui_dir=UI_DIR):
        meta = json.loads((ui_dir / "templates.json").read_text(encoding="utf-8"))
        self.t = {}
        for name, parts in meta.items():
            self.t[name] = []
            for m in parts:
                img = cv2.imread(str(ui_dir / m["file"])).astype(np.float32)
                mask = cv2.imread(str(ui_dir / m["file"].replace(".png", "_mask.png")), cv2.IMREAD_GRAYSCALE) > 0
                img = cv2.GaussianBlur(img, (3, 3), self.BLUR)
                self.t[name].append((tuple(m["rect"]), img, np.repeat(mask[:, :, None], 3, axis=2).astype(np.float32)))

    def scores(self, gba):
        out = {}
        g = cv2.GaussianBlur(gba.astype(np.float32), (3, 3), self.BLUR)
        H, W = g.shape[:2]
        k = self.SHIFT
        for name, parts in self.t.items():
            vals = []
            for (x0, y0, x1, y1), img, mask in parts:
                ax0, ay0, ax1, ay1 = max(0, x0 - k), max(0, y0 - k), min(W, x1 + k), min(H, y1 + k)
                th, tw = img.shape[:2]
                region = g[ay0:ay1, ax0:ax1]
                if region.shape[0] < th or region.shape[1] < tw:
                    vals.append(0.0)
                    continue
                r = cv2.matchTemplate(region, img, cv2.TM_CCOEFF_NORMED, mask=mask)
                r = np.nan_to_num(r, nan=-1.0, posinf=-1.0, neginf=-1.0)
                vals.append(float(np.clip(r.max(), -1, 1)))
            # 部品が4つ以上なら、いちばん低い1つは除く（細い辺が背景や撮影のにじみで崩れることがある。
            # 実機: ポケモンセンターの会話で左辺だけ 0.59、他の3辺は 0.9 以上）
            vals.sort()
            out[name] = round(vals[1] if len(vals) >= 4 else vals[0], 3)
        return out

    @staticmethod
    def is_black(gba):
        """暗転。画面全体がほぼ一様（Switch 側が暗い表示でも、通常画面は模様があるので std が残る）"""
        return float(gba.std()) < 1.5

    @staticmethod
    def cursor(gba, menu="yesno"):
        g = cv2.cvtColor(gba, cv2.COLOR_BGR2GRAY).astype(np.float32)
        rects = dict(ARROWS[menu])
        if menu == "yesno":
            # 枠の左端（暗い縦線）を、枠の中ほどの行で右端から左へ探す。矢印は左端の内側 4..13px
            row = g[88, 140:200]
            bright = float(np.percentile(g[70:108, 180:215], 90))
            left = None
            for i in range(len(row) - 1, -1, -1):
                if row[i] < bright * 0.6:
                    left = 140 + i
                    break
            if left is not None:
                x0 = left + 4
                rects = {"yes": (x0, 76, x0 + 9, 87), "no": (x0, 91, x0 + 9, 102)}
        dark = {}
        for k, (x0, y0, x1, y1) in rects.items():
            dark[k] = -float(g[y0:y1, x0:x1].mean())
        best = max(dark, key=dark.get)
        others = [v for k, v in dark.items() if k != best]
        return best if not others or dark[best] - max(others) > 0.5 else None

    def classify(self, gba):
        if self.is_black(gba):
            return ScreenState("black")
        s = self.scores(gba)
        th = self.THRESH
        if s["yesno"] >= th["yesno"] and s["dialog"] >= th["dialog"] - 0.1:
            return ScreenState("yesno", s, self.cursor(gba))
        if s.get("yesno_b", 0.0) >= th["yesno_b"] and s["battle_box"] >= th["battle_box"]:
            # 戦闘中の はい/いいえ（戦闘の枠の上に出る）。矢印の位置は会話のものと同じ探し方で読める
            return ScreenState("yesno", s, self.cursor(gba))
        if s["battle_menu"] >= th["battle_menu"]:
            return ScreenState("battle_menu", s)
        if s["battle_box"] >= th["battle_box"]:
            return ScreenState("battle", s)
        if s["dialog"] >= th["dialog"]:
            return ScreenState("dialog", s)
        return ScreenState("field_or_other", s)   # フィールドかどうかは位置推定のスコアで決める


def text_waiting(gba):
    """文の枠が出ていて、送りの赤い▼が出ている（ボタンを待っている）か。
    普段の会話と違う見た目の枠（看板の灰色の枠など）も、これで会話として扱う。
    条件: 画面下の帯（GBA y 120..150, x 20..220）の8割以上が明るい（枠の地）、かつ y 112..158 に赤い▼の画素が10個以上。
    実機の看板（トキワの森「おとくな けいじばん!」）で、明るい割合 0.96・赤 25画素（y 126..130, x 158..166）だった"""
    import numpy as np
    if gba is None:
        return False
    g = gba.astype(np.int16)
    band = g[120:150, 20:220]
    if float((band.min(axis=2) > 110).mean()) < 0.8:
        return False
    b, gg, r = g[112:158, ..., 0], g[112:158, ..., 1], g[112:158, ..., 2]
    red = ((r - gg > 60) & (r - b > 60) & (r > 120)).astype(np.uint8)
    # ▼は小さい塊（幅9・高さ5ほど）。ポケモンセンターの赤いマットのような大きい赤は除く
    import cv2
    n, _, st, _ = cv2.connectedComponentsWithStats(red, connectivity=8)
    lab = cv2.connectedComponents(red, connectivity=8)[1]
    for i in range(1, n):
        x, y, w, h, area = st[i]
        if not (10 <= area <= 45 and 5 <= w <= 12 and 3 <= h <= 8):
            continue
        # 下向きの三角: 行ごとの幅が上から下へ細くなる（赤い文字の一部は当たらない）
        rows = [int((lab[y + k, x:x + w] == i).sum()) for k in range(h)]
        if rows[0] >= w - 1 and all(rows[k] >= rows[k + 1] for k in range(h - 1)) and rows[-1] <= 3:
            return True
    return False


def sign_box(gba):
    """看板の文の枠（灰色の枠）が出ているか。最後のページは赤い▼が出ないので、枠そのもので判定する。
    条件: 画面下の帯（GBA y 120..150, x 20..220）の8割以上が明るく、y 104..124 に横方向に一様な行（枠の線）が3行以上続く。
    実機の看板で、枠の線 y 115..118 の横のばらつきは 0〜1.5（フィールドの行は 7 以上）。手元の撮影画像約430枚で、看板以外に当たらないことを確かめた"""
    import numpy as np
    if gba is None:
        return False
    g = gba.astype(np.int16)
    band = g[120:150, 20:220]
    if float((band.min(axis=2) > 110).mean()) < 0.8:
        return False
    # 看板の枠の中は灰色（色の幅 約 4）。おつきみやまの下の明るい岩の帯（色の幅 約 38、横に一様な行がある）を
    # 看板と見て B を押し続け「フィールドに戻らない」で止まった（2026-12-09）ので、色の付いた帯は除く
    if float((band.max(axis=2) - band.min(axis=2)).mean()) > 15:
        return False
    run = 0
    for v in g[104:124, 10:230].std(axis=1).mean(axis=1):
        run = run + 1 if v < 2.5 else 0
        if run >= 3:
            return True
    return False
