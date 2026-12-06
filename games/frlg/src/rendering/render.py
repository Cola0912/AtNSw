"""マップ画像の生成。
描画仕様は pokefirered のソースに従う:
- メタタイル = 8タイル（0-3 下層, 4-7 上層。各層 左上/右上/左下/右下）。src/field_camera.c DrawMetatile
- タイル番号 < 640 は主タイルセット、以上は副タイルセット（番号-640）。src/fieldmap.c CopyMapTilesetsToVram
- パレット 0-6 は主タイルセットの palettes[0..6]、7-12 は副タイルセットの palettes[7..12]。
  主パレット0番色は黒で上書き（LoadTilesetPalette）。色番号0は透明で、最下層の透明部は背景色（パレット0の0番＝黒）。
- 描画結果は「下層→上層」の合成。レイヤ種別(NORMAL/COVERED/SPLIT)はBG割当の違いで、静止画の合成結果は同じ。
制限: アニメーションタイル（水・花など）は tiles.png の初期フレームで描画する。天候・時間帯の色調変化は無し。
"""
import json
import sqlite3
from pathlib import Path

import cv2
import numpy as np

from parsers.tilesets import NUM_METATILES_IN_PRIMARY, NUM_PALS_IN_PRIMARY, NUM_TILES_IN_PRIMARY
from parsers.terrain import FLAG_NAMES

TILE = 16
MISSING_COLOR = (255, 0, 255)   # 参照先が存在しないメタタイル・タイル（UNKNOWN）


