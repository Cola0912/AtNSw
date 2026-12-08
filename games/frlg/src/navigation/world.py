"""経路探索用のワールドデータ（DB と NPZ から読み込む。pokefirered のソースは不要）"""
import json
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from common.paths import DB_PATH, PROCESSED

# DIR_* の値（include/constants/global.h）。dx, dy
DIR_SOUTH, DIR_NORTH, DIR_WEST, DIR_EAST = 1, 2, 3, 4
DIRS = {DIR_SOUTH: (0, 1), DIR_NORTH: (0, -1), DIR_WEST: (-1, 0), DIR_EAST: (1, 0)}
DIR_NAME = {DIR_SOUTH: "DOWN", DIR_NORTH: "UP", DIR_WEST: "LEFT", DIR_EAST: "RIGHT"}
CONN_DIR = {"down": DIR_SOUTH, "up": DIR_NORTH, "left": DIR_WEST, "right": DIR_EAST}

# 判定関数名 → 動作値の集合を作る対象（src/metatile_behavior.c / src/field_control_avatar.c）
FUNCS = [
    "IsNorthBlocked", "IsSouthBlocked", "IsEastBlocked", "IsWestBlocked",
    "IsJumpNorth", "IsJumpSouth", "IsJumpEast", "IsJumpWest",
    "IsWarpDoor", "IsWarpDoor_2", "IsLadder", "IsEscalator", "IsNonAnimDoor", "IsLavaridgeB1FWarp",
    "IsLavaridge1FWarp", "IsWarpPad", "IsFallWarp", "IsUnionRoomWarp",
    "IsNorthArrowWarp", "IsSouthArrowWarp", "IsEastArrowWarp", "IsWestArrowWarp",
    "IsDirectionalUpLeftStairWarp", "IsDirectionalDownLeftStairWarp",
    "IsDirectionalUpRightStairWarp", "IsDirectionalDownRightStairWarp",
    "IsSurfable", "IsWaterfall", "IsRunningDisallowed", "IsTallGrass", "IsLongGrass",
    "IsSpinRight", "IsSpinLeft", "IsSpinUp", "IsSpinDown", "IsStopSpinning",
    "IsIce", "IsThinIce", "IsCrackedIce", "IsCrackedFloor", "IsSpinRight", "IsSpinLeft", "IsSpinUp", "IsSpinDown",
    "IsEastwardCurrent", "IsWestwardCurrent", "IsNorthwardCurrent", "IsSouthwardCurrent",
    "IsWalkNorth", "IsWalkSouth", "IsWalkEast", "IsWalkWest",
    "IsSlideNorth", "IsSlideSouth", "IsSlideEast", "IsSlideWest", "IsDeepSouthWarp",
]
# 強制移動・滑走など本モジュールで未対応の床（通行不可として扱い、結果に明示する）
UNSUPPORTED_FUNCS = ["IsIce", "IsThinIce", "IsCrackedIce", "IsCrackedFloor", "IsSpinRight", "IsSpinLeft", "IsSpinUp",
                     "IsSpinDown", "IsEastwardCurrent", "IsWestwardCurrent", "IsNorthwardCurrent", "IsSouthwardCurrent",
                     "IsWalkNorth", "IsWalkSouth", "IsWalkEast", "IsWalkWest", "IsSlideNorth", "IsSlideSouth",
                     "IsSlideEast", "IsSlideWest", "IsWaterfall"]
# MetatileBehavior_IsSurfableInSeafoamIslands（src/overworld.c）: この2マップでは水面に着地しても徒歩扱い
SEAFOAM_ON_FOOT_MAPS = {"MAP_SEAFOAM_ISLANDS_B3F", "MAP_SEAFOAM_ISLANDS_B4F"}
TILE_TERRAIN_WATER = 2   # include/global.fieldmap.h, sTileBitAttributes[2] = 1<<1 のみが WATER ビットを持つ

OBSTACLE_GFX_CUT = "OBJ_EVENT_GFX_CUT_TREE"
OBSTACLE_GFX_SMASH = "OBJ_EVENT_GFX_ROCK_SMASH_ROCK"
OBSTACLE_GFX_BOULDER = "OBJ_EVENT_GFX_PUSHABLE_BOULDER"


@dataclass
class MapData:
    map_id: str
    width: int
    height: int
    collision: np.ndarray
    elevation: np.ndarray
    behavior: np.ndarray
    terrain: np.ndarray
    encounter_type: np.ndarray
    header: dict
    warps: dict = field(default_factory=dict)          # (x, y) -> [warp行]
    npcs: list = field(default_factory=list)
    trainers: list = field(default_factory=list)
    connections: dict = field(default_factory=dict)    # DIR -> [(dest, offset)]
    encounter_methods: set = field(default_factory=set)

    def inside(self, x, y):
        return 0 <= x < self.width and 0 <= y < self.height


