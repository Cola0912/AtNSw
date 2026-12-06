"""キャプチャ画面からマップと位置（マス）を推定する。

方法: 描画済みの地形画像（data/templates/MAP_*.png、1マス16px、NPC・プレイヤーなし）と、
GBA画面（240x160に縮小）を正規化相互相関（TM_CCOEFF_NORMED）で照合する。
- 明るさ・コントラストの違い（Switch側の明るさ設定など）は正規化相関で吸収する。設定は変更しない。
- 立ち止まっているとき、画面はマス単位に揃う。プレイヤーのマスは画面上 x=112..128, y=72..88
  （GBA画面の中央。縦は半マスずれる）。実機の画面で確認した（2026-12-06、マサラ研究所前 (16,14)）。
- 屋内の小さなマップは画面がマップ外にはみ出すので、地形画像の周囲を黒で埋めて照合する。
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


@dataclass
class Hit:
    map_id: str
    x: int
    y: int
    score: float
    offset: tuple = (0, 0)   # マス揃いからのずれ（px）。歩行中なら大きくなる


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
        for mid, S in self.small.items():
            if S.shape[0] < gs.shape[0] or S.shape[1] < gs.shape[1]:
                continue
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