class MetatileRenderer:
    """(主, 副)タイルセットの組ごとにメタタイル画像をキャッシュして描画する"""

    def __init__(self, tilesets: dict):
        self.tilesets = tilesets
        self._cache = {}
        self.missing_tiles = 0

    def _palette(self, prim, sec):
        pal = np.zeros((16, 16, 3), np.uint8)
        for p in range(16):
            src = prim if p < NUM_PALS_IN_PRIMARY else sec
            if src is not None and p < len(src.palettes):
                pal[p] = np.array(src.palettes[p], np.uint8)
        pal[0, 0] = (0, 0, 0)
        return pal

    def _tile(self, prim, sec, tid):
        if tid < NUM_TILES_IN_PRIMARY:
            ts, i = prim, tid
        else:
            ts, i = sec, tid - NUM_TILES_IN_PRIMARY
        if ts is None or ts.tiles is None or i >= len(ts.tiles):
            return None
        return ts.tiles[i]

    def metatile_images(self, prim_sym, sec_sym):
        key = (prim_sym, sec_sym)
        if key in self._cache:
            return self._cache[key]
        prim = self.tilesets[prim_sym]
        sec = self.tilesets.get(sec_sym)
        pal = self._palette(prim, sec)
        imgs = np.zeros((1024, TILE, TILE, 3), np.uint8)
        imgs[:] = MISSING_COLOR
        valid = np.zeros(1024, bool)
        partial = np.zeros(1024, bool)   # 一部タイルの参照先が存在しない
        for mid in range(1024):
            if mid < NUM_METATILES_IN_PRIMARY:
                ts, j = prim, mid
            else:
                ts, j = sec, mid - NUM_METATILES_IN_PRIMARY
            if ts is None or ts.metatiles is None or j >= len(ts.metatiles):
                continue
            out = np.zeros((TILE, TILE, 3), np.uint8)   # 背景色 = 黒
            for k, e in enumerate(ts.metatiles[j]):
                e = int(e)
                t = self._tile(prim, sec, e & 0x3FF)
                if t is None:
                    self.missing_tiles += 1
                    partial[mid] = True
                    continue
                if e & 0x400:
                    t = t[:, ::-1]
                if e & 0x800:
                    t = t[::-1, :]
                p = (e >> 12) & 0xF
                qx, qy = (k % 2) * 8, ((k % 4) // 2) * 8
                region = out[qy:qy + 8, qx:qx + 8]
                mask = t != 0
                region[mask] = pal[p][t[mask]]
            imgs[mid] = out
            valid[mid] = True
        self._cache[key] = (imgs, valid, partial)
        return imgs, valid, partial

    def render_layout(self, layout):
        imgs, valid, partial = self.metatile_images(layout.primary_tileset, layout.secondary_tileset)
        mt = layout.metatile.astype(np.int64)
        h, w = mt.shape
        img = imgs[mt].transpose(0, 2, 1, 3, 4).reshape(h * TILE, w * TILE, 3)
        self.used_partial = getattr(self, "used_partial", 0) + int(partial[mt].sum())
        return img, int((~valid[mt]).sum())


# ---------- オーバーレイ ----------

def _blend(img, mask_tiles, color, alpha=0.45):
    """マス単位のマスク(H,W)を指定色で半透明に塗る"""
    if not mask_tiles.any():
        return img
    m = np.kron(mask_tiles.astype(np.uint8), np.ones((TILE, TILE), np.uint8)).astype(bool)
    out = img.copy()
    out[m] = (out[m] * (1 - alpha) + np.array(color) * alpha).astype(np.uint8)
    return out


def _text(img, s, x, y, color=(255, 255, 255), scale=0.3):
    cv2.putText(img, s, (x, y), cv2.FONT_HERSHEY_SIMPLEX, scale, (0, 0, 0), 2, cv2.LINE_AA)
    cv2.putText(img, s, (x, y), cv2.FONT_HERSHEY_SIMPLEX, scale, color, 1, cv2.LINE_AA)


def _box(img, x, y, color, thick=2):
    cv2.rectangle(img, (x * TILE + 1, y * TILE + 1), (x * TILE + TILE - 2, y * TILE + TILE - 2), color, thick)


def _inside(arr, x, y):
    return 0 <= y < arr.shape[0] and 0 <= x < arr.shape[1]


ELEV_COLORS = [tuple(int(c) for c in cv2.applyColorMap(np.array([[v * 17]], np.uint8), cv2.COLORMAP_JET)[0, 0][::-1])
               for v in range(16)]

ATTR_COLORS = {   # 地形属性の色（RGB）
    "tall_grass": (0, 200, 0), "surfable": (0, 90, 255), "waterfall": (0, 255, 255), "ledge": (255, 140, 0),
    "one_way": (200, 0, 200), "door": (255, 255, 0), "stairs_ladder": (255, 200, 120), "arrow_warp": (255, 80, 80),
    "warp_tile": (255, 0, 120), "forced_move": (120, 0, 255), "ice": (180, 255, 255), "counter": (140, 90, 40),
    "sign": (255, 255, 255), "running_disallowed": (100, 100, 100), "cracked_floor": (160, 120, 80),
}


def overlay_passability(base, d):
    """衝突ビット≠0 を通行不可(赤)、0 を通行可(緑)。一方通行・段差は別色"""
    flags = d["flags"]
    def fl(n): return (flags >> FLAG_NAMES.index(n)) & 1 == 1
    img = _blend(base, d["collision"] == 0, (0, 255, 0), 0.30)
    img = _blend(img, d["collision"] != 0, (255, 0, 0), 0.50)
    img = _blend(img, fl("ledge"), (255, 140, 0), 0.6)
    img = _blend(img, fl("one_way"), (200, 0, 200), 0.6)
    img = _blend(img, fl("surfable") & (d["collision"] == 0), (0, 90, 255), 0.5)
    return img


def overlay_collision(base, d):
    img = base.copy()
    for v, c in ((1, (255, 0, 0)), (2, (255, 128, 0)), (3, (255, 255, 0))):
        img = _blend(img, d["collision"] == v, c, 0.55)
    return img


def overlay_elevation(base, d):
    img = base.copy()
    el = d["elevation"]
    for v in range(16):
        img = _blend(img, el == v, ELEV_COLORS[v], 0.45)
    for y in range(el.shape[0]):
        for x in range(el.shape[1]):
            _text(img, f"{el[y, x]:X}", x * TILE + 4, y * TILE + 12)
    return img


def overlay_attributes(base, d):
    img = base.copy()
    flags = d["flags"]
    for i, n in enumerate(FLAG_NAMES):
        img = _blend(img, (flags >> i) & 1 == 1, ATTR_COLORS[n], 0.55)
    return img


def overlay_grid(base, d):
    img = base.copy()
    h, w = d["metatile"].shape
    for x in range(w + 1):
        cv2.line(img, (x * TILE, 0), (x * TILE, h * TILE), (255, 255, 255), 1)
    for y in range(h + 1):
        cv2.line(img, (0, y * TILE), (w * TILE, y * TILE), (255, 255, 255), 1)
    for y in range(h):
        for x in range(w):
            if x % 5 == 0 or y % 5 == 0:
                _text(img, f"{x},{y}", x * TILE + 1, y * TILE + 9, scale=0.22)
    return img


def overlay_warps(base, rows):
    img = base.copy()
    for r in rows:
        _box(img, r["x"], r["y"], (255, 0, 255) if r["resolved"] else (255, 0, 0))
        _text(img, str(r["warp_id"]), r["x"] * TILE + 3, r["y"] * TILE + 12, (255, 255, 0))
    return img


def overlay_npcs(base, rows):
    img = base.copy()
    for r in rows:
        col = (255, 60, 60) if r["trainer_type"] not in (None, "", "TRAINER_TYPE_NONE", "0") else (0, 200, 255)
        cv2.circle(img, (r["x"] * TILE + 8, r["y"] * TILE + 8), 6, col, 2)
        _text(img, str(r["npc_index"] + 1), r["x"] * TILE + 4, r["y"] * TILE + 12)
    return img


def overlay_events(base, ev_rows, hidden_rows, item_rows):
    img = base.copy()
    for r in ev_rows:
        c = (255, 255, 0) if r["kind"] == "coord_events" else (0, 255, 255)
        _box(img, r["x"], r["y"], c, 1)
        _text(img, "C" if r["kind"] == "coord_events" else "B", r["x"] * TILE + 4, r["y"] * TILE + 12, c)
    for r in hidden_rows:
        _box(img, r["x"], r["y"], (255, 128, 255), 1)
        _text(img, "H", r["x"] * TILE + 4, r["y"] * TILE + 12, (255, 128, 255))
    for r in item_rows:
        cv2.circle(img, (r["x"] * TILE + 8, r["y"] * TILE + 8), 5, (255, 0, 0), 2)
    return img


DIRV = {"up": (0, -1), "down": (0, 1), "left": (-1, 0), "right": (1, 0)}


def trainer_sight_mask(shape, trainers, collision=None):
    """視線マス。facing が不明（UNKNOWN／回転型）の場合は4方向すべてを候補として別マスクに入れる"""
    sure = np.zeros(shape, bool)
    maybe = np.zeros(shape, bool)
    for t in trainers:
        rng = t["sight_range"] or 0
        if rng <= 0:
            continue
        dirs = [t["facing"]] if t["facing"] in DIRV else list(DIRV)
        target = sure if t["facing"] in DIRV else maybe
        for dname in dirs:
            dx, dy = DIRV[dname]
            for i in range(1, rng + 1):
                x, y = t["x"] + dx * i, t["y"] + dy * i
                if not (0 <= y < shape[0] and 0 <= x < shape[1]):
                    break
                if collision is not None and collision[y, x] != 0:
                    break   # 簡易: 衝突マスで視線が遮られると見なす（実機の判定は別途 navigation で扱う）
                target[y, x] = True
    return sure, maybe


def overlay_trainer_sight(base, d, trainers):
    sure, maybe = trainer_sight_mask(d["metatile"].shape, trainers, d["collision"])
    img = _blend(base, maybe, (255, 200, 0), 0.35)
    img = _blend(img, sure, (255, 0, 0), 0.45)
    for t in trainers:
        _box(img, t["x"], t["y"], (255, 0, 0))
    return img


KINDS = ["terrain", "passability", "collision", "elevation", "warps", "npcs", "events",
         "trainer_sight", "attributes", "grid", "composite"]


def _save(path: Path, rgb):
    path.parent.mkdir(parents=True, exist_ok=True)
    ok = cv2.imwrite(str(path), cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR), [cv2.IMWRITE_PNG_COMPRESSION, 3])
    if not ok:
        raise IOError(f"書込失敗: {path}")


