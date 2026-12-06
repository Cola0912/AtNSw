"""解析結果を SQLite / JSON / NumPy / CSV に出力する。
すべての行に source_file（元データの相対パス）と source_index（配列内の位置）を持たせ、元データとの対応を追跡できるようにする。"""
import csv
import json
import re
import sqlite3
from pathlib import Path

import numpy as np

from common.paths import PFR, PROCESSED, DB_PATH, UNKNOWN
from parsers.behaviors import load_behavior_constants, load_behavior_functions, build_categories
from parsers.encounters import load_encounters
from parsers.maps import load_layouts, load_maps
from parsers.source_meta import pokefirered_meta
from parsers.terrain import tile_attributes, derive_flags, FLAG_NAMES
from parsers.tilesets import load_tilesets

SCHEMA = """
CREATE TABLE source_metadata(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE game_versions(version TEXT PRIMARY KEY, build TEXT, sha1 TEXT, language TEXT, verified TEXT, note TEXT);
CREATE TABLE maps(map_id TEXT PRIMARY KEY, name_en TEXT, mapsec_name_en TEXT, name_ja TEXT, map_group INTEGER, map_num INTEGER,
  group_name TEXT, region_map_section TEXT, map_type TEXT, is_outdoor INTEGER, is_indoor INTEGER, allow_cycling INTEGER,
  allow_running INTEGER, allow_escaping INTEGER, allow_fly INTEGER, requires_flash INTEGER, music TEXT, weather TEXT,
  floor_number INTEGER, battle_scene TEXT, show_map_name INTEGER, layout_id TEXT, width INTEGER, height INTEGER,
  primary_tileset TEXT, secondary_tileset TEXT, source_file TEXT);
CREATE UNIQUE INDEX idx_maps_group_num ON maps(map_group, map_num);
CREATE TABLE map_tiles(map_id TEXT, x INTEGER, y INTEGER, raw INTEGER, metatile_id INTEGER, collision INTEGER, elevation INTEGER,
  behavior INTEGER, behavior_name TEXT, terrain INTEGER, encounter_type INTEGER, layer_type INTEGER, flags INTEGER,
  PRIMARY KEY(map_id, x, y)) WITHOUT ROWID;
CREATE INDEX idx_tiles_behavior ON map_tiles(behavior);
CREATE TABLE map_connections(map_id TEXT, direction TEXT, dest_map TEXT, offset INTEGER, source_file TEXT, source_index INTEGER);
CREATE INDEX idx_conn_map ON map_connections(map_id);
CREATE TABLE warps(map_id TEXT, warp_id INTEGER, x INTEGER, y INTEGER, elevation INTEGER, dest_map TEXT, dest_warp_id TEXT,
  dest_x INTEGER, dest_y INTEGER, behavior_name TEXT, resolved INTEGER, source_file TEXT, source_index INTEGER,
  PRIMARY KEY(map_id, warp_id));
CREATE INDEX idx_warps_xy ON warps(map_id, x, y);
CREATE TABLE npcs(map_id TEXT, npc_index INTEGER, local_id TEXT, type TEXT, graphics_id TEXT, x INTEGER, y INTEGER, elevation INTEGER,
  movement_type TEXT, movement_range_x INTEGER, movement_range_y INTEGER, trainer_type TEXT, trainer_sight INTEGER,
  script TEXT, flag TEXT, target_map TEXT, target_local_id TEXT, source_file TEXT, PRIMARY KEY(map_id, npc_index));
CREATE INDEX idx_npcs_xy ON npcs(map_id, x, y);
CREATE TABLE trainers(map_id TEXT, npc_index INTEGER, local_id TEXT, x INTEGER, y INTEGER, trainer_type TEXT, sight_range INTEGER,
  facing TEXT, script TEXT, flag TEXT);
CREATE TABLE events(map_id TEXT, kind TEXT, event_index INTEGER, type TEXT, x INTEGER, y INTEGER, elevation INTEGER, script TEXT,
  var TEXT, var_value TEXT, player_facing_dir TEXT, source_file TEXT);
CREATE INDEX idx_events_xy ON events(map_id, x, y);
CREATE TABLE event_flags(name TEXT PRIMARY KEY, kind TEXT, value TEXT, referenced_in TEXT);
CREATE TABLE items(map_id TEXT, npc_index INTEGER, x INTEGER, y INTEGER, item TEXT, script TEXT, flag TEXT);
CREATE TABLE hidden_items(map_id TEXT, event_index INTEGER, x INTEGER, y INTEGER, elevation INTEGER, item TEXT, quantity INTEGER,
  underfoot INTEGER, flag TEXT);
CREATE TABLE tilesets(symbol TEXT PRIMARY KEY, is_secondary INTEGER, dir TEXT, num_tiles INTEGER, num_metatiles INTEGER,
  num_palettes INTEGER, errors TEXT);
CREATE TABLE metatile_behaviors(value INTEGER PRIMARY KEY, name TEXT, categories TEXT);
CREATE TABLE behavior_functions(name TEXT PRIMARY KEY, kind TEXT, behaviors TEXT);
CREATE TABLE wild_encounters(map_id TEXT, version TEXT, method TEXT, encounter_rate INTEGER, slot INTEGER, species TEXT,
  min_level INTEGER, max_level INTEGER, slot_rate_percent TEXT, base_label TEXT);
CREATE INDEX idx_wild_map ON wild_encounters(map_id, version);
CREATE TABLE scripts(label TEXT PRIMARY KEY, file TEXT, line INTEGER, map_dir TEXT, num_cmds INTEGER);
CREATE TABLE script_commands(label TEXT, idx INTEGER, cmd TEXT, args TEXT, PRIMARY KEY(label, idx));
CREATE INDEX idx_script_cmd ON script_commands(cmd);
CREATE TABLE script_edges(src TEXT, dst TEXT, cmd TEXT);
CREATE INDEX idx_script_edges ON script_edges(src);
CREATE TABLE npc_relations(map_id TEXT, npc_index INTEGER, local_id TEXT, local_id_num INTEGER, graphics_id TEXT,
  visibility_flag TEXT, initially_hidden INTEGER, temp_flag INTEGER, script TEXT, trainers TEXT, effects TEXT,
  objects_removed TEXT, PRIMARY KEY(map_id, npc_index));
CREATE INDEX idx_npcrel_flag ON npc_relations(visibility_flag);
CREATE TABLE event_relations(map_id TEXT, kind TEXT, event_index INTEGER, x INTEGER, y INTEGER, script TEXT, effects TEXT,
  objects_removed TEXT);
CREATE TABLE map_script_relations(map_id TEXT, script TEXT, effects TEXT, objects_removed TEXT);
CREATE TABLE flag_relations(flag TEXT PRIMARY KEY, initially_set INTEGER, set_by TEXT, cleared_by TEXT, controls_npcs TEXT);
CREATE TABLE initial_flags(flag TEXT PRIMARY KEY, source TEXT);
"""

