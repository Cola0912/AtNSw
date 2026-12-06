"""イベントスクリプト（data/maps/*/scripts.inc, data/scripts/*.inc, data/event_scripts.s）の解析と、
NPC・フラグ・VAR の関係抽出。

- ラベル（"Name::" / "Name:"）単位で命令列に分割する
- 制御の流れ（goto / call / goto_if_* / call_if_* / switch-case / map_script / trainerbattle のイベントスクリプト引数）を辺とする
- NPC・イベントのスクリプトを根として到達可能な命令から「起こり得る効果」を集める
  （条件分岐は評価しない。到達可能＝起こり得る であり、必ず起こるとは限らない）
- ニューゲーム時のフラグ: EventScript_ResetAllMapFlags（src/new_game.c NewGameInitData から実行）
- オブジェクトはテンプレートの flag が立っていると出現しない（src/event_object_movement.c TrySpawnObjectEvents）
- FLAG_TEMP_* はマップ遷移で毎回クリアされる（include/constants/flags.h の TEMP_FLAGS、ClearTempFieldEventData）
"""
import json
import re
from collections import defaultdict, deque
from pathlib import Path

from common.paths import PFR

LABEL_RE = re.compile(r"^([A-Za-z_]\w*)::?\s*(?:@.*)?$")
CMD_RE = re.compile(r"^\s+([a-z_][a-z_0-9]*)\b\s*(.*?)\s*(?:@.*)?$")
EQU_RE = re.compile(r"^\s*\.equ\s+(\w+)\s*,\s*(\w+)")

FLOW_LAST_ARG = {"goto", "call"} | {f"{p}_if_{c}" for p in ("goto", "call")
                                      for c in ("eq", "ne", "lt", "ge", "le", "gt", "set", "unset", "defeated",
                                                "not_defeated", "questlog", "not_questlog")}
EFFECT_CMDS = {
    "setflag", "clearflag", "setvar", "addvar", "subvar", "copyvar", "removeobject", "addobject", "hideobjectat",
    "showobjectat", "setobjectxyperm", "setobjectxy", "setobjectmovementtype", "settrainerflag", "cleartrainerflag",
    "giveitem", "giveitem_msg", "finditem", "additem", "removeitem", "givemon", "warp", "warpsilent", "warpdoor",
    "warphole", "warpteleport", "setdynamicwarp", "setworldmapflag", "setmetatile", "special", "setrespawn",
    "trainerbattle_single", "trainerbattle_double", "trainerbattle_no_intro", "trainerbattle_rematch",
    "trainerbattle_rematch_double", "trainerbattle_earlyrival", "trainerbattle", "applymovement",
}
TRAINER_CMDS = {"trainerbattle_single", "trainerbattle_double", "trainerbattle_no_intro", "trainerbattle_rematch",
                "trainerbattle_rematch_double", "trainerbattle_earlyrival"}


def split_args(s):
    return [a.strip() for a in s.split(",")] if s else []


def script_files():
    return sorted(PFR.glob("data/maps/*/scripts.inc")) + sorted(PFR.glob("data/scripts/*.inc")) + [PFR / "data/event_scripts.s"]


def parse_scripts():
    """{label: {"file", "line", "map_dir", "cmds": [(cmd, args)], "next": 同じファイルの次のラベル}}"""
    labels = {}
    for f in script_files():
        rel = f.relative_to(PFR).as_posix()
        map_dir = f.parent.name if rel.startswith("data/maps/") else None
        equ = {}
        cur = None
        for i, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            m = EQU_RE.match(line)
            if m:
                equ[m.group(1)] = m.group(2)
                continue
            m = LABEL_RE.match(line)
            if m:
                prev, cur = cur, m.group(1)
                labels[cur] = {"file": rel, "line": i, "map_dir": map_dir, "cmds": []}
                if prev:
                    labels[prev]["next"] = cur   # ラベル末尾から次のラベルへ実行が続く場合に使う
                continue
            m = CMD_RE.match(line)
            if m and cur:
                args = [equ.get(a, a) for a in split_args(m.group(2))]
                labels[cur]["cmds"].append((m.group(1), args))
    return labels