def _rows(con, sql, *a):
    con.row_factory = sqlite3.Row
    return [dict(r) for r in con.execute(sql, a)]


def render_all(maps: dict, tilesets: dict, npz_dir: Path, db_path: Path, out_dir: Path, tmpl_dir: Path,
               only=None, log=print) -> dict:
    """全マップの画像を生成。戻り値は件数の統計"""
    mr = MetatileRenderer(tilesets)
    con = sqlite3.connect(db_path)
    stats = {"maps": 0, "images": 0, "templates": 0, "failed": [], "missing_metatile_tiles": 0, "per_kind": {k: 0 for k in KINDS}}
    for mid, m in maps.items():
        if only and mid not in only:
            continue
        try:
            if m.layout is None or m.layout.grid is None:
                raise ValueError("レイアウトなし")
            d = dict(np.load(npz_dir / f"{mid}.npz"))
            base, miss = mr.render_layout(m.layout)
            stats["missing_metatile_tiles"] += miss
            warps = _rows(con, "SELECT * FROM warps WHERE map_id=?", mid)
            npcs = _rows(con, "SELECT * FROM npcs WHERE map_id=?", mid)
            evs = _rows(con, "SELECT * FROM events WHERE map_id=?", mid)
            hid = _rows(con, "SELECT * FROM hidden_items WHERE map_id=?", mid)
            items = _rows(con, "SELECT * FROM items WHERE map_id=?", mid)
            trs = _rows(con, "SELECT * FROM trainers WHERE map_id=?", mid)
            imgs = {
                "terrain": base,
                "passability": overlay_passability(base, d),
                "collision": overlay_collision(base, d),
                "elevation": overlay_elevation(base, d),
                "warps": overlay_warps(base, warps),
                "npcs": overlay_npcs(base, npcs),
                "events": overlay_events(base, evs, hid, items),
                "trainer_sight": overlay_trainer_sight(base, d, trs),
                "attributes": overlay_attributes(base, d),
                "grid": overlay_grid(base, d),
            }
            comp = overlay_passability(base, d)
            comp = overlay_trainer_sight(comp, d, trs)
            comp = overlay_events(overlay_npcs(overlay_warps(comp, warps), npcs), evs, hid, items)
            imgs["composite"] = comp
            for k, im in imgs.items():
                _save(out_dir / mid / f"{k}.png", im)
                stats["per_kind"][k] += 1
                stats["images"] += 1
            # 認識用テンプレート: オーバーレイなしの地形画像（NPC・プレイヤー等の動的物体は含まない）
            _save(tmpl_dir / f"{mid}.png", base)
            stats["templates"] += 1
            stats["maps"] += 1
        except Exception as e:
            stats["failed"].append({"map": mid, "error": repr(e)})
            log(f"[失敗] {mid}: {e!r}")
    stats["missing_tile_refs_in_metatile_defs"] = mr.missing_tiles
    stats["map_cells_with_missing_tile_refs"] = getattr(mr, "used_partial", 0)
    con.close()
    return stats


