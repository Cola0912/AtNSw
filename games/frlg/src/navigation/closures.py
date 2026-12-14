"""マップを読み込むたびの台本（MAP_SCRIPT_ON_LOAD）が setmetatile で閉じる・開くマス。

経路探索の地図は元の配置なので、台本で置き換わるマス（シルフカンパニーのカードキーの扉、ロケット団アジトの柵、
クチバジムの扉など）を、いまの状態（フラグ・倒したトレーナー）で決めて渡す（2026-12-08）。
- call_if_unset / call_if_set FLAG, ラベル、call_if_defeated / call_if_not_defeated TRAINER, ラベル、call ラベル、
  OnLoad の中の setmetatile を読む。ラベルの中の setmetatile x, y, 種類, 衝突（1 = 通れない、0 = 通れる）
- VAR の比較など、ここで読めない条件は扱わない（runner の TRAINER_BARRIERS で補う）
"""
from functools import lru_cache

from parsers.scripts import parse_scripts


def _num(s):
    try:
        return int(s, 0)
    except (TypeError, ValueError):
        return None


def door_coll(name, coll):
    """開いた扉の絵（…Door_Unlocked / …Door_Open）にする setmetatile は、衝突 1 でも扉（北へ歩くとワープ）として通す。
    5 の島 ロケット団の倉庫の扉（FiveIsland_Meadow_EventScript_SetWarehouseDoorUnlocked: 衝突 1。扉の動作で入れる）"""
    if coll and "Door" in name and (name.endswith("_Unlocked") or name.endswith("_Open")):
        return 0
    return coll


def _tiles(labels, lab, depth=0):
    """ラベルの setmetatile（call の先も 2 段まで）→ [(x, y, 衝突)]"""
    d = labels.get(lab)
    if d is None or depth > 2:
        return []
    out = []
    for c, a in d["cmds"]:
        if c == "setmetatile" and len(a) >= 4:
            x, y, coll = _num(a[0]), _num(a[1]), door_coll(a[2], _num(a[3]))
            if x is not None and y is not None and coll is not None:
                out.append((x, y, coll))
        elif c == "call" and a:
            out += _tiles(labels, a[0], depth + 1)
        elif c in ("return", "end"):
            break
    return out


@lru_cache(None)
def load(map_dirs):
    """map_dirs: ((map_id, 地図のディレクトリ名), ...) → {map_id: [(条件, [(x, y, 衝突)])]}
    条件: ("always",) / ("flag_set", F) / ("flag_unset", F) / ("defeated", T) / ("not_defeated", T) / ("var", 比較, VAR, 値)"""
    labels = parse_scripts()
    out = {}
    for mid, dname in map_dirs:
        ms = labels.get(f"{dname}_MapScripts")
        if not ms:
            continue
        onload = [a[1] for c, a in ms["cmds"] if c == "map_script" and len(a) >= 2 and a[0] == "MAP_SCRIPT_ON_LOAD"]
        if not onload or onload[0] not in labels:
            continue
        rules = []
        direct = []
        for c, a in labels[onload[0]]["cmds"]:
            if len(a) == 1 and c.startswith("call_if_"):
                a = a[0].split()                   # 区切りのカンマが抜けた行（RocketHideout_B1F_OnLoad）
            if c in ("call_if_unset", "call_if_set") and len(a) >= 2:
                cond = ("flag_unset" if c.endswith("unset") else "flag_set", a[0])
                rules.append((cond, _tiles(labels, a[1])))
            elif c in ("call_if_defeated", "call_if_not_defeated") and len(a) >= 2:
                cond = ("not_defeated" if "not" in c else "defeated", a[0])
                rules.append((cond, _tiles(labels, a[1])))
            elif c in ("call_if_eq", "call_if_ne", "call_if_lt", "call_if_ge", "call_if_le", "call_if_gt") \
                    and len(a) >= 3 and a[0].startswith("VAR_") and not a[0].startswith("VAR_TEMP_") and _num(a[1]) is not None:
                # 変数の比較（チャンピオンロードの岩の壁: call_if_ne VAR_MAP_SCENE_VICTORY_ROAD_1F, 100, ...）。
                # VAR_TEMP_* は段階の状態に残らない（マップに入るたびに 0）ので扱わない（アジト B4F は TRAINER_BARRIERS）
                rules.append((("var", c[8:], a[0], _num(a[1])), _tiles(labels, a[2])))
            elif c == "call" and a:
                rules.append((("always",), _tiles(labels, a[0])))
            elif c == "setmetatile" and len(a) >= 4:
                x, y, coll = _num(a[0]), _num(a[1]), door_coll(a[2], _num(a[3]))
                if x is not None and y is not None and coll is not None:
                    direct.append((x, y, coll))
            elif c in ("end", "return"):
                break
        if direct:
            rules.append((("always",), direct))
        rules = [(c_, t_) for c_, t_ in rules if t_]
        if rules:
            out[mid] = rules
    return out


def active(cond, gs):
    flags = getattr(gs, "flags", set())
    beaten = getattr(gs, "defeated_trainers", set())
    k = cond[0]
    if k == "always":
        return True
    if k == "flag_set":
        return cond[1] in flags
    if k == "flag_unset":
        return cond[1] not in flags
    if k == "defeated":
        return cond[1] in beaten
    if k == "not_defeated":
        return cond[1] not in beaten
    if k == "var":
        _, op, name, want = cond
        cur = gs.var(name) if hasattr(gs, "var") else None
        if cur is None:
            cur = 0
        return {"eq": cur == want, "ne": cur != want, "lt": cur < want, "ge": cur >= want,
                "le": cur <= want, "gt": cur > want}[op]
    return False


def tiles_for(world, gs, maps=None):
    """いまの状態で (閉じるマス, 開くマス) の集合（(map_id, x, y)）"""
    table = load(tuple(sorted((mid, m.header.get("name_en")) for mid, m in world.maps.items() if m.header.get("name_en"))))
    closed, opened = set(), set()
    for mid, rules in table.items():
        if maps is not None and mid not in maps:
            continue
        for cond, tiles in rules:
            if not active(cond, gs):
                continue
            for x, y, coll in tiles:
                (closed if coll else opened).add((mid, x, y))
    return closed - opened, opened - closed