class World:
    def __init__(self, db_path: Path = DB_PATH, npz_dir: Path = PROCESSED / "npy"):
        con = sqlite3.connect(db_path)
        con.row_factory = sqlite3.Row
        self.bvals = {r["name"]: r["value"] for r in con.execute("SELECT name, value FROM metatile_behaviors")}
        self.bname = {v: k for k, v in self.bvals.items()}
        self.func_sets, self.unresolved_funcs = self._func_sets(con)
        self.lut = {f: self._lut(self.func_sets.get(f, set())) for f in FUNCS}
        self.warp_metatile = self._lut(set().union(*(self.func_sets.get(f, set()) for f in (
            "IsWarpDoor", "IsLadder", "IsEscalator", "IsNonAnimDoor", "IsLavaridgeB1FWarp", "IsLavaridge1FWarp",
            "IsWarpPad", "IsFallWarp", "IsUnionRoomWarp"))))
        self.unsupported = self._lut(set().union(*(self.func_sets.get(f, set()) for f in UNSUPPORTED_FUNCS)))
        self.maps = {}
        for h in con.execute("SELECT * FROM maps"):
            h = dict(h)
            p = npz_dir / f"{h['map_id']}.npz"
            if not p.exists():
                continue
            d = np.load(p)
            self.maps[h["map_id"]] = MapData(
                h["map_id"], h["width"], h["height"], d["collision"].astype(np.int16), d["elevation"].astype(np.int16),
                d["behavior"].astype(np.int32), d["terrain"].astype(np.int16), d["encounter_type"].astype(np.int16), h)
        for r in con.execute("SELECT * FROM warps"):
            m = self.maps.get(r["map_id"])
            if m:
                m.warps.setdefault((r["x"], r["y"]), []).append(dict(r))
        for r in con.execute("SELECT * FROM npcs WHERE type='object'"):
            m = self.maps.get(r["map_id"])
            if m:
                m.npcs.append(dict(r))
        rel = {(r["map_id"], r["npc_index"]): r for r in con.execute(
            "SELECT map_id, npc_index, trainers, effects FROM npc_relations")}
        for m in self.maps.values():
            for n in m.npcs:
                r = rel.get((m.map_id, n["npc_index"]))
                n["trainer_ids"] = json.loads(r["trainers"]) if r else []
                n["effects"] = json.loads(r["effects"]) if r else {}
        for r in con.execute("SELECT * FROM trainers"):
            m = self.maps.get(r["map_id"])
            if m:
                m.trainers.append(dict(r))
        for r in con.execute("SELECT * FROM map_connections"):
            m = self.maps.get(r["map_id"])
            if m and r["direction"] in CONN_DIR:
                m.connections.setdefault(CONN_DIR[r["direction"]], []).append((r["dest_map"], r["offset"]))
        self.coord_events = {}
        for r in con.execute("SELECT * FROM events WHERE kind='coord_events'"):
            self.coord_events.setdefault((r["map_id"], r["x"], r["y"]), []).append(dict(r))
        for r in con.execute("SELECT DISTINCT map_id, method FROM wild_encounters"):
            m = self.maps.get(r["map_id"])
            if m:
                m.encounter_methods.add(r["method"])
        con.close()

    def _func_sets(self, con):
        out, unresolved = {}, []
        for r in con.execute("SELECT name, kind, behaviors FROM behavior_functions"):
            names = [b for b in (r["behaviors"] or "").split(",") if b]
            if r["kind"] in ("simple", "table"):
                out[r["name"]] = {self.bvals[b] for b in names if b in self.bvals}
            elif r["kind"] == "range" and len(names) == 2:
                out[r["name"]] = set(range(self.bvals[names[0]], self.bvals[names[1]] + 1))
            else:
                unresolved.append(r["name"])
        return out, unresolved

    @staticmethod
    def _lut(vals):
        t = np.zeros(512, bool)
        for v in vals:
            t[v] = True
        return t

    def is_(self, func, behavior) -> bool:
        return bool(self.lut[func][behavior]) if behavior >= 0 else False

    def warp_at(self, m: MapData, x, y, elevation):
        """GetWarpEventAtPosition: 座標一致かつ（高さ一致 or ワープ側の高さ0）"""
        for w in m.warps.get((x, y), []):
            if w["elevation"] == elevation or w["elevation"] == 0:
                return w
        return None