# ---------- 接続マップの結合画像 ----------

def stitch_connected(maps: dict, renderer: MetatileRenderer, start: str, con) -> tuple:
    """start から map_connections を辿り、屋外マップ群を1枚に配置する。
    接続方向と offset は src/fieldmap.c の接続処理に従う:
      up:    隣接マップは自マップの上、x = offset, y = -dest.height
      down:  自マップの下、x = offset, y = self.height
      left:  自マップの左、x = -dest.width, y = offset
      right: 自マップの右、x = self.width, y = offset
    dive/emerge は平面配置しない。"""
    pos = {start: (0, 0)}
    queue = [start]
    while queue:
        cur = queue.pop()
        cx, cy = pos[cur]
        cw, ch = maps[cur].layout.width, maps[cur].layout.height
        for direction, dest, off in con.execute(
                "SELECT direction, dest_map, offset FROM map_connections WHERE map_id=?", (cur,)):
            if dest in pos or dest not in maps or maps[dest].layout is None:
                continue
            dw, dh = maps[dest].layout.width, maps[dest].layout.height
            if direction == "up":
                p = (cx + off, cy - dh)
            elif direction == "down":
                p = (cx + off, cy + ch)
            elif direction == "left":
                p = (cx - dw, cy + off)
            elif direction == "right":
                p = (cx + cw, cy + off)
            else:
                continue
            pos[dest] = p
            queue.append(dest)
    minx = min(p[0] for p in pos.values()); miny = min(p[1] for p in pos.values())
    maxx = max(p[0] + maps[k].layout.width for k, p in pos.items())
    maxy = max(p[1] + maps[k].layout.height for k, p in pos.items())
    canvas = np.zeros(((maxy - miny) * TILE, (maxx - minx) * TILE, 3), np.uint8)
    placement = {}
    for k, (x, y) in pos.items():
        img, _ = renderer.render_layout(maps[k].layout)
        ox, oy = (x - minx) * TILE, (y - miny) * TILE
        canvas[oy:oy + img.shape[0], ox:ox + img.shape[1]] = img
        placement[k] = {"x": x - minx, "y": y - miny, "w": maps[k].layout.width, "h": maps[k].layout.height}
    return canvas, placement
