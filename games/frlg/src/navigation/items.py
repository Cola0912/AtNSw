"""道具の回収（ユーザーの方針: 攻略に有利な道具は必ず集める）。

回収するもの（pokefirered のデータから）
- 落ちている道具（モンスターボールの形の物。DB の items 表）: 隣のマスから向いて A
- 隠し道具（DB の hidden_items 表）: 隣のマスから向いて A（underfoot=1 は上に立って A）
- 人からもらえる道具（GIFTS。スクリプトを読んで、話しかける位置と条件を決めたもの）

取ったかどうかは data/story_replay/collected.json に記録する（ゲームの進行に合わせた手元の記録。公開しない）。
フラグがゲーム状態で既に立っている道具は取らない。経路が無い道具（いあいぎりが要るなど）は後回しにする。
"""
import json
import sqlite3
import time

from common.paths import DATA, DB_PATH

COLLECTED = DATA / "story_replay" / "collected.json"
DIRS = {"UP": (0, -1), "DOWN": (0, 1), "LEFT": (-1, 0), "RIGHT": (1, 0)}

# 人からもらえる道具。条件は pokefirered のスクリプトで確かめたもの
GIFTS = [
    {
        # PalletTown_RivalsHouse/scripts.inc: VAR_MAP_SCENE_PALLET_TOWN_RIVALS_HOUSE == 1（図鑑をもらった場面で 1 になる）
        # のときナナミがタウンマップをくれる。この間ナナミは (5,4) で右（机）を向いている（OnTransition）
        "key": "GIFT_TOWN_MAP", "item": "ITEM_TOWN_MAP", "map": "MAP_PALLET_TOWN_RIVALS_HOUSE",
        "npc": (5, 4), "script": "PalletTown_RivalsHouse_EventScript_Daisy",
        "var": ("VAR_MAP_SCENE_PALLET_TOWN_RIVALS_HOUSE", 1),
    },
]


def load_collected():
    if COLLECTED.exists():
        return json.loads(COLLECTED.read_text(encoding="utf-8"))
    return {}


def mark_collected(key, info):
    d = load_collected()
    d[key] = {**info, "at": time.strftime("%Y-%m-%d %H:%M:%S")}
    COLLECTED.parent.mkdir(parents=True, exist_ok=True)
    COLLECTED.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")


def pickups(map_id, gs=None, db_path=DB_PATH):
    """そのマップで取れる道具の一覧。各要素 {key, kind, item, target(x,y), underfoot, script}"""
    con = sqlite3.connect(db_path)
    out = []
    for x, y, item, script, flag in con.execute(
            "SELECT x, y, item, script, flag FROM items WHERE map_id=?", (map_id,)):
        if item == "UNKNOWN" or not script or "_EventScript_Item" not in script:
            continue          # 御三家のボールなど、道具ではない物
        if gs is not None and flag in gs.flags:
            continue          # フラグが立っている = 消えている（取った・まだ出ていない）
        out.append({"key": flag, "kind": "ball", "item": item, "target": (x, y), "underfoot": False, "script": script})
    for x, y, item, underfoot, flag in con.execute(
            "SELECT x, y, item, underfoot, flag FROM hidden_items WHERE map_id=?", (map_id,)):
        if gs is not None and flag in gs.flags:
            continue
        out.append({"key": flag, "kind": "hidden", "item": item, "target": (x, y), "underfoot": bool(underfoot),
                    "script": None})
    con.close()
    for g in GIFTS:
        if g["map"] != map_id:
            continue
        var, val = g.get("var", (None, None))
        if gs is not None and var and gs.vars.get(var, 0) != val:
            continue
        out.append({"key": g["key"], "kind": "gift", "item": g["item"], "target": g["npc"], "underfoot": False,
                    "script": g["script"]})
    return out


def approaches(world, map_id, p):
    """道具に話しかける位置と向きの候補 [(x, y, face)]。通れるマスだけ"""
    m = world.maps[map_id]
    tx, ty = p["target"]
    if p.get("underfoot"):
        return [(tx, ty, "DOWN")]
    out = []
    for face, (dx, dy) in DIRS.items():
        x, y = tx - dx, ty - dy           # そこから face を向くと道具のマス
        if 0 <= x < m.width and 0 <= y < m.height and not m.collision[y, x]:
            out.append((x, y, face))
    return out
