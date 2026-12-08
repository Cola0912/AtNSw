"""そらをとぶ（ひでんマシン02）の行き先と、地図のカーソルの動かし方。

pokefirered（pret の逆アセンブル。任天堂の公式資料ではない）の次を読んで作った:
- src/region_map.c
  - sMapFlyDestinations: 区画 → 行き先（回復地点 HEAL_LOCATION_*）
  - GetMapsecType: 区画 → 行ったことがあるかの旗（FLAG_WORLD_MAP_*）
  - GetPlayerPositionOnRegionMap: 地図を開いたときのカーソルの位置
    （外のマップでは、区画の左上 + マップ内の位置を区画の大きさで割ったもの）
  - HandleRegionMapInput / MoveMapCursor: 十字キー 1 回で 1 マス（押している間は続けて動く）。A で決定
- src/data/region_map/region_map_sections.json: 区画の左上（x, y）と大きさ（width, height）
- src/data/heal_locations.json: 回復地点（着地する場所）
- src/party_menu.c: フィールドの技は バッジ（FLAG_BADGE01_GET + 技の番号）が要る。そらをとぶ は 3 つめ（オレンジバッジ）

カントーだけを扱う（ナナシマは地図の切り替えが要るので、まだ使わない）。
"""
import json
from functools import lru_cache

from common.paths import PFR

# 区画 → (行ったことがあるかの旗, 回復地点の ID)。region_map.c の sMapFlyDestinations と GetMapsecType から
FLY_DESTINATIONS = {
    "MAPSEC_PALLET_TOWN": ("FLAG_WORLD_MAP_PALLET_TOWN", "HEAL_LOCATION_PALLET_TOWN"),
    "MAPSEC_VIRIDIAN_CITY": ("FLAG_WORLD_MAP_VIRIDIAN_CITY", "HEAL_LOCATION_VIRIDIAN_CITY"),
    "MAPSEC_PEWTER_CITY": ("FLAG_WORLD_MAP_PEWTER_CITY", "HEAL_LOCATION_PEWTER_CITY"),
    "MAPSEC_CERULEAN_CITY": ("FLAG_WORLD_MAP_CERULEAN_CITY", "HEAL_LOCATION_CERULEAN_CITY"),
    "MAPSEC_LAVENDER_TOWN": ("FLAG_WORLD_MAP_LAVENDER_TOWN", "HEAL_LOCATION_LAVENDER_TOWN"),
    "MAPSEC_VERMILION_CITY": ("FLAG_WORLD_MAP_VERMILION_CITY", "HEAL_LOCATION_VERMILION_CITY"),
    "MAPSEC_CELADON_CITY": ("FLAG_WORLD_MAP_CELADON_CITY", "HEAL_LOCATION_CELADON_CITY"),
    "MAPSEC_FUCHSIA_CITY": ("FLAG_WORLD_MAP_FUCHSIA_CITY", "HEAL_LOCATION_FUCHSIA_CITY"),
    "MAPSEC_CINNABAR_ISLAND": ("FLAG_WORLD_MAP_CINNABAR_ISLAND", "HEAL_LOCATION_CINNABAR_ISLAND"),
    "MAPSEC_INDIGO_PLATEAU": ("FLAG_WORLD_MAP_INDIGO_PLATEAU_EXTERIOR", "HEAL_LOCATION_INDIGO_PLATEAU"),
    "MAPSEC_SAFFRON_CITY": ("FLAG_WORLD_MAP_SAFFRON_CITY", "HEAL_LOCATION_SAFFRON_CITY"),
    "MAPSEC_ROUTE_4_POKECENTER": ("FLAG_WORLD_MAP_ROUTE4_POKEMON_CENTER_1F", "HEAL_LOCATION_ROUTE4"),
    "MAPSEC_ROUTE_10_POKECENTER": ("FLAG_WORLD_MAP_ROUTE10_POKEMON_CENTER_1F", "HEAL_LOCATION_ROUTE10"),
}
# 地図を開いたときのカーソルを決まった所に置く区画（GetPlayerPositionOnRegionMap_HandleOverrides のうち外のマップのもの）
CURSOR_OVERRIDES = {
    "MAPSEC_KANTO_SAFARI_ZONE": (12, 12),
    "MAPSEC_SILPH_CO": (14, 6),
    "MAPSEC_POKEMON_MANSION": (4, 14),
    "MAPSEC_POKEMON_TOWER": (18, 6),
    "MAPSEC_POWER_PLANT": (18, 4),
    "MAPSEC_S_S_ANNE": (14, 9),
    "MAPSEC_POKEMON_LEAGUE": (2, 3),
    "MAPSEC_ROCKET_HIDEOUT": (11, 6),
}
FLY_MAP_TYPES = ("MAP_TYPE_TOWN", "MAP_TYPE_CITY", "MAP_TYPE_ROUTE", "MAP_TYPE_OCEAN_ROUTE")
FLY_BADGE = "FLAG_BADGE03_GET"
# 1 回とぶのにかかる時間を、歩き 1 マス（pathfind.Costs.walk = 1）で数えたもの。手持ち画面を開く・技を選ぶ・地図・
# とぶ演出・暗転でおよそ 10 秒、歩き 1 マスは 16 フレーム（約 0.27 秒）なので 37 マスほど。少し多めに見る（実測ではない）
FLY_COST = 45.0


