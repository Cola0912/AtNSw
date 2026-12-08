"""主人公の向きを画面の絵から読む（デバッグ表示用。runner の facing は入力から決めた値で、これは画像での確かめ）

- 絵は pokefirered の graphics/object_events/pics/people/red_normal.png（16x32 の 9 コマ: 下・上・左、歩きの各 2 コマ）と
  red_bike.png（32x32）から、実行時に読む（ゲームの素材はリポジトリに入れない）。右は左の左右反転。
- フィールドでは主人公は画面の真ん中に描かれる（GBA 画素で 16x32 の絵の左上がおよそ (112, 56)）。少しずれても
  合うよう ±3 画素の範囲で探す。
- 色はカメラを通ると変わるので、明るさだけ（灰色）で、絵の透明な所を除いて TM_CCOEFF_NORMED で比べる。
- 草むら・水の中では足元が隠れる・自転車・なみのり中は別の絵なので、一致度が低いときは「分からない」（None）を返す。
"""
from pathlib import Path

import cv2
import numpy as np

PICS = Path(__file__).resolve().parents[2] / "sources" / "pokefirered" / "graphics" / "object_events" / "pics" / "people"
ORIGIN = (112, 56)          # 16x32 の絵の左上（GBA 画素）
SEARCH = 3
ACCEPT = 0.5                # これより低いと向きは分からない（実機 2026-12-08: 下・左・右 0.71〜0.79、上 0.56〜0.61、場面の切り替わり 0.4 以下）
MARGIN = 0.1                # 第1候補と第2候補の差がこれより小さいと分からない（正しく読めたときは 0.28 以上）

# コマの並び（pokefirered src/data/object_events/object_event_anims.h の標準の並び）: 0 下, 1 上, 2 左, 3-4 下歩き, 5-6 上歩き, 7-8 左歩き
FRAMES = {"DOWN": (0, 3, 4), "UP": (1, 5, 6), "LEFT": (2, 7, 8)}

_T = None


def _load():
    global _T
    if _T is not None:
        return _T
    out = []
    for fname, w in (("red_normal.png", 16), ("red_bike.png", 32)):
        p = PICS / fname
        if not p.exists():
            continue
        from PIL import Image
        im = Image.open(p)
        idx = np.array(im)
        gray = cv2.cvtColor(np.array(im.convert("RGB")), cv2.COLOR_RGB2GRAY)
        for d, frames in FRAMES.items():
            for i in frames:
                if (i + 1) * w > idx.shape[1]:
                    continue
                t = gray[:, i * w:(i + 1) * w]
                m = (idx[:, i * w:(i + 1) * w] != 0).astype(np.uint8) * 255
                out.append((d, fname, t.copy(), m.copy()))
                if d == "LEFT":
                    out.append(("RIGHT", fname, t[:, ::-1].copy(), m[:, ::-1].copy()))
    _T = out
    return out


def read_facing(gba):
    """GBA 画面（240x160 BGR）から {dir, score, margin, sprite}。分からなければ dir=None"""
    tmpl = _load()
    if not tmpl or gba is None:
        return None
    g = cv2.cvtColor(gba, cv2.COLOR_BGR2GRAY) if gba.ndim == 3 else gba
    best = {}
    for d, fname, t, m in tmpl:
        h, w = t.shape
        x0 = ORIGIN[0] + 8 - w // 2 - SEARCH          # 幅 32 の自転車の絵も真ん中を合わせる
        y0 = ORIGIN[1] + 32 - h - SEARCH
        win = g[max(0, y0):y0 + h + 2 * SEARCH, max(0, x0):x0 + w + 2 * SEARCH]
        if win.shape[0] < h or win.shape[1] < w:
            continue
        r = cv2.matchTemplate(win, t, cv2.TM_CCOEFF_NORMED, mask=m)
        r = np.nan_to_num(r, nan=-1.0, posinf=-1.0, neginf=-1.0)
        s = float(r.max())
        if s > best.get(d, (-1.0, ""))[0]:
            best[d] = (s, fname)
    if not best:
        return None
    ranked = sorted(best.items(), key=lambda kv: -kv[1][0])
    (d1, (s1, f1)), s2 = ranked[0], (ranked[1][1][0] if len(ranked) > 1 else -1.0)
    ok = s1 >= ACCEPT and s1 - s2 >= MARGIN
    return {"dir": d1 if ok else None, "best": d1, "score": round(s1, 3), "margin": round(s1 - s2, 3),
            "sprite": f1.replace(".png", ""), "accept": ACCEPT}