def edges_of(cmds, labels):
    out = []
    for cmd, args in cmds:
        targets = []
        if cmd in FLOW_LAST_ARG and args:
            targets = [args[-1]]
        elif cmd == "case" and len(args) >= 2:
            targets = [args[-1]]
        elif cmd in ("map_script", "map_script_2") and args:
            targets = [args[-1]]
        elif cmd in TRAINER_CMDS or cmd == "trainerbattle":
            targets = args[1:]
        for t in targets:
            if t in labels:
                out.append((cmd, t))
    return out


def reachable(root, labels, limit=400):
    seen, q = {root}, deque([root])
    while q and len(seen) < limit:
        u = q.popleft()
        for _, v in edges_of(labels[u]["cmds"], labels):
            if v not in seen:
                seen.add(v)
                q.append(v)
    return seen


def effects_of(root, labels):
    """根から到達可能な命令の効果を種類別に集める"""
    eff = defaultdict(set)
    if root not in labels:
        return {}
    for lab in reachable(root, labels):
        for cmd, args in labels[lab]["cmds"]:
            if cmd not in EFFECT_CMDS or not args:
                continue
            if cmd == "setflag":
                eff["flags_set"].add(args[0])
            elif cmd == "clearflag":
                eff["flags_cleared"].add(args[0])
            elif cmd in ("setvar", "addvar", "subvar"):
                eff["vars_set"].add(f"{args[0]}{'=' if cmd == 'setvar' else ('+=' if cmd == 'addvar' else '-=')}{args[1] if len(args) > 1 else '?'}")
            elif cmd in ("removeobject", "hideobjectat"):
                eff["objects_removed"].add(",".join(args[:2]))
            elif cmd in ("addobject", "showobjectat"):
                eff["objects_added"].add(",".join(args[:2]))
            elif cmd in ("setobjectxyperm", "setobjectxy"):
                eff["objects_moved"].add(",".join(args[:3]))
            elif cmd in TRAINER_CMDS:
                eff["trainers"].add(args[0])
            elif cmd == "trainerbattle" and len(args) > 1:
                eff["trainers"].add(args[1])
            elif cmd in ("settrainerflag", "cleartrainerflag"):
                eff[cmd].add(args[0])
            elif cmd in ("giveitem", "giveitem_msg", "finditem", "additem"):
                eff["items_given"].add(args[0] if cmd != "giveitem_msg" else (args[1] if len(args) > 1 else args[0]))
            elif cmd == "removeitem":
                eff["items_removed"].add(args[0])
            elif cmd == "givemon":
                eff["mons_given"].add(args[0])
            elif cmd.startswith("warp") or cmd == "setdynamicwarp":
                eff["warps"].add(",".join(args[:3]))
            elif cmd == "setmetatile":
                eff["metatiles_changed"].add(",".join(args))
            elif cmd == "special":
                eff["specials"].add(args[0])
            elif cmd == "applymovement":
                eff["movements"].add(args[0])
            elif cmd == "setworldmapflag":
                eff["world_map_flags"].add(args[0])
    return {k: sorted(v) for k, v in eff.items()}


def initial_flags(labels):
    """EventScript_ResetAllMapFlags で立つフラグ（ニューゲーム開始時）"""
    lab = labels.get("EventScript_ResetAllMapFlags")
    if not lab:
        return []
    return [a[0] for c, a in lab["cmds"] if c == "setflag" and a]


