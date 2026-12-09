"""キャプチャ画面からマップと位置（マス）を推定する。

方法: 描画済みの地形画像（data/templates/MAP_*.png、1マス16px、NPC・プレイヤーなし）と、
GBA画面（240x160に縮小）を正規化相互相関（TM_CCOEFF_NORMED）で照合する。
- 明るさ・コントラストの違い（Switch側の明るさ設定など）は正規化相関で吸収する。設定は変更しない。
- 立ち止まっているとき、画面はマス単位に揃う。プレイヤーのマスは画面上 x=112..128, y=72..88
  （GBA画面の中央。縦は半マスずれる）。実機の画面で確認した（2026-12-06、マサラ研究所前 (16,14)）。
- 画面がマップ外にはみ出すところは、ゲームと同じく境界ブロック（data/templates/border/、scripts/render_borders.py）で埋めて照合する
  （fieldmap.c GetBorderBlockAt。境界ブロックの画像が無いマップは黒で埋める）。
- 全マップ探索は 1/4 縮小で候補を絞り、上位だけ等倍で確かめる。
- ポケモンセンターなど同じ見た目のマップは区別できない。直前のマップ（prior）があれば優先する。
"""
from dataclasses import dataclass

import cv2
import numpy as np

from common.paths import TEMPLATES

PAD_TILES = 8
TILE = 16
PLAYER_PX = (112, 72)            # プレイヤーのマスの左上（GBA画面座標）
GBA_W, GBA_H = 240, 160
# 1920x1080 のキャプチャでの GBA 画面の位置（autonsw の 960x540 換算 (90,0,780,520) を2倍したもの）
DEFAULT_RECT_1080 = (180, 0, 1560, 1040)


def gba_rect(capture_w):
    """撮影画像の幅から、GBA 画面の位置 (x, y, w, h) を出す（to_gba とデバッグ表示で同じ式を使う）"""
    s = capture_w / 1920.0
    return tuple(int(round(v * s)) for v in DEFAULT_RECT_1080)


def to_gba(frame, rect=None):
    """キャプチャ画像から GBA 画面を切り出して 240x160 にする"""
    h, w = frame.shape[:2]
    if rect is None:
        rect = gba_rect(w)
    x, y, rw, rh = rect
    return cv2.resize(frame[y:y + rh, x:x + rw], (GBA_W, GBA_H), interpolation=cv2.INTER_AREA)


def _load_connections(db_path=None):
    import sqlite3
    from common.paths import DB_PATH
    out = {}
    try:
        con = sqlite3.connect(db_path or DB_PATH)
        for mid, d, dest, off in con.execute("SELECT map_id, direction, dest_map, offset FROM map_connections"):
            if d in ("up", "down", "left", "right"):
                out.setdefault(mid, []).append((d, dest, int(off)))
        con.close()
    except sqlite3.Error:
        pass
    return out


def _paste(canvas, img, x, y):
    H, W = canvas.shape[:2]
    h, w = img.shape[:2]
    x0, y0, x1, y1 = max(0, x), max(0, y), min(W, x + w), min(H, y + h)
    if x0 < x1 and y0 < y1:
        canvas[y0:y1, x0:x1] = img[y0 - y:y1 - y, x0 - x:x1 - x]