FACING = {"MOVEMENT_TYPE_FACE_UP": "up", "MOVEMENT_TYPE_FACE_DOWN": "down", "MOVEMENT_TYPE_FACE_LEFT": "left",
          "MOVEMENT_TYPE_FACE_RIGHT": "right"}


def _int(v, default=None):
    try:
        return int(v, 0) if isinstance(v, str) else int(v)
    except (TypeError, ValueError):
        return default


def _defines(path, prefix):
    out = {}
    for name, val in re.findall(rf"#define\s+({prefix}\w+)\s+(.+?)\s*(?://.*)?$", (PFR / path).read_text(encoding="utf-8"), re.M):
        out[name] = val.strip()
    return out


def _item_scripts():
    """スクリプトラベル → finditem/giveitem の ITEM_"""
    out = {}
    files = list((PFR / "data/scripts").glob("*.inc")) + list((PFR / "data/maps").glob("*/scripts.inc"))
    for p in files:
        label = None
        for line in p.read_text(encoding="utf-8").splitlines():
            m = re.match(r"^(\w+)::", line)
            if m:
                label = m.group(1); continue
            m = re.match(r"\s*finditem\s+(ITEM_\w+)", line)
            if m and label and label not in out:
                out[label] = m.group(1)
    return out


def build(db_path: Path = DB_PATH, log=print) -> dict:
    stats = {}
    meta = pokefirered_meta()
    consts = load_behavior_constants()
    funcs = load_behavior_functions()
    cats, unresolved = build_categories(funcs, consts)
    names_by_val = {}
    for n, v in consts.items():
        names_by_val.setdefault(v, n)
    tilesets = load_tilesets()
    layouts = load_layouts()
    maps = load_maps(layouts)
    encounters = load_encounters()
    item_scripts = _item_scripts()
    flags_def = _defines("include/constants/flags.h", "FLAG_")
    vars_def = _defines("include/constants/vars.h", "VAR_")

    db_path.parent.mkdir(parents=True, exist_ok=True)
    if db_path.exists():
        db_path.unlink()
    con = sqlite3.connect(db_path)
    con.executescript(SCHEMA)

    # メタデータ・版
    for k, v in meta.items():
        con.execute("INSERT INTO source_metadata VALUES(?,?)", (k, json.dumps(v, ensure_ascii=False) if not isinstance(v, str) else v))
    con.execute("INSERT INTO source_metadata VALUES(?,?)", ("unresolved_behavior_categories", json.dumps(unresolved, ensure_ascii=False)))
    for build_name, sha in meta["target_builds"].items():
        con.execute("INSERT INTO game_versions VALUES(?,?,?,?,?,?)",
                    (build_name, build_name, sha, "English", "UNVERIFIED", "pokefirered のビルド対象。実機（日本語Switch版）との一致は未検証"))
    con.execute("INSERT INTO game_versions VALUES(?,?,?,?,?,?)",
                ("firered_switch_jpn", UNKNOWN, UNKNOWN, "Japanese", "UNVERIFIED", "実際に操作する版。pokefirered の対象外。差分は別管理する"))

    # 動作属性
    cat_by_val = {}
    for c, vals in cats.items():
        for v in vals:
            cat_by_val.setdefault(v, []).append(c)
    for v in sorted(names_by_val):
        con.execute("INSERT INTO metatile_behaviors VALUES(?,?,?)", (v, names_by_val[v], ",".join(sorted(cat_by_val.get(v, [])))))
    for n, f in funcs.items():
        con.execute("INSERT INTO behavior_functions VALUES(?,?,?)", (n, f["kind"], ",".join(f["behaviors"])))

    for sym, t in tilesets.items():
        con.execute("INSERT INTO tilesets VALUES(?,?,?,?,?,?,?)",
                    (sym, int(t.is_secondary), str(t.dir.relative_to(PFR)) if t.dir else None,
                     None if t.tiles is None else len(t.tiles), None if t.metatiles is None else len(t.metatiles),
                     len(t.palettes), "; ".join(t.errors)))

    npy_dir = PROCESSED / "npy"; npy_dir.mkdir(parents=True, exist_ok=True)
    json_dir = PROCESSED / "json"; json_dir.mkdir(parents=True, exist_ok=True)
    flag_refs = {}
    ok, failed, total_tiles = 0, [], 0
    counts = dict(npcs=0, warps=0, events=0, trainers=0, items=0, hidden_items=0, connections=0)
    warp_tab = {m.id: m.json.get("warp_events") or [] for m in maps.values()}

    for m in maps.values():
        src = f"data/maps/{m.name}/map.json"
        h = m.header()
        con.execute("INSERT INTO maps VALUES(" + ",".join("?" * 27) + ")", (
            h["map_id"], h["name_en"], h["mapsec_name_en"], h["name_ja"], h["group"], h["num"], h["group_name"],
            h["region_map_section"], h["map_type"], int(h["is_outdoor"]), int(h["is_indoor"]), h["allow_cycling"],
            h["allow_running"], h["allow_escaping"], int(h["allow_fly"]), h["requires_flash"], h["music"], h["weather"],
            h["floor_number"], h["battle_scene"], h["show_map_name"], h["layout_id"], h["width"], h["height"],
            h["primary_tileset"], h["secondary_tileset"], src))
        lay = m.layout
        if lay is None or lay.grid is None or m.errors:
            failed.append((m.id, m.errors + (lay.errors if lay else [])))
            continue
        a = tile_attributes(lay, tilesets)
        fl = derive_flags(a["behavior"], cats)
        bits = np.zeros(lay.grid.shape, dtype=np.int64)
        for i, n in enumerate(FLAG_NAMES):
            bits |= fl[n].astype(np.int64) << i
        H, W = lay.grid.shape
        rows = []
        mt, co, el = lay.metatile, lay.collision, lay.elevation
        for y in range(H):
            for x in range(W):
                b = int(a["behavior"][y, x])
                rows.append((m.id, x, y, int(lay.grid[y, x]), int(mt[y, x]), int(co[y, x]), int(el[y, x]), b,
                             names_by_val.get(b, UNKNOWN), int(a["terrain"][y, x]), int(a["encounter_type"][y, x]),
                             int(a["layer_type"][y, x]), int(bits[y, x])))
        con.executemany("INSERT INTO map_tiles VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
        total_tiles += H * W
        np.savez_compressed(npy_dir / f"{m.id}.npz", raw=lay.grid, metatile=mt, collision=co, elevation=el,
                            behavior=a["behavior"], terrain=a["terrain"], encounter_type=a["encounter_type"],
                            layer_type=a["layer_type"], flags=bits)

        for i, c in enumerate(m.json.get("connections") or []):
            con.execute("INSERT INTO map_connections VALUES(?,?,?,?,?,?)", (m.id, c["direction"], c["map"], c["offset"], src, i))
            counts["connections"] += 1
        for i, w in enumerate(m.json.get("warp_events") or []):
            dm, dw = w["dest_map"], str(w["dest_warp_id"])
            dx = dy = None; resolved = 0
            dwi = _int(dw)
            if dm in warp_tab and dwi is not None and dwi < len(warp_tab[dm]):
                dx, dy = warp_tab[dm][dwi]["x"], warp_tab[dm][dwi]["y"]; resolved = 1
            bname = UNKNOWN
            if 0 <= w["y"] < H and 0 <= w["x"] < W:
                bname = names_by_val.get(int(a["behavior"][w["y"], w["x"]]), UNKNOWN)
            con.execute("INSERT INTO warps VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (m.id, i, w["x"], w["y"], w.get("elevation"), dm, dw, dx, dy, bname, resolved, src, i))
            counts["warps"] += 1
        for i, o in enumerate(m.json.get("object_events") or []):
            sight = _int(o.get("trainer_sight_or_berry_tree_id"), 0)
            con.execute("INSERT INTO npcs VALUES(" + ",".join("?" * 18) + ")", (
                m.id, i, o.get("local_id"), o.get("type"), o.get("graphics_id"), o["x"], o["y"], o.get("elevation"),
                o.get("movement_type"), o.get("movement_range_x"), o.get("movement_range_y"), o.get("trainer_type"),
                sight, o.get("script"), o.get("flag"), o.get("target_map"), o.get("target_local_id"), src))
            counts["npcs"] += 1
            if o.get("trainer_type") not in (None, "TRAINER_TYPE_NONE"):
                con.execute("INSERT INTO trainers VALUES(?,?,?,?,?,?,?,?,?,?)", (
                    m.id, i, o.get("local_id"), o["x"], o["y"], o["trainer_type"], sight,
                    FACING.get(o.get("movement_type"), UNKNOWN), o.get("script"), o.get("flag")))
                counts["trainers"] += 1
            if o.get("graphics_id") == "OBJ_EVENT_GFX_ITEM_BALL":
                con.execute("INSERT INTO items VALUES(?,?,?,?,?,?,?)", (
                    m.id, i, o["x"], o["y"], item_scripts.get(o.get("script"), UNKNOWN), o.get("script"), o.get("flag")))
                counts["items"] += 1
            if o.get("flag", "0") not in ("0", None):
                flag_refs.setdefault(o["flag"], set()).add(m.id)
        for kind in ("coord_events", "bg_events"):
            for i, e in enumerate(m.json.get(kind) or []):
                con.execute("INSERT INTO events VALUES(?,?,?,?,?,?,?,?,?,?,?,?)", (
                    m.id, kind, i, e.get("type"), e["x"], e["y"], e.get("elevation"), e.get("script"),
                    e.get("var"), str(e.get("var_value")) if "var_value" in e else None, e.get("player_facing_dir"), src))
                counts["events"] += 1
                if e.get("type") == "hidden_item":
                    con.execute("INSERT INTO hidden_items VALUES(?,?,?,?,?,?,?,?,?)", (
                        m.id, i, e["x"], e["y"], e.get("elevation"), e.get("item"), e.get("quantity"),
                        int(bool(e.get("underfoot"))), e.get("flag")))
                    counts["hidden_items"] += 1
                    if e.get("flag"):
                        flag_refs.setdefault(e["flag"], set()).add(m.id)
                if e.get("var"):
                    flag_refs.setdefault(e["var"], set()).add(m.id)
        # JSON（外部連携用）: ヘッダ＋イベント類。タイルはNPZ側
        (json_dir / f"{m.id}.json").write_text(json.dumps({
            "header": h, "connections": m.json.get("connections") or [], "warp_events": m.json.get("warp_events") or [],
            "object_events": m.json.get("object_events") or [], "coord_events": m.json.get("coord_events") or [],
            "bg_events": m.json.get("bg_events") or [], "npz": f"npy/{m.id}.npz"}, ensure_ascii=False, indent=1), encoding="utf-8")
        ok += 1

    for name, val in flags_def.items():
        con.execute("INSERT OR REPLACE INTO event_flags VALUES(?,?,?,?)", (name, "flag", val, ",".join(sorted(flag_refs.get(name, [])))))
    for name, val in vars_def.items():
        con.execute("INSERT OR REPLACE INTO event_flags VALUES(?,?,?,?)", (name, "var", val, ",".join(sorted(flag_refs.get(name, [])))))
    con.executemany("INSERT INTO wild_encounters VALUES(?,?,?,?,?,?,?,?,?,?)", [
        (r["map_id"], r["version"], r["method"], r["encounter_rate"], r["slot"], r["species"], r["min_level"],
         r["max_level"], str(r["slot_rate_percent"]), r["base_label"]) for r in encounters])
    con.commit()
    counts.update(write_script_relations(con, maps))
    con.commit()

    # CSV（検証・集計用）
    csv_dir = PROCESSED / "csv"; csv_dir.mkdir(parents=True, exist_ok=True)
    for table in ("maps", "map_connections", "warps", "npcs", "trainers", "events", "items", "hidden_items",
                  "tilesets", "metatile_behaviors", "wild_encounters", "game_versions", "npc_relations",
                  "flag_relations", "initial_flags"):
        cur = con.execute(f"SELECT * FROM {table}")
        with open(csv_dir / f"{table}.csv", "w", newline="", encoding="utf-8-sig") as fp:
            w = csv.writer(fp); w.writerow([d[0] for d in cur.description]); w.writerows(cur)
    con.execute("VACUUM")
    con.close()
    (PROCESSED / "source_metadata.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    stats.update(maps_total=len(maps), maps_ok=ok, maps_failed=failed, total_tiles=total_tiles,
                 layouts_total=len(layouts), tilesets_total=len(tilesets), wild_rows=len(encounters),
                 behavior_unresolved=unresolved, db_bytes=db_path.stat().st_size, **counts)
    log(json.dumps({k: v for k, v in stats.items()}, ensure_ascii=False, default=str))
    return stats


def write_script_relations(con, maps) -> dict:
    """イベントスクリプト解析結果（NPC・フラグ・VAR の関係）を書き込む。parsers/scripts.py 参照"""
    from parsers.scripts import parse_scripts, build_relations, edges_of
    labels = parse_scripts()
    con.row_factory = sqlite3.Row
    npcs = [dict(r) for r in con.execute("SELECT * FROM npcs")]
    evs = [dict(r) for r in con.execute("SELECT * FROM events")]
    con.row_factory = None
    rel = build_relations(labels, {mid: m.name for mid, m in maps.items()}, npcs, evs)
    j = lambda v: json.dumps(v, ensure_ascii=False)
    for lab, d in labels.items():
        con.execute("INSERT INTO scripts VALUES(?,?,?,?,?)", (lab, d["file"], d["line"], d["map_dir"], len(d["cmds"])))
        con.executemany("INSERT INTO script_commands VALUES(?,?,?,?)",
                        [(lab, i, c, ",".join(a)) for i, (c, a) in enumerate(d["cmds"])])
        con.executemany("INSERT INTO script_edges VALUES(?,?,?)", [(lab, dst, c) for c, dst in edges_of(d["cmds"], labels)])
    for r in rel["npcs"]:
        con.execute("INSERT INTO npc_relations VALUES(?,?,?,?,?,?,?,?,?,?,?,?)", (
            r["map_id"], r["npc_index"], r["local_id"], r["local_id_num"], r["graphics_id"], r["visibility_flag"],
            int(r["initially_hidden"]), int(r["temp_flag"]), r["script"], j(r["effects"].get("trainers", [])),
            j(r["effects"]), j(r.get("objects_removed_resolved", []))))
    for r in rel["events"]:
        con.execute("INSERT INTO event_relations VALUES(?,?,?,?,?,?,?,?)", (
            r["map_id"], r["kind"], r["event_index"], r["x"], r["y"], r["script"], j(r["effects"]),
            j(r.get("objects_removed_resolved", []))))
    for r in rel["map_scripts"]:
        con.execute("INSERT INTO map_script_relations VALUES(?,?,?,?)", (
            r["map_id"], r["script"], j(r["effects"]), j(r.get("objects_removed_resolved", []))))
    for f, d in rel["flags"].items():
        con.execute("INSERT INTO flag_relations VALUES(?,?,?,?,?)", (
            f, int(d["initially_set"]), j(d["set_by"]), j(d["cleared_by"]), j(d["controls_npcs"])))
    for f in rel["initial_flags"]:
        con.execute("INSERT INTO initial_flags VALUES(?,?)", (f, "data/event_scripts.s EventScript_ResetAllMapFlags"))
    allr = [x for r in rel["npcs"] + rel["events"] + rel["map_scripts"] for x in r.get("objects_removed_resolved", [])]
    return {"script_labels": len(labels), "npc_relations": len(rel["npcs"]), "flag_relations": len(rel["flags"]),
            "initial_flags": len(rel["initial_flags"]), "initially_hidden_npcs": sum(r["initially_hidden"] for r in rel["npcs"]),
            "removeobject_total": len(allr), "removeobject_unresolved": sum(1 for x in allr if x["map_id"] is None)}
