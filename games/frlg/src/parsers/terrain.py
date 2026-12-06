"""マップ各マスの地形属性を求める。
メタタイルID < 640 は主タイルセット、それ以上は副タイルセット（ID-640）の属性を使う（include/fieldmap.h, src/fieldmap.c）。
範囲外のIDは -1（UNKNOWN）とする。"""
import numpy as np

from parsers.tilesets import NUM_METATILES_IN_PRIMARY, decode_attr

FLAG_NAMES = [
    "tall_grass", "surfable", "waterfall", "ledge", "one_way", "door", "stairs_ladder", "arrow_warp",
    "warp_tile", "forced_move", "ice", "counter", "sign", "running_disallowed", "cracked_floor",
]


def metatile_attr_table(primary, secondary) -> np.ndarray:
    """メタタイルID(0-1023) → u32属性。存在しないIDは 0xFFFFFFFF"""
    t = np.full(1024, 0xFFFFFFFF, dtype=np.uint64)
    pa = primary.attributes
    t[:min(len(pa), NUM_METATILES_IN_PRIMARY)] = pa[:NUM_METATILES_IN_PRIMARY]
    if secondary is not None and secondary.attributes is not None:
        sa = secondary.attributes
        n = min(len(sa), 1024 - NUM_METATILES_IN_PRIMARY)
        t[NUM_METATILES_IN_PRIMARY:NUM_METATILES_IN_PRIMARY + n] = sa[:n]
    return t


def tile_attributes(layout, tilesets) -> dict:
    prim = tilesets[layout.primary_tileset]
    sec = tilesets.get(layout.secondary_tileset)
    table = metatile_attr_table(prim, sec)
    mt = layout.metatile.astype(np.int64)
    raw = table[mt]
    valid = raw != 0xFFFFFFFF
    raw32 = np.where(valid, raw, 0).astype(np.uint32)
    out = {"attr_raw": raw32, "attr_valid": valid}
    for name in ("behavior", "terrain", "encounter_type", "layer_type"):
        v = np.vectorize(lambda a, n=name: decode_attr(int(a), n), otypes=[np.int32])(raw32)
        out[name] = np.where(valid, v, -1)
    return out


def derive_flags(behavior: np.ndarray, cats: dict) -> dict:
    def isin(*names):
        vals = set()
        for n in names:
            vals |= cats.get(n, set())
        return np.isin(behavior, list(vals)) if vals else np.zeros_like(behavior, dtype=bool)
    return {
        "tall_grass": isin("tall_grass"),
        "surfable": isin("surfable"),
        "waterfall": isin("waterfall"),
        "ledge": isin("jump_east", "jump_west", "jump_north", "jump_south"),
        "one_way": isin("north_blocked", "south_blocked", "east_blocked", "west_blocked"),
        "door": isin("warp_door", "non_anim_door"),
        "stairs_ladder": isin("ladder", "escalator"),
        "arrow_warp": isin("east_arrow_warp", "west_arrow_warp", "north_arrow_warp", "south_arrow_warp"),
        "warp_tile": isin("warp_pad", "fall_warp", "deep_south_warp", "union_room_warp"),
        "forced_move": isin("forced_east", "forced_west", "forced_north", "forced_south",
                            "spin_right", "spin_left", "spin_up", "spin_down", "slide_east", "slide_west",
                            "slide_north", "slide_south"),
        "ice": isin("ice", "thin_ice", "cracked_ice"),
        "counter": isin("counter"),
        "sign": isin("sign"),
        "running_disallowed": isin("running_disallowed"),
        "cracked_floor": isin("cracked_floor"),
    }