def build_relations(labels, maps, npc_rows, event_rows):
    """npc_rows: DB npcs 行(dict) / event_rows: DB events 行(dict) / maps: {map_id: map.json名}"""
    init = set(initial_flags(labels))
    dir_to_map = {v: k for k, v in maps.items()}
    # LOCALID 名 → (map_id, npc_index)
    localid = {}
    for n in npc_rows:
        if n["local_id"]:
            localid[n["local_id"]] = (n["map_id"], n["npc_index"])
    npc_rel = []
    for n in npc_rows:
        root = n["script"] if n["script"] and n["script"] not in ("0x0", "0") else None
        eff = effects_of(root, labels) if root else {}
        flag = n["flag"] if n["flag"] not in (None, "", "0") else None
        npc_rel.append({
            "map_id": n["map_id"], "npc_index": n["npc_index"], "local_id": n["local_id"],
            "local_id_num": n["npc_index"] + 1,   # 既定の localId は配列順+1（map.json の並び）
            "graphics_id": n["graphics_id"], "visibility_flag": flag,
            "initially_hidden": bool(flag and flag in init),
            "temp_flag": bool(flag and flag.startswith("FLAG_TEMP_")),
            "script": root, "script_found": bool(root and root in labels),
            "effects": eff,
        })
    # 根ごとの効果（座標・BGイベント、マップスクリプト）
    ev_rel = []
    for e in event_rows:
        root = e["script"]
        if root and root in labels:
            ev_rel.append({"map_id": e["map_id"], "kind": e["kind"], "event_index": e["event_index"],
                           "x": e["x"], "y": e["y"], "script": root, "effects": effects_of(root, labels)})
    map_scripts = []
    for lab, d in labels.items():
        if d["map_dir"] and lab.endswith("_MapScripts"):
            mid = dir_to_map.get(d["map_dir"])
            map_scripts.append({"map_id": mid, "script": lab, "effects": effects_of(lab, labels)})
    # フラグ → 設定元・解除元・制御するNPC
    flag_rel = defaultdict(lambda: {"set_by": [], "cleared_by": [], "controls_npcs": [], "initially_set": False})
    for r in npc_rel:
        if r["visibility_flag"]:
            flag_rel[r["visibility_flag"]]["controls_npcs"].append([r["map_id"], r["npc_index"], r["graphics_id"]])
    # removeobject は対象オブジェクトの flag を立てる（RemoveObjectEventByLocalIdAndMap → FlagSet）。
    # 対象: LOCALID_* 名 / 数値（現在マップの localId = 配列順+1）/ VAR_LAST_TALKED（話しかけたNPC自身）
    by_idx = {(n["map_id"], n["npc_index"]): n for n in npc_rows}

    def resolve(lid, root_map, root_npc):
        if lid == "VAR_LAST_TALKED":
            return root_npc
        if lid in localid:
            return localid[lid]
        if re.fullmatch(r"\d+|0x[0-9A-Fa-f]+", lid) and root_map:
            return (root_map, int(lid, 0) - 1)
        return None

    def apply_remove(rec, root_map, root_npc):
        res = []
        for o in rec["effects"].get("objects_removed", []):
            parts = o.split(",")
            lid = parts[0]
            if len(parts) > 1 and parts[1].startswith("MAP_"):
                root_map = parts[1]   # removeobject/hideobjectat の map 引数
            tgt = resolve(lid, root_map, root_npc)
            n = by_idx.get(tgt) if tgt else None
            fl = n["flag"] if n and n["flag"] not in (None, "", "0") else None
            res.append({"arg": o, "map_id": tgt[0] if tgt else None, "npc_index": tgt[1] if tgt else None, "flag": fl})
            if fl:
                lst = rec["effects"].setdefault("flags_set_by_removeobject", [])
                if fl not in lst:
                    lst.append(fl)
        if res:
            rec["objects_removed_resolved"] = res

    for r in npc_rel:
        apply_remove(r, r["map_id"], (r["map_id"], r["npc_index"]))
    for r in ev_rel:
        apply_remove(r, r["map_id"], None)
    for r in map_scripts:
        apply_remove(r, r["map_id"], None)
    owners = [("npc", f"{r['map_id']}#{r['npc_index']}", r["effects"]) for r in npc_rel] + \
             [("event", f"{r['map_id']}#{r['kind']}{r['event_index']}", r["effects"]) for r in ev_rel] + \
             [("map_script", r["map_id"] or r["script"], r["effects"]) for r in map_scripts]
    for kind, owner, eff in owners:
        for f in eff.get("flags_set", []):
            flag_rel[f]["set_by"].append(f"{kind}:{owner}")
        for f in eff.get("flags_set_by_removeobject", []):
            flag_rel[f]["set_by"].append(f"{kind}:{owner}(removeobject)")
        for f in eff.get("flags_cleared", []):
            flag_rel[f]["cleared_by"].append(f"{kind}:{owner}")
    for f in init:
        flag_rel[f]["initially_set"] = True
        flag_rel[f]["set_by"].append("new_game:EventScript_ResetAllMapFlags")
    return {"initial_flags": sorted(init), "npcs": npc_rel, "events": ev_rel, "map_scripts": map_scripts,
            "flags": dict(flag_rel)}
