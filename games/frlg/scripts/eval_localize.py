"""位置推定の精度を合成画面で調べる: python scripts/eval_localize.py [件数]
地形画像から実機と同じ条件（暗い画面・拡大縮小・ノイズ・人物で隠れる部分）の画面を作り、推定が正しいかを数える。
見た目がまったく同じ場所（ポケセン内部など）は「区別不能」として別に数える。"""
import json
import random
import sys
import time
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from common.paths import LOGS  # noqa: E402
from navigation.world import World  # noqa: E402
from recognition.localize import Localizer, PAD_TILES, TILE, PLAYER_PX, GBA_W, GBA_H, to_gba  # noqa: E402


def synth_frame(L, mid, x, y, rng):
    T = L.full[mid]
    lx = x * TILE - PLAYER_PX[0] + PAD_TILES * TILE
    ly = y * TILE - PLAYER_PX[1] + PAD_TILES * TILE
    g = T[ly:ly + GBA_H, lx:lx + GBA_W].copy()
    # プレイヤーと NPC 2体ぶんを適当な色の塊で隠す
    g[PLAYER_PX[1] - 12:PLAYER_PX[1] + 16, PLAYER_PX[0] + 2:PLAYER_PX[0] + 14] = rng.integers(0, 255, 3)
    for _ in range(2):
        cx, cy = rng.integers(0, 14) * 16, rng.integers(0, 9) * 16
        g[cy:cy + 24, cx + 2:cx + 14] = rng.integers(0, 255, 3)
    g = g * rng.uniform(0.12, 1.0) + rng.normal(0, 2, g.shape)          # 暗さとノイズ
    frame = np.zeros((1080, 1920, 3), np.float32)
    frame[0:1040, 180:1740] = cv2.resize(g, (1560, 1040), interpolation=cv2.INTER_NEAREST)
    frame = cv2.GaussianBlur(frame, (3, 3), 0)
    return np.clip(frame, 0, 255).astype(np.uint8)


def main(n=300, seed=1):
    w = World()
    L = Localizer()
    rng = np.random.default_rng(seed)
    random.seed(seed)
    mids = [m for m in L.full if m in w.maps and w.maps[m].width >= 1]
    res = {"ok": 0, "same_look": 0, "wrong": 0, "samples": n, "fails": []}
    t0 = time.time()
    for _ in range(n):
        mid = random.choice(mids)
        m = w.maps[mid]
        x, y = random.randrange(m.width), random.randrange(m.height)
        frame = synth_frame(L, mid, x, y, rng)
        h = L.locate(to_gba(frame))[0]
        if (h.map_id, h.x, h.y) == (mid, x, y):
            res["ok"] += 1
            continue
        # 正解の場所での等倍スコアと比べ、ほぼ同じなら見た目で区別できない
        T = L.full[mid]
        lx = x * TILE - PLAYER_PX[0] + PAD_TILES * TILE
        ly = y * TILE - PLAYER_PX[1] + PAD_TILES * TILE
        s_true = float(cv2.matchTemplate(T[ly:ly + GBA_H, lx:lx + GBA_W], to_gba(frame).astype(np.float32),
                                         cv2.TM_CCOEFF_NORMED)[0, 0])
        if h.score - s_true > -0.01:
            res["same_look"] += 1
        else:
            res["wrong"] += 1
            res["fails"].append([mid, x, y, h.map_id, h.x, h.y, round(h.score, 3), round(s_true, 3)])
    res["sec_per_frame"] = round((time.time() - t0) / n, 3)
    LOGS.mkdir(exist_ok=True)
    (LOGS / "localize_eval.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print({k: v for k, v in res.items() if k != "fails"})
    for f in res["fails"][:15]:
        print(f)
    return res


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 300)
