"""全マップの解析（data/maps/*/map.json, data/maps/map_groups.json, data/layouts/layouts.json, map.bin）
map.bin: 1マス u16 LE。bit0-9 メタタイルID / bit10-11 衝突 / bit12-15 高さ（include/global.fieldmap.h で確認済み）"""
import json
from dataclasses import dataclass, field

import numpy as np

from common.paths import PFR, UNKNOWN

MAPGRID_METATILE_ID_MASK = 0x03FF
MAPGRID_COLLISION_MASK = 0x0C00
MAPGRID_ELEVATION_MASK = 0xF000
MAPGRID_COLLISION_SHIFT = 10
MAPGRID_ELEVATION_SHIFT = 12

# src/overworld.c の判定関数をそのまま写したもの
OUTDOOR_TYPES = {"MAP_TYPE_ROUTE", "MAP_TYPE_TOWN", "MAP_TYPE_UNDERWATER", "MAP_TYPE_CITY", "MAP_TYPE_OCEAN_ROUTE"}  # IsMapTypeOutdoors
FLY_TYPES = {"MAP_TYPE_ROUTE", "MAP_TYPE_TOWN", "MAP_TYPE_OCEAN_ROUTE", "MAP_TYPE_CITY"}  # Overworld_MapTypeAllowsTeleportAndFly
INDOOR_TYPES = {"MAP_TYPE_INDOOR", "MAP_TYPE_SECRET_BASE"}  # IsMapTypeIndoors


@dataclass
class Layout:
    id: str
    name: str
    width: int
    height: int
    primary_tileset: str
    secondary_tileset: str
    blockdata_path: str
    border_path: str
    border_width: int
    border_height: int
    grid: np.ndarray | None = None      # (H, W) uint16 生データ
    border: np.ndarray | None = None
    errors: list = field(default_factory=list)
    warnings: list = field(default_factory=list)

    @property
    def metatile(self):
        return self.grid & MAPGRID_METATILE_ID_MASK

    @property
    def collision(self):
        return (self.grid & MAPGRID_COLLISION_MASK) >> MAPGRID_COLLISION_SHIFT

    @property
    def elevation(self):
        return (self.grid & MAPGRID_ELEVATION_MASK) >> MAPGRID_ELEVATION_SHIFT


@dataclass
class MapInfo:
    id: str
    name: str
    group_name: str
    group: int
    num: int
    layout_id: str
    json: dict
    layout: Layout | None = None
    errors: list = field(default_factory=list)

    def header(self):
        j = self.json
        mt = j.get("map_type", UNKNOWN)
        return {
            "map_id": self.id, "name_en": self.name, "name_ja": UNKNOWN,
            "group": self.group, "num": self.num, "group_name": self.group_name,
            "region_map_section": j.get("region_map_section", UNKNOWN),
            "mapsec_name_en": _MAPSEC.get(j.get("region_map_section"), UNKNOWN),
            "map_type": mt,
            "is_outdoor": mt in OUTDOOR_TYPES, "is_indoor": mt in INDOOR_TYPES,
            "allow_cycling": j.get("allow_cycling"), "allow_running": j.get("allow_running"),
            "allow_escaping": j.get("allow_escaping"),
            "allow_fly": mt in FLY_TYPES,   # マップ種別による判定のみ（フラグ条件は別）
            "requires_flash": j.get("requires_flash"),
            "music": j.get("music", UNKNOWN), "weather": j.get("weather", UNKNOWN),
            "floor_number": j.get("floor_number"), "battle_scene": j.get("battle_scene", UNKNOWN),
            "show_map_name": j.get("show_map_name"),
            "layout_id": self.layout_id,
            "width": self.layout.width if self.layout else None,
            "height": self.layout.height if self.layout else None,
            "primary_tileset": self.layout.primary_tileset if self.layout else None,
            "secondary_tileset": self.layout.secondary_tileset if self.layout else None,
            "source_file": f"data/maps/{self.name}/map.json",
        }


def load_mapsec_names() -> dict:
    j = json.loads((PFR / "src/data/region_map/region_map_sections.json").read_text(encoding="utf-8"))
    return {s["id"]: s.get("name", UNKNOWN) for s in j["map_sections"]}


def load_layouts() -> dict:
    j = json.loads((PFR / "data/layouts/layouts.json").read_text(encoding="utf-8"))
    out = {}
    for L in j["layouts"]:
        if not L:      # 空要素（未使用ID）があり得る
            continue
        lay = Layout(L["id"], L["name"], L["width"], L["height"], L["primary_tileset"], L["secondary_tileset"],
                     L["blockdata_filepath"], L["border_filepath"], L.get("border_width", 2), L.get("border_height", 2))
        try:
            raw = np.fromfile(PFR / lay.blockdata_path, dtype="<u2")
            if raw.size != lay.width * lay.height:
                lay.errors.append(f"map.bin長 {raw.size} != {lay.width}x{lay.height}")
            else:
                lay.grid = raw.reshape(lay.height, lay.width)
            b = np.fromfile(PFR / lay.border_path, dtype="<u2")
            if b.size == lay.border_width * lay.border_height:
                lay.border = b.reshape(lay.border_height, lay.border_width)
            elif lay.border_width == 0 or lay.border_height == 0:
                lay.warnings.append(f"layouts.jsonの境界寸法が0（border.bin {b.size}要素）。寸法不明のため未使用")
            else:
                lay.errors.append(f"border.bin長 {b.size} != {lay.border_width}x{lay.border_height}")
        except Exception as e:
            lay.errors.append(str(e))
        out[lay.id] = lay
    return out


_MAPSEC = {}


def load_maps(layouts: dict | None = None) -> dict:
    _MAPSEC.update(load_mapsec_names())
    layouts = layouts or load_layouts()
    groups = json.loads((PFR / "data/maps/map_groups.json").read_text(encoding="utf-8"))
    out = {}
    for gi, gname in enumerate(groups["group_order"]):
        for ni, mname in enumerate(groups[gname]):
            p = PFR / "data/maps" / mname / "map.json"
            try:
                j = json.loads(p.read_text(encoding="utf-8"))
            except Exception as e:
                out[f"?{mname}"] = MapInfo(f"?{mname}", mname, gname, gi, ni, UNKNOWN, {}, errors=[f"map.json読込失敗: {e}"])
                continue
            m = MapInfo(j["id"], j["name"], gname, gi, ni, j.get("layout", UNKNOWN), j)
            m.layout = layouts.get(m.layout_id)
            if m.layout is None:
                m.errors.append(f"レイアウト {m.layout_id} が見つからない")
            out[m.id] = m
    return out


def list_map_dirs() -> list:
    return sorted(p.parent.name for p in (PFR / "data/maps").glob("*/map.json"))