@lru_cache(maxsize=1)
def _sections():
    d = json.loads((PFR / "src" / "data" / "region_map" / "region_map_sections.json").read_text(encoding="utf-8"))
    return {e["id"]: e for e in d["map_sections"]}


@lru_cache(maxsize=1)
def _heal_locations():
    d = json.loads((PFR / "src" / "data" / "heal_locations.json").read_text(encoding="utf-8"))
    return {e["id"]: e for e in d["heal_locations"]}


def landing(mapsec):
    """区画へとんだときに降りる場所 (map_id, x, y)"""
    h = _heal_locations()[FLY_DESTINATIONS[mapsec][1]]
    return h["map"], int(h["x"]), int(h["y"])


def cell(mapsec):
    """区画の地図上のマス（行き先の区画はどれも 1 マス）"""
    e = _sections()[mapsec]
    return int(e["x"]), int(e["y"])


def destinations(flags):
    """行ったことがある行き先 [(区画, (map_id, x, y))]"""
    return [(sec, landing(sec)) for sec, (flag, _) in FLY_DESTINATIONS.items() if flag in flags]


def can_fly_from(header):
    """このマップから そらをとぶ を使えるか（外のマップだけ。party_menu.c SetUpFieldMove_Fly →
    Overworld_MapTypeAllowsTeleportAndFly）"""
    return header.get("map_type") in FLY_MAP_TYPES and bool(header.get("allow_fly", 1))


def cursor_start(header, x, y):
    """地図を開いたときのカーソルのマス（外のマップにいるとき）。GetPlayerPositionOnRegionMap の
    MAP_TYPE_TOWN / CITY / ROUTE / OCEAN_ROUTE の場合をそのまま写した"""
    sec = header["region_map_section"]
    if sec in CURSOR_OVERRIDES:
        return CURSOR_OVERRIDES[sec]
    e = _sections()[sec]
    sw, sh = int(e.get("width", 1)), int(e.get("height", 1))
    w, h = int(header["width"]), int(header["height"])
    dx = max(1, w // sw)
    dy = max(1, h // sh)
    cx = min(x // dx, sw - 1)
    cy = min(y // dy, sh - 1)
    return int(e["x"]) + cx, int(e["y"]) + cy


def cursor_moves(start, goal):
    """カーソルを start から goal へ動かす十字キーの列（横を先に、1 マス 1 回）"""
    (x0, y0), (x1, y1) = start, goal
    out = []
    out += ["RIGHT" if x1 > x0 else "LEFT"] * abs(x1 - x0)
    out += ["DOWN" if y1 > y0 else "UP"] * abs(y1 - y0)
    return out