def _border_canvas(b, shape):
    """境界ブロック b（高さ bh マス × 幅 bw マス）を、パディング込みの画布いっぱいに並べる。
    画布のマス (cx, cy) はマップ座標 (cx - PAD_TILES, cy - PAD_TILES)。そこに置くのは
    border[(x mod bw) + (y mod bh) * bw]（fieldmap.c GetBorderBlockAt）"""
    H, W = shape[:2]
    bh, bw = b.shape[0] // TILE, b.shape[1] // TILE
    # 画布の左上（マップ座標 -PAD_TILES）が境界ブロックの何マス目から始まるか
    sx, sy = (-PAD_TILES) % bw, (-PAD_TILES) % bh
    reps = (H // b.shape[0] + 2, W // b.shape[1] + 2, 1)
    tiled = np.tile(b, reps)
    return tiled[sy * TILE:sy * TILE + H, sx * TILE:sx * TILE + W]


@dataclass
class Hit:
    map_id: str
    x: int
    y: int
    score: float
    offset: tuple = (0, 0)   # マス揃いからのずれ（px）。歩行中なら大きくなる


# 霧のかかったマップ（ポケモンタワー 3F〜7F）。霧（ゆっくり動く雲の模様）が画面に重なり、そのままの照合は 0.4〜0.7 に
# 下がって階も取り違えた（2026-12-09 実機）。霧は大きな模様なので、画面と地形画像の両方から ぼかした画像を引いた
# 細かい模様（墓石・床の縁）だけで照合する（実機の 5 枚で正しい階が 0.37〜0.50、別の階は 0.29 以下）。
# ほかのマップの一致度と並べられるよう FOG_BOOST を足す
FOG_MAPS = {f"MAP_POKEMON_TOWER_{i}F" for i in range(1, 8)}   # 霧のない 1F・2F も同じ照合にする（点数を揃えないと、霧のない 2F の画面を 4F と取り違えた）
FOG_SIGMA = 3
FOG_BOOST = 0.3


def _highpass(a):
    return a - cv2.GaussianBlur(a, (0, 0), FOG_SIGMA)


class Localizer:
    def __init__(self, tmpl_dir=TEMPLATES, maps=None, db_path=None):
        """地形画像の周囲を黒で埋めるが、地続きの接続（例: マサラの北は1ばんどうろ）がある辺には、
        隣のマップの画像を貼る。マップの端に立つと画面に隣のマップが映るため（実機で確認: マサラ北端で一致度が下がった）"""
        raw = {}
        for p in sorted(tmpl_dir.glob("MAP_*.png")):
            im = cv2.imread(str(p))
            if im is not None:
                raw[p.stem] = im
        conns = _load_connections(db_path)
        P = PAD_TILES * TILE
        self.full, self.small = {}, {}
        for mid, im in raw.items():
            if maps and mid not in maps:
                continue
            h, w = im.shape[:2]
            canvas = np.zeros((h + 2 * P, w + 2 * P, 3), np.uint8)
            b = cv2.imread(str(tmpl_dir / "border" / f"{mid}.png"))
            if b is not None:
                canvas[:] = _border_canvas(b, canvas.shape)
            for d, dest, off in conns.get(mid, []):
                D = raw.get(dest)
                if D is None:
                    continue
                dh, dw = D.shape[:2]
                o = off * TILE
                x, y = {"up": (o, -dh), "down": (o, h), "left": (-dw, o), "right": (w, o)}[d]
                _paste(canvas, D, P + x, P + y)
            canvas[P:P + h, P:P + w] = im
            im = canvas.astype(np.float32)
            if mid in FOG_MAPS:
                im = _highpass(im)
            self.full[mid] = im
            self.small[mid] = cv2.resize(im, (im.shape[1] // 4, im.shape[0] // 4), interpolation=cv2.INTER_AREA)

    @staticmethod
    def _tile_of(loc):
        """照合位置（パディング込みの左上）→ プレイヤーのマスと、マス揃いからのずれ"""
        px = loc[0] + PLAYER_PX[0] - PAD_TILES * TILE
        py = loc[1] + PLAYER_PX[1] - PAD_TILES * TILE
        tx, ty = int(round(px / TILE)), int(round(py / TILE))
        return tx, ty, (px - tx * TILE, py - ty * TILE)

    def _score_full(self, mid, gba, around=None, win=12):
        if mid in FOG_MAPS:
            s_, loc_ = self._score_full_raw(mid, _highpass(gba), around, win)
            return (s_ + FOG_BOOST if s_ >= 0 else s_), loc_
        return self._score_full_raw(mid, gba, around, win)

    def _score_full_raw(self, mid, gba, around=None, win=12):
        T = self.full[mid]
        if around is None:
            r = cv2.matchTemplate(T, gba, cv2.TM_CCOEFF_NORMED)
            _, mx, _, loc = cv2.minMaxLoc(r)
            return mx, loc
        x0, y0 = max(0, around[0] - win), max(0, around[1] - win)
        x1 = min(T.shape[1], around[0] + win + GBA_W)
        y1 = min(T.shape[0], around[1] + win + GBA_H)
        sub = T[y0:y1, x0:x1]
        if sub.shape[0] < GBA_H or sub.shape[1] < GBA_W:
            return -1.0, around
        r = cv2.matchTemplate(sub, gba, cv2.TM_CCOEFF_NORMED)
        _, mx, _, loc = cv2.minMaxLoc(r)
        return mx, (loc[0] + x0, loc[1] + y0)

    def locate_near(self, gba, map_id, x, y, radius=3):
        """予想位置の周辺だけを調べる（見た目が同じ場所の区別に使う）。戻り値 Hit または None"""
        if map_id not in self.full:
            return None
        lx = x * TILE - PLAYER_PX[0] + PAD_TILES * TILE
        ly = y * TILE - PLAYER_PX[1] + PAD_TILES * TILE
        s, loc = self._score_full(map_id, gba.astype(np.float32), around=(lx, ly), win=radius * TILE + 8)
        if s < 0:
            return None
        tx, ty, off = self._tile_of(loc)
        return Hit(map_id, tx, ty, s, off)

    def crop_at(self, map_id, x, y, gba=None, win=2):
        """プレイヤーが (x, y) に立ったときに画面に映るはずの地形（240x160、境界ブロック込み）。無ければ None。
        gba を渡すと、score_at と同じく ±win px の中でいちばん合うずれで切り出す（撮影で1px ずれることがある）"""
        if map_id not in self.full:
            return None
        lx = x * TILE - PLAYER_PX[0] + PAD_TILES * TILE
        ly = y * TILE - PLAYER_PX[1] + PAD_TILES * TILE
        if gba is not None:
            _, (lx, ly) = self._score_full(map_id, gba.astype(np.float32), around=(lx, ly), win=win)
        c = self.full[map_id][ly:ly + GBA_H, lx:lx + GBA_W]
        return c.astype(np.uint8) if c.shape[:2] == (GBA_H, GBA_W) else None

    def explain(self, gba, map_id, x, y, map_size=None):
        """一致度が低い理由の手がかり。画面をマス（16px）に分け、地形画像とマスごとに相関を取る。
        map_size=(幅, 高さ): マップの外のマス（境界ブロック・隣のマップ）を数える。戻り値は dict（記録用）"""
        t = self.crop_at(map_id, x, y, gba=gba)
        if t is None or gba is None:
            return None
        g = gba.astype(np.float32)
        tf = t.astype(np.float32)
        out = {"map": map_id, "x": x, "y": y,
               "score": round(float(cv2.matchTemplate(tf, g, cv2.TM_CCOEFF_NORMED)[0, 0]), 3),
               "brightness": round(float(g.mean() / max(tf.mean(), 1.0)), 2)}
        tiles = []
        for ty in range(GBA_H // TILE):
            for tx in range(GBA_W // TILE):
                a = g[ty * TILE:(ty + 1) * TILE, tx * TILE:(tx + 1) * TILE].ravel()
                b = tf[ty * TILE:(ty + 1) * TILE, tx * TILE:(tx + 1) * TILE].ravel()
                a, b = a - a.mean(), b - b.mean()
                den = float(np.sqrt((a * a).sum() * (b * b).sum()))
                c = float((a * b).sum() / den) if den > 1e-6 else (1.0 if abs(a).sum() + abs(b).sum() < 1e-3 else 0.0)
                # 画面のマス (tx, ty) のマップ座標。プレイヤーのマスは画面 (7, 4)（PLAYER_PX）
                mx, my = x + tx - PLAYER_PX[0] // TILE, y + ty - PLAYER_PX[1] // TILE
                tiles.append((round(c, 2), mx, my, tx, ty))
        out["tile_corr_mean"] = round(float(np.mean([c for c, *_ in tiles])), 3)
        bad = sorted([t_ for t_ in tiles if t_[0] < 0.5])
        out["bad_tiles"] = len(bad)
        out["worst"] = [{"corr": c, "map_xy": [mx, my], "screen_xy": [tx, ty]} for c, mx, my, tx, ty in bad[:12]]
        causes = []
        if map_size:
            W, H = map_size
            outside = [t_ for t_ in tiles if not (0 <= t_[1] < W and 0 <= t_[2] < H)]
            out["outside_tiles"] = len(outside)
            ob = [t_ for t_ in outside if t_[0] < 0.5]
            if ob:
                causes.append(f"マップの外（境界ブロック・隣のマップ）のマスが合わない {len(ob)}/{len(outside)}")
        if out["brightness"] < 0.6:
            causes.append(f"画面が暗い（明るさ {out['brightness']}。画面の切り替え・フェードの途中）")
        if any(abs(tx - 7) <= 1 and 3 <= ty <= 5 for c, mx, my, tx, ty in bad):
            causes.append("プレイヤーのまわりが合わない（プレイヤー・草むらの揺れ）")
        others = [b_ for b_ in bad if not (abs(b_[3] - 7) <= 1 and 3 <= b_[4] <= 5)]
        if others and len(others) <= 6:
            causes.append("一部のマスだけ合わない（人・物・アニメーションの可能性）: "
                          + ", ".join(f"({mx},{my})" for _, mx, my, _, _ in others[:6]))
        elif len(others) > 6:
            # 7 マス以上: 局所的な違いではない
            causes.append(f"多くのマスが合わない {len(others)} マス（位置の取り違え・地形画像の違い）")
        out["causes"] = causes or ["はっきりした原因なし（全体に少しずつ違う）"]
        out["_tiles"] = tiles
        return out

    @staticmethod
    def diff_image(gba, crop, scale=3):
        """左: 画面 / 中: 地形画像 / 右: 差（赤いほど違う）"""
        d = np.abs(gba.astype(np.int16) - crop.astype(np.int16)).sum(2)
        heat = cv2.applyColorMap(np.clip(d / 3, 0, 255).astype(np.uint8), cv2.COLORMAP_JET)
        im = np.concatenate([gba, crop, heat], 1)
        return cv2.resize(im, None, fx=scale, fy=scale, interpolation=cv2.INTER_NEAREST)

    def score_at(self, gba, map_id, x, y, win=2):
        """プレイヤーが (x, y) に立っているとしたときの一致度（±win px のずれを許す）。
        通路のように同じ見た目が続く場所では、複数のマスが同点になるので、予想位置の確認に使う"""
        if map_id not in self.full:
            return -1.0
        lx = x * TILE - PLAYER_PX[0] + PAD_TILES * TILE
        ly = y * TILE - PLAYER_PX[1] + PAD_TILES * TILE
        s, _ = self._score_full(map_id, gba.astype(np.float32), around=(lx, ly), win=win)
        return s

    def locate(self, gba, prior=None, top=5, accept=0.75):
        """gba: 240x160 BGR。prior: 先に調べるマップ（直前のマップと隣接マップ）。
        prior の中で accept 以上が見つかればそれを返す。戻り値は上位 top 件の Hit（スコア順）"""
        g = gba.astype(np.float32)
        if prior:
            hits = []
            for mid in prior:
                if mid in self.full:
                    s, loc = self._score_full(mid, g)
                    hits.append(Hit(mid, *self._tile_of(loc)[:2], s, self._tile_of(loc)[2]))
            hits.sort(key=lambda h: -h.score)
            if hits and hits[0].score >= accept:
                return hits[:top]
        gs = cv2.resize(g, (GBA_W // 4, GBA_H // 4), interpolation=cv2.INTER_AREA)
        coarse = []
        gs_fog = None
        for mid, S in self.small.items():
            if S.shape[0] < gs.shape[0] or S.shape[1] < gs.shape[1]:
                continue
            if mid in FOG_MAPS:
                if gs_fog is None:
                    gs_fog = cv2.resize(_highpass(g), (GBA_W // 4, GBA_H // 4), interpolation=cv2.INTER_AREA)
                r = cv2.matchTemplate(S, gs_fog, cv2.TM_CCOEFF_NORMED)
                _, mx, _, loc = cv2.minMaxLoc(r)
                mx += FOG_BOOST
            else:
                r = cv2.matchTemplate(S, gs, cv2.TM_CCOEFF_NORMED)
                _, mx, _, loc = cv2.minMaxLoc(r)
            coarse.append((mx, mid, (loc[0] * 4, loc[1] * 4)))
        coarse.sort(key=lambda c: -c[0])
        hits = []
        for _, mid, loc in coarse[:max(top * 3, 12)]:
            s, loc2 = self._score_full(mid, g, around=loc)
            tx, ty, off = self._tile_of(loc2)
            hits.append(Hit(mid, tx, ty, s, off))
        hits.sort(key=lambda h: -h.score)
        return hits[:top]
