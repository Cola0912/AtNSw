"""NPC（マップの人）の見た目と配置。位置推定の手がかりにする（2026-12-06 ユーザーの指示）。

- 見た目: pokefirered の object_events（graphics_info / pic_tables / object_event_graphics / palettes）から、
  向きごとの1コマ（下・上・左、右は左の左右反転。sAnim_FaceEast の hFlip）を作る
- 配置: マップDB（frlg_maps.sqlite の npcs）。使うのは「いつもそこにいて動かない」一般の NPC だけ:
    * 見えない（graphics_id が 0・MOVEMENT_TYPE_INVISIBLE）は使わない
    * フラグで出たり消えたりする NPC（flag が 0 以外。話の進み具合で消える固有の人物）は使わない
    * 歩き回る NPC（WANDER・WALK など）は位置が決まらないので使わない
    * その場で向きだけ変える NPC（LOOK_AROUND・FACE_* など）は使う（向きは候補を全部試す）
- 画面: プレイヤーは画面の (PLAYER_X, PLAYER_Y) に描かれる（16x32 の左上）。マス (nx, ny) の NPC は
  プレイヤーのマス (px, py) からの差 ×16 だけずれた所（実機の画面で合わせた。calibrate の結果を下に書く）
"""
import re
import sqlite3
from functools import lru_cache

import cv2
import numpy as np

from common.paths import DB_PATH, PFR

OE = PFR / "src" / "data" / "object_events"

# 画面上のプレイヤーの絵（16x32）の左上（GBA 座標）。2026-12-06 ニビのポケモンセンター (11,2) の実機の画面で合わせた
PLAYER_X, PLAYER_Y = 112, 56

STATIC_MOVES = ("MOVEMENT_TYPE_FACE_", "MOVEMENT_TYPE_LOOK_AROUND", "MOVEMENT_TYPE_NONE", "MOVEMENT_TYPE_ROTATE_",
                "MOVEMENT_TYPE_WALK_IN_PLACE_", "MOVEMENT_TYPE_JOG_IN_PLACE_", "MOVEMENT_TYPE_RUN_IN_PLACE_")
FACINGS = ("DOWN", "UP", "LEFT", "RIGHT")


def _read(p):
    return p.read_text(encoding="utf-8", errors="replace")


@lru_cache(None)
def _tables():
    ptr = dict(re.findall(r"\[(OBJ_EVENT_GFX_\w+)\]\s*=\s*&(gObjectEventGraphicsInfo_\w+)",
                          _read(OE / "object_event_graphics_info_pointers.h")))
    info = {}
    for m in re.finditer(r"const struct ObjectEventGraphicsInfo (gObjectEventGraphicsInfo_\w+) = \{(.*?)\};",
                         _read(OE / "object_event_graphics_info.h"), re.S):
        body = m.group(2)
        g = lambda k: (re.search(rf"\.{k}\s*=\s*([^,\n]+)", body) or [None, None])[1]  # noqa: E731
        info[m.group(1)] = {"pal": g("paletteTag"), "w": int(g("width")), "h": int(g("height")), "images": g("images"),
                            "anims": g("anims")}
    pics = {}
    for m in re.finditer(r"static const struct SpriteFrameImage (sPicTable_\w+)\[\] = \{(.*?)\};",
                         _read(OE / "object_event_pic_tables.h"), re.S):
        pics[m.group(1)] = [(a, int(n)) for a, n in re.findall(r"overworld_frame\((\w+),\s*\d+,\s*\d+,\s*(\d+)\)", m.group(2))]
    gfx = dict(re.findall(r"const u(?:16|32) (gObjectEvent(?:Pic|Pal)_\w+)\[\] = INCBIN_U(?:16|32)\(\"([^\"]+)\"\)",
                          _read(OE / "object_event_graphics.h")))
    mov = _read(PFR / "src" / "event_object_movement.c")
    paltag = {tag: sym for sym, tag in re.findall(r"\{(gObjectEventPal_\w+),\s*(OBJ_EVENT_PAL_TAG_\w+)\}", mov)}
    return ptr, info, pics, gfx, paltag


def _palette(path):
    lines = _read(path).split("\n")
    return [tuple(int(v) for v in x.split()) for x in lines[3:19] if x.strip()]


@lru_cache(None)
def sprite(gfx_id, facing="DOWN"):
    """NPC の見た目 (BGR 画像 h×w×3 uint8, 透明でない所 h×w bool)。分からなければ None"""
    ptr, info, pics, gfx, paltag = _tables()
    sym = ptr.get(gfx_id)
    if sym not in info:
        return None
    gi = info[sym]
    frames = pics.get(gi["images"])
    if not frames or gi["pal"] not in paltag:
        return None
    k = {"DOWN": 0, "UP": 1, "LEFT": 2, "RIGHT": 2}[facing]
    if k >= len(frames):
        k = 0
    pic, n = frames[k]
    png = gfx.get(pic, "").replace(".4bpp", ".png")
    palp = gfx.get(paltag[gi["pal"]], "").replace(".gbapal", ".pal")
    if not png or not palp or not (PFR / png).exists() or not (PFR / palp).exists():
        return None
    from PIL import Image
    idx = np.array(Image.open(PFR / png))            # 色の番号（パレットは object_events/palettes のものを使う）
    w, h = gi["w"], gi["h"]
    per_row = idx.shape[1] // w
    fx, fy = (n % per_row) * w, (n // per_row) * h
    cell = idx[fy:fy + h, fx:fx + w]
    if cell.shape != (h, w):
        return None
    pal = _palette(PFR / palp)
    rgb = np.array(pal, dtype=np.uint8)[np.clip(cell, 0, len(pal) - 1)]
    img = rgb[:, :, ::-1].copy()                      # BGR
    mask = cell != 0
    if facing == "RIGHT":
        img, mask = img[:, ::-1].copy(), mask[:, ::-1].copy()
    return img, mask


def _facings(movement):
    m = movement or ""
    for f in FACINGS:
        if m == f"MOVEMENT_TYPE_FACE_{f}":
            return (f,)
    if m in ("MOVEMENT_TYPE_FACE_DOWN_AND_UP",):
        return ("DOWN", "UP")
    if m in ("MOVEMENT_TYPE_FACE_LEFT_AND_RIGHT",):
        return ("LEFT", "RIGHT")
    return FACINGS


@lru_cache(None)
def static_npcs(map_id, db_path=DB_PATH):
    """位置推定に使える NPC [{gfx, x, y, facings, script}]（いつもそこにいて歩き回らない一般の NPC）"""
    con = sqlite3.connect(db_path)
    rows = con.execute("SELECT graphics_id, x, y, movement_type, flag, script FROM npcs WHERE map_id=? AND type='object'",
                       (map_id,)).fetchall()
    con.close()
    out = []
    for gfx, x, y, mv, flag, script in rows:
        if not gfx or gfx == "0" or not str(gfx).startswith("OBJ_EVENT_GFX_"):
            continue
        if flag not in (None, "", "0"):
            continue                        # 話の進み具合で消える（固有の人物など）
        if not mv or mv == "MOVEMENT_TYPE_INVISIBLE" or not mv.startswith(STATIC_MOVES):
            continue                        # 見えない・歩き回る
        if sprite(gfx, "DOWN") is None:
            continue
        out.append({"gfx": gfx, "x": int(x), "y": int(y), "facings": _facings(mv), "script": script})
    return tuple(out)


def _match(gba, img, mask, x0, y0, search=3):
    """画面の (x0, y0) 付近（±search px）で、NPC の絵（透明を除く）と合う度合い。(一致度, dx, dy)。画面の外なら None"""
    h, w = mask.shape
    H, W = gba.shape[:2]
    best = None
    m = mask.astype(np.float32)
    n = m.sum()
    if n < 20:
        return None
    t = img.astype(np.float32)
    for dy in range(-search, search + 1):
        for dx in range(-search, search + 1):
            x, y = x0 + dx, y0 + dy
            if x < 0 or y < 0 or x + w > W or y + h > H:
                continue
            p = gba[y:y + h, x:x + w].astype(np.float32)
            # 色の差（透明でない画素だけ）。撮影で色が少し変わるので、差の平均を 0..1 の一致度にする
            d = np.abs(p - t).mean(axis=2)
            s = 1.0 - float((d * m).sum() / n) / 80.0
            if best is None or s > best[0]:
                best = (s, dx, dy)
    return best


def check(gba, map_id, px, py, search=3):
    """位置 (map_id, px, py) にいるとしたとき、画面に見えるはずの NPC が本当に見えるか。
    戻り値 {"score": 平均の一致度 or None（見えるはずの NPC がいない）, "npcs": [{gfx, x, y, facing, score, sx, sy}]}"""
    res = []
    for n in static_npcs(map_id):
        sx = PLAYER_X + (n["x"] - px) * 16
        sy = PLAYER_Y + (n["y"] - py) * 16
        if sx < -8 or sy < -16 or sx > 240 - 8 or sy > 160 - 16:
            continue
        best = None
        for f in n["facings"]:
            sp = sprite(n["gfx"], f)
            if sp is None:
                continue
            r = _match(gba, sp[0], sp[1], sx, sy, search)
            if r and (best is None or r[0] > best[0]):
                best = (r[0], f, sx + r[1], sy + r[2])
        if best:
            res.append({"gfx": n["gfx"], "x": n["x"], "y": n["y"], "facing": best[1], "score": round(best[0], 3),
                        "sx": best[2], "sy": best[3]})
    sc = float(np.mean([r["score"] for r in res])) if res else None
    return {"score": sc, "npcs": res}
