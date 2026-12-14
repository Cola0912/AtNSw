"""自動テスト（unittest）。実行: python -m unittest discover -s tests -v
前提: scripts/build_database.py と scripts/render_maps.py を実行済みであること"""
import json
import sqlite3
import sys
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from common.paths import DB_PATH, PROCESSED, MAPS_IMG, TEMPLATES, PFR  # noqa: E402
from navigation.world import World, MapData, DIR_SOUTH, DIR_NORTH  # noqa: E402
from navigation.pathfind import (Planner, State, Caps, Options, Costs, find_route, find_path_in_map,  # noqa: E402
                                 elevation_mismatch, update_elevation, elevations_compatible)

_W = None


def world():
    global _W
    if _W is None:
        _W = World()
    return _W


# ---------------- データ取得・解析 ----------------
class TestParsing(unittest.TestCase):
    def test_all_maps_parsed(self):
        from parsers.maps import load_maps, list_map_dirs
        maps = load_maps()
        self.assertEqual(len(maps), len(list_map_dirs()))
        self.assertEqual(len(maps), 425)
        self.assertFalse([m for m in maps.values() if m.errors])

    def test_mapbin_bitfields(self):
        from parsers.maps import Layout
        lay = Layout("x", "x", 2, 1, "a", "b", "", "", 2, 2)
        lay.grid = np.array([[0x3C05, 0xF3FF]], np.uint16)
        self.assertEqual(lay.metatile.tolist(), [[5, 1023]])
        self.assertEqual(lay.collision.tolist(), [[3, 0]])
        self.assertEqual(lay.elevation.tolist(), [[3, 15]])

    def test_tilesets_no_errors(self):
        from parsers.tilesets import load_tilesets
        ts = load_tilesets()
        self.assertEqual(len(ts), 68)
        self.assertFalse({k: v.errors for k, v in ts.items() if v.errors})

    def test_attr_decode(self):
        from parsers.tilesets import decode_attr
        a = (2 << 29) | (1 << 24) | (2 << 9) | 0x15
        self.assertEqual(decode_attr(a, "behavior"), 0x15)
        self.assertEqual(decode_attr(a, "terrain"), 2)
        self.assertEqual(decode_attr(a, "encounter_type"), 1)
        self.assertEqual(decode_attr(a, "layer_type"), 2)

    def test_behavior_categories(self):
        from parsers.behaviors import load_behavior_constants, load_behavior_functions, build_categories
        c = load_behavior_constants()
        cats, unresolved = build_categories(load_behavior_functions(), c)
        self.assertEqual(unresolved, [])
        self.assertIn(c["MB_TALL_GRASS"], cats["tall_grass"])
        self.assertEqual(cats["escalator"], {c["MB_UP_ESCALATOR"], c["MB_DOWN_ESCALATOR"]} |
                         set(range(c["MB_UP_ESCALATOR"], c["MB_DOWN_ESCALATOR"] + 1)))


# ---------------- DB ----------------
class TestDatabase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.con = sqlite3.connect(DB_PATH)

    @classmethod
    def tearDownClass(cls):
        cls.con.close()

    def q(self, sql, *a):
        return self.con.execute(sql, a).fetchall()

    def test_tables(self):
        names = {r[0] for r in self.q("SELECT name FROM sqlite_master WHERE type='table'")}
        for t in ("maps", "map_tiles", "map_connections", "warps", "npcs", "trainers", "events", "event_flags",
                  "items", "hidden_items", "tilesets", "metatile_behaviors", "wild_encounters", "source_metadata",
                  "game_versions"):
            self.assertIn(t, names)

    def test_counts(self):
        self.assertEqual(self.q("SELECT count(*) FROM maps")[0][0], 425)
        tiles = self.q("SELECT sum(width*height) FROM maps")[0][0]
        self.assertEqual(self.q("SELECT count(*) FROM map_tiles")[0][0], tiles)

    def test_tile_values(self):
        self.assertEqual(self.q("SELECT count(*) FROM map_tiles WHERE metatile_id >= 1024 OR collision > 3 OR elevation > 15")[0][0], 0)
        self.assertEqual(self.q("SELECT count(*) FROM map_tiles WHERE behavior < 0")[0][0], 0)

    def test_warps_resolved_or_dynamic(self):
        bad = self.q("SELECT map_id, warp_id, dest_map FROM warps WHERE resolved=0 AND dest_map != 'MAP_DYNAMIC'")
        self.assertEqual(bad, [])

    def test_warp_dest_inside(self):
        bad = self.q("""SELECT w.map_id, w.warp_id FROM warps w JOIN maps m ON m.map_id = w.dest_map
                        WHERE w.resolved=1 AND (w.dest_x >= m.width OR w.dest_y >= m.height OR w.dest_x < 0 OR w.dest_y < 0)""")
        self.assertEqual(bad, [])

    def test_connections_dest_exist(self):
        self.assertEqual(self.q("SELECT count(*) FROM map_connections WHERE dest_map NOT IN (SELECT map_id FROM maps)")[0][0], 0)

    def test_source_metadata(self):
        meta = dict(self.q("SELECT key, value FROM source_metadata"))
        self.assertIn("commit", meta)
        self.assertEqual(len(meta["commit"]), 40)

    def test_npz_matches_db(self):
        for mid, w, h in self.q("SELECT map_id, width, height FROM maps LIMIT 40"):
            d = np.load(PROCESSED / "npy" / f"{mid}.npz")
            self.assertEqual(d["metatile"].shape, (h, w))

    def test_pallet_town_known_values(self):
        # map.json の warp_events と一致すること（data/maps/PalletTown/map.json）
        j = json.loads((PFR / "data/maps/PalletTown/map.json").read_text(encoding="utf-8"))
        rows = self.q("SELECT x, y, dest_map FROM warps WHERE map_id='MAP_PALLET_TOWN' ORDER BY warp_id")
        self.assertEqual(rows, [(e["x"], e["y"], e["dest_map"]) for e in j["warp_events"]])

    def test_encounter_versions(self):
        vers = {r[0] for r in self.q("SELECT DISTINCT version FROM wild_encounters")}
        self.assertEqual(vers, {"FIRERED", "LEAFGREEN"})   # base_label 接尾辞 _FireRed/_LeafGreen を大文字化して格納


# ---------------- 画像 ----------------
class TestRendering(unittest.TestCase):
    def test_render_size_and_determinism(self):
        from parsers.maps import load_maps
        from parsers.tilesets import load_tilesets
        from rendering.render import MetatileRenderer
        maps = load_maps()
        mr = MetatileRenderer(load_tilesets())
        lay = maps["MAP_PALLET_TOWN"].layout
        a, miss = mr.render_layout(lay)
        b, _ = MetatileRenderer(load_tilesets()).render_layout(lay)
        self.assertEqual(a.shape, (lay.height * 16, lay.width * 16, 3))
        self.assertEqual(miss, 0)
        self.assertTrue(np.array_equal(a, b))

    def test_template_equals_terrain(self):
        import cv2
        t = cv2.imread(str(TEMPLATES / "MAP_PALLET_TOWN.png"))
        r = cv2.imread(str(MAPS_IMG / "MAP_PALLET_TOWN" / "terrain.png"))
        self.assertTrue(np.array_equal(t, r))

    def test_all_kinds_exist(self):
        from rendering.render import KINDS
        for k in KINDS:
            self.assertTrue((MAPS_IMG / "MAP_VIRIDIAN_FOREST" / f"{k}.png").exists(), k)
        self.assertEqual(len(list(TEMPLATES.glob("*.png"))), 425)


# ---------------- 移動規則（合成マップ） ----------------
def synth(w, mid, rows, beh=None, elev=3, terrain=None, conns=None):
    """rows: 文字列リスト。'#'=衝突, '.'=通行可"""
    h, wd = len(rows), len(rows[0])
    col = np.array([[1 if c == "#" else 0 for c in r] for r in rows], np.int16)
    el = np.full((h, wd), elev, np.int16) if np.isscalar(elev) else np.array(elev, np.int16)
    b = np.zeros((h, wd), np.int32) if beh is None else np.array(beh, np.int32)
    te = np.zeros((h, wd), np.int16) if terrain is None else np.array(terrain, np.int16)
    m = MapData(mid, wd, h, col, el, b, te, np.zeros((h, wd), np.int16),
                {"map_id": mid, "allow_running": 1})
    m.connections = conns or {}
    w.maps[mid] = m
    return m


class TestRules(unittest.TestCase):
    def setUp(self):
        self.w = world()
        self.bv = self.w.bvals
        self._added = []

    def tearDown(self):
        for k in self._added:
            self.w.maps.pop(k, None)

    def mk(self, mid, *a, **k):
        self._added.append(mid)
        return synth(self.w, mid, *a, **k)

    def moves(self, s, caps=None, opts=None):
        p = Planner(self.w, Costs(), caps or Caps(), opts or Options(ignore_trainers=True))
        return {(st.direction, st.action): ns for ns, st in p.neighbors(s)}

    def test_elevation_functions(self):
        self.assertFalse(elevation_mismatch(0, 4))
        self.assertFalse(elevation_mismatch(3, 0))
        self.assertFalse(elevation_mismatch(3, 15))
        self.assertTrue(elevation_mismatch(3, 4))
        self.assertEqual(update_elevation(3, 3, 15), 3)
        self.assertEqual(update_elevation(3, 15, 4), 3)
        self.assertEqual(update_elevation(3, 3, 4), 4)
        self.assertTrue(elevations_compatible(0, 5))
        self.assertFalse(elevations_compatible(3, 4))

    def test_wall_blocks(self):
        self.mk("T_WALL", ["...", ".#.", "..."])
        mv = self.moves(State("T_WALL", 1, 0, 3, False))
        self.assertNotIn(("DOWN", "walk"), mv)
        self.assertIn(("LEFT", "walk"), mv)

    def test_directional_block(self):
        beh = [[0] * 3 for _ in range(3)]
        beh[1][1] = self.bv["MB_IMPASSABLE_SOUTH"]  # IsSouthBlocked
        self.mk("T_DIR", ["...", "...", "..."], beh)
        # 南ブロックのマスから南へは出られない
        self.assertNotIn(("DOWN", "walk"), self.moves(State("T_DIR", 1, 1, 3, False)))
        # 南から北向きにそのマスへ入るのも不可（進入先が IsSouthBlocked）
        self.assertNotIn(("UP", "walk"), self.moves(State("T_DIR", 1, 2, 3, False)))
        # 北から南向きに入るのは可
        self.assertIn(("DOWN", "walk"), self.moves(State("T_DIR", 1, 0, 3, False)))

    def test_elevation_mismatch_blocks(self):
        self.mk("T_EL", ["...", "..."], elev=[[3, 4, 3], [3, 3, 3]])
        mv = self.moves(State("T_EL", 0, 0, 3, False))
        self.assertNotIn(("RIGHT", "walk"), mv)
        self.assertIn(("DOWN", "walk"), mv)

    def test_ledge(self):
        # 実データの段差マスは衝突ビット1（MB_JUMP_* 全1042マス）。段差判定は衝突判定より先
        beh = [[0] * 3 for _ in range(4)]
        beh[1][1] = self.bv["MB_JUMP_SOUTH"]
        self.mk("T_LEDGE", ["...", ".#.", "...", "..."], beh)
        mv = self.moves(State("T_LEDGE", 1, 0, 3, False))
        self.assertEqual((mv[("DOWN", "ledge")].x, mv[("DOWN", "ledge")].y), (1, 2))
        mv = self.moves(State("T_LEDGE", 1, 2, 3, False))
        self.assertNotIn(("UP", "walk"), mv)
        self.assertNotIn(("UP", "ledge"), mv)

    def test_surf_start_and_stop(self):
        water = self.bv["MB_POND_WATER"]
        beh = [[0, water, water, 0]]
        self.mk("T_SURF", ["...."], beh, elev=[[3, 1, 1, 3]], terrain=[[0, 2, 2, 0]])
        self.assertNotIn(("RIGHT", "surf_start"), self.moves(State("T_SURF", 0, 0, 3, False)))
        mv = self.moves(State("T_SURF", 0, 0, 3, False), caps=Caps(surf=True))
        ns = mv[("RIGHT", "surf_start")]
        self.assertTrue(ns.surf)
        self.assertEqual(ns.elev, 1)
        mv = self.moves(State("T_SURF", 2, 0, 1, True), caps=Caps(surf=True))
        self.assertFalse(mv[("RIGHT", "surf_stop")].surf)

    def test_connection(self):
        from navigation.world import DIR_EAST, DIR_WEST
        # 右接続 offset=-1: 接続先は自マップに対して y=-1 の位置（dest_y = y - offset）
        self.mk("T_A", ["...", "..."], conns={DIR_EAST: [("T_B", -1)]})
        self.mk("T_B", ["..", "..", ".."], conns={DIR_WEST: [("T_A", 1)]})
        ns = self.moves(State("T_A", 2, 0, 3, False))[("RIGHT", "connection")]
        self.assertEqual((ns.map_id, ns.x, ns.y), ("T_B", 0, 1))
        back = self.moves(State("T_B", 0, 1, 3, False))[("LEFT", "connection")]
        self.assertEqual((back.map_id, back.x, back.y), ("T_A", 2, 0))
        # 接続の無い方向は境界扱いで通行不可
        self.assertNotIn(("UP", "connection"), self.moves(State("T_A", 1, 0, 3, False)))

    def test_npc_blocks_and_cut(self):
        m = self.mk("T_NPC", ["...", "..."])
        m.npcs = [{"npc_index": 0, "x": 1, "y": 0, "elevation": 3, "graphics_id": "OBJ_EVENT_GFX_CUT_TREE",
                   "flag": "FLAG_TEMP_1", "movement_type": "MOVEMENT_TYPE_FACE_DOWN",
                   "movement_range_x": 0, "movement_range_y": 0}]
        self.assertNotIn(("RIGHT", "walk"), self.moves(State("T_NPC", 0, 0, 3, False)))
        self.assertIn(("RIGHT", "cut"), self.moves(State("T_NPC", 0, 0, 3, False), caps=Caps(cut=True)))
        self.assertIn(("RIGHT", "walk"), self.moves(State("T_NPC", 0, 0, 3, False),
                                                    opts=Options(npc_policy="block_unflagged", ignore_trainers=True)))


class TestRouting(unittest.TestCase):
    def test_home_to_pewter_center(self):
        w = world()
        r = find_route(w, State("MAP_PALLET_TOWN_PLAYERS_HOUSE_2F", 4, 6, 3, False), "MAP_PEWTER_CITY_POKEMON_CENTER_1F")
        self.assertTrue(r["found"])
        self.assertEqual(r["maps"][0], "MAP_PALLET_TOWN_PLAYERS_HOUSE_2F")
        self.assertEqual(r["maps"][-1], "MAP_PEWTER_CITY_POKEMON_CENTER_1F")
        for m in ("MAP_PALLET_TOWN", "MAP_ROUTE1", "MAP_VIRIDIAN_CITY", "MAP_VIRIDIAN_FOREST", "MAP_PEWTER_CITY"):
            self.assertIn(m, r["maps"])
        acts = [s["action"] for s in r["steps"]]
        self.assertIn("warp_stair", acts)
        self.assertIn("warp_arrow", acts)
        self.assertIn("warp_door", acts)
        # 扉の自動1歩: マサラ到着は (6,8)
        arr = [s for s in r["steps"] if s["action"] == "warp_arrow"][0]
        self.assertEqual((arr["map_id"], arr["x"], arr["y"]), ("MAP_PALLET_TOWN", 6, 8))

    def test_route_steps_are_contiguous(self):
        w = world()
        r = find_route(w, State("MAP_PALLET_TOWN", 6, 8, 3, False), "MAP_VIRIDIAN_CITY")
        prev = (r["start"]["map_id"], r["start"]["x"], r["start"]["y"])
        for s in r["steps"]:
            if s["action"] in ("walk", "surf"):
                self.assertEqual(s["map_id"], prev[0])
                self.assertEqual(abs(s["x"] - prev[1]) + abs(s["y"] - prev[2]), 1)
            prev = (s["map_id"], s["x"], s["y"])

    def test_oak_trigger_blocks_when_var_known(self):
        w = world()
        r = find_route(w, State("MAP_PALLET_TOWN", 6, 8, 3, False), "MAP_ROUTE1",
                       opts=Options(vars={"VAR_MAP_SCENE_PALLET_TOWN_OAK": 0}))
        self.assertFalse(r["found"])

    def test_in_map_astar_optimal_open_field(self):
        w = world()
        m = w.maps["MAP_PALLET_TOWN"]
        r = find_path_in_map(w, "MAP_PALLET_TOWN", (6, 8), (10, 10), costs=Costs(encounter=0, npc_wander=0))
        self.assertTrue(r["found"])
        self.assertEqual(r["num_steps"], 6)   # 障害物のない区間はマンハッタン距離
        self.assertEqual(m.collision[10, 10], 0)

    def test_blocking_npc_diagnosis(self):
        # お月見山B2F: 化石（FLAG_HIDE_DOME_FOSSIL）が通路をふさぐ。非表示扱いにすれば通れる
        w = world()
        st = State("MAP_MT_MOON_1F", 18, 36, 3, False)
        r = find_route(w, st, "MAP_ROUTE4", (32, 7))
        self.assertFalse(r["found"])
        cands = r["blocking_npc_candidates"]
        self.assertEqual([(c["map"], c["flag"]) for c in cands], [("MAP_MT_MOON_B2F", "FLAG_HIDE_DOME_FOSSIL")])
        r2 = find_route(w, st, "MAP_ROUTE4", (32, 7), opts=Options(hidden_npcs={(c["map"], c["npc_index"]) for c in cands}))
        self.assertTrue(r2["found"])

    def test_unreachable(self):
        w = world()
        r = find_path_in_map(w, "MAP_PALLET_TOWN", (6, 8), (0, 0))   # 木（衝突）マス
        self.assertFalse(r["found"])


# ---------------- スクリプト解析・NPC関係・ゲーム状態 ----------------
class TestRelations(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.con = sqlite3.connect(DB_PATH)

    @classmethod
    def tearDownClass(cls):
        cls.con.close()

    def q1(self, sql, *a):
        return self.con.execute(sql, a).fetchone()

    def test_all_npc_scripts_resolved(self):
        n_script, n_found = self.q1("""SELECT count(*), sum(script IN (SELECT label FROM scripts))
                                       FROM npc_relations WHERE script IS NOT NULL""")
        self.assertEqual(n_script, n_found)

    def test_initial_flags_from_source(self):
        flags = {r[0] for r in self.con.execute("SELECT flag FROM initial_flags")}
        self.assertIn("FLAG_HIDE_OAK_IN_PALLET_TOWN", flags)
        self.assertIn("FLAG_HIDE_OAK_IN_HIS_LAB", flags)
        hidden, = self.q1("SELECT initially_hidden FROM npc_relations WHERE map_id='MAP_PALLET_TOWN' AND npc_index=2")
        self.assertEqual(hidden, 1)

    def test_fossil_removeobject_sets_both_flags(self):
        eff = json.loads(self.q1("SELECT effects FROM npc_relations WHERE map_id='MAP_MT_MOON_B2F' AND npc_index=0")[0])
        self.assertEqual(sorted(eff["flags_set_by_removeobject"]), ["FLAG_HIDE_DOME_FOSSIL", "FLAG_HIDE_HELIX_FOSSIL"])
        self.assertIn("ITEM_DOME_FOSSIL", eff["items_given"])

    def test_trainer_ids(self):
        t, = self.q1("""SELECT r.trainers FROM npc_relations r JOIN npcs n USING(map_id, npc_index)
                        WHERE map_id='MAP_VIRIDIAN_FOREST' AND n.script='ViridianForest_EventScript_Rick'""")
        self.assertEqual(json.loads(t), ["TRAINER_BUG_CATCHER_RICK"])

    def test_cut_tree_removes_itself(self):
        eff = json.loads(self.q1("SELECT effects FROM npc_relations WHERE map_id='MAP_ROUTE2' AND npc_index=2")[0])
        self.assertEqual(eff["flags_set_by_removeobject"], ["FLAG_TEMP_15"])

    def test_new_game_blocked_by_oak_trigger(self):
        from navigation.gamestate import GameState
        w = world()
        gs = GameState.new_game()
        st = State("MAP_PALLET_TOWN_PLAYERS_HOUSE_2F", 4, 6, 3, False)
        r = find_route(w, st, "MAP_ROUTE1", opts=Options(npc_policy="state", game_state=gs))
        self.assertFalse(r["found"])
        self.assertTrue(any(c["script"].startswith("PalletTown_EventScript_OakTrigger") for c in r["blocking_coord_events"]))
        gs.vars["VAR_MAP_SCENE_PALLET_TOWN_OAK"] = 3
        r = find_route(w, st, "MAP_ROUTE1", opts=Options(npc_policy="state", game_state=gs))
        self.assertTrue(r["found"])

    def test_gamestate_apply_effects(self):
        from navigation.gamestate import GameState
        gs = GameState.new_game()
        self.assertFalse(gs.npc_visible("FLAG_HIDE_OAK_IN_PALLET_TOWN"))
        self.assertTrue(gs.npc_visible("FLAG_TEMP_15"))
        self.assertIsNone(gs.var("VAR_TEMP_2"))
        self.assertEqual(gs.var("VAR_MAP_SCENE_PALLET_TOWN_OAK"), 0)
        gs.apply_effects({"flags_set_by_removeobject": ["FLAG_HIDE_DOME_FOSSIL"], "vars_set": ["VAR_X=2", "VAR_Y=LOCALID_Z"],
                          "trainers": ["TRAINER_A"]})
        self.assertFalse(gs.npc_visible("FLAG_HIDE_DOME_FOSSIL"))
        self.assertEqual(gs.var("VAR_X"), 2)
        self.assertIsNone(gs.var("VAR_Y"))   # 数値化できない値は不明（UNKNOWN）扱い
        self.assertIn("TRAINER_A", gs.defeated_trainers)
        self.assertEqual(GameState.from_json(gs.to_json()).flags, gs.flags)


class TestFieldSim(unittest.TestCase):
    """フィールド再生（simulation.fieldsim）: pokefirered のスクリプトを条件付きで実行する"""
    @classmethod
    def setUpClass(cls):
        from parsers.scripts import parse_scripts
        from parsers.constants import load_constants
        cls.labels = parse_scripts()
        cls.consts = load_constants()

    def sim(self, **kw):
        from simulation.fieldsim import Sim
        return Sim(world(), labels=self.labels, consts=dict(self.consts), **kw)

    def test_constants(self):
        c = self.consts
        self.assertEqual((c["TRUE"], c["FALSE"], c["DIR_NORTH"], c["MALE"]), (1, 0, 2, 0))
        self.assertEqual(c["VAR_RESULT"], 0x800D)
        self.assertEqual(c["LOCALID_PLAYER"], 255)

    def test_oak_trigger_takes_player_to_lab(self):
        s = self.sim()
        s.enter_map(State("MAP_PALLET_TOWN", 12, 2, 3, False), via="warp")
        r, info = s.walk(DIR_NORTH)          # (12,1) は VAR_MAP_SCENE_PALLET_TOWN_OAK==0 で起動する座標イベント
        self.assertEqual(r, "event")
        self.assertEqual(info["script"], "PalletTown_EventScript_OakTriggerLeft")
        self.assertEqual(s.state.map_id, "MAP_PALLET_TOWN_PROFESSOR_OAKS_LAB")
        self.assertEqual(s.gs.var("VAR_MAP_SCENE_PALLET_TOWN_OAK"), 1)
        self.assertIn("FLAG_HIDE_OAK_IN_PALLET_TOWN", s.gs.flags)
        # 研究所の ON_FRAME（御三家選びの場面）まで実行され、博士の前まで歩かされている
        self.assertTrue(any(e.get("kind") == "MAP_SCRIPT_ON_FRAME_TABLE" for e in s.log))
        self.assertLess(s.state.y, 12)

    def test_yesno_is_unknown_without_answer(self):
        s = self.sim()
        s.gs.vars["VAR_MAP_SCENE_PALLET_TOWN_PROFESSOR_OAKS_LAB"] = 2
        s.enter_map(State("MAP_PALLET_TOWN_PROFESSOR_OAKS_LAB", 10, 5, 3, False), via="connection")
        s.facing = DIR_NORTH
        kind, info = s.press_a()
        self.assertEqual(kind, "npc")
        self.assertEqual(info["status"], "uncertain")     # はい/いいえ を推測しない
        s2 = self.sim(yesno_default=1)
        s2.gs.vars["VAR_MAP_SCENE_PALLET_TOWN_PROFESSOR_OAKS_LAB"] = 2
        s2.enter_map(State("MAP_PALLET_TOWN_PROFESSOR_OAKS_LAB", 10, 5, 3, False), via="connection")
        s2.facing = DIR_NORTH
        kind, info = s2.press_a()
        self.assertEqual(info["status"], "ok")
        self.assertIn("FLAG_HIDE_CHARMANDER_BALL", s2.gs.flags)
        self.assertEqual(s2.gs.var("VAR_MAP_SCENE_PALLET_TOWN_PROFESSOR_OAKS_LAB"), 3)

    def test_item_ball_sets_flag_and_disappears(self):
        s = self.sim()
        s.enter_map(State("MAP_VIRIDIAN_CITY", 16, 5, 3, False), via="connection")
        s.facing = 4   # 東
        kind, info = s.press_a()
        self.assertEqual(kind, "npc")
        self.assertIn("FLAG_HIDE_VIRIDIAN_CITY_POTION", s.gs.flags)
        self.assertNotIn((17, 5), s.objects_at("MAP_VIRIDIAN_CITY"))

    def test_trainer_sight(self):
        s = self.sim()
        s.enter_map(State("MAP_VIRIDIAN_FOREST", 44, 45, 3, False), via="connection")
        r = s._after_step()   # むしとりしょうねん（47,45 左向き・視線5）の視線上
        self.assertIsNotNone(r)
        self.assertEqual(r[0], "trainer")
        self.assertIn("TRAINER_BUG_CATCHER_RICK", s.gs.defeated_trainers)
        self.assertEqual(s.dyn_pos[2], (45, 45))   # 目の前まで歩いてくる

    def test_walk_into_sign(self):
        s = self.sim()
        s.enter_map(State("MAP_ROUTE1", 9, 30, 3, False), via="connection")
        r, info = s.walk(DIR_SOUTH)   # 正面 (9,31) が MB_SIGNPOST
        self.assertEqual(r, "sign")
        self.assertEqual((s.state.x, s.state.y), (9, 30))

    def test_story_replay_if_available(self):
        """ジュナリ氏スクリプトから抽出した操作列がローカルにある場合だけ（頒布しないデータのため）"""
        p = ROOT / "data" / "story_replay" / "actions.json"
        if not p.exists():
            self.skipTest("data/story_replay/actions.json が無い")
        from simulation.replay import Replayer
        d = json.loads(p.read_text(encoding="utf-8"))
        rp = Replayer(world(), self.sim(yesno_default=1))
        res = rp.run(d["stories"], [f"story{i}" for i in range(6)])
        self.assertIsNone(res["lost"])
        self.assertEqual(res["final"][0], "MAP_ROUTE4")      # おつきみやま前のポケモンセンターを出たところ
        per = res["label_check"]["per_stage"]
        self.assertTrue(all(v["ok"] == v["total"] for v in per.values()), per)


class TestOCR(unittest.TestCase):
    """画面の文字の読み取り（字形は pokefirered のフォント画像。実機の撮影は手元にあるときだけ）"""
    from common.paths import WORK

    def frame(self, name):
        import cv2
        p = self.WORK / name
        if not p.exists():
            self.skipTest(f"{p} が無い")
        return cv2.imread(str(p))

    def test_real_dialog_female_font(self):
        from recognition import ocr
        t, s, lines = ocr.read_text(self.frame("pc_yesno.png"), "dialog")
        self.assertEqual(t, "ここでは ポケモンの\nたいりょく かいふくを いたします")
        self.assertEqual(lines[0]["font"], "female")

    def test_real_battle_text(self):
        from recognition import ocr
        t, s, _ = ocr.read_text(self.frame("battle_log/220318.png"), "battle")
        self.assertEqual(t, "あいての ゼニガメの\nたいあたり!")
        t, s, _ = ocr.read_text(self.frame("battle_log/220334.png"), "battle_menu")
        self.assertTrue(t.startswith("ヒトカゲは どうする"), t)

    def test_render_roundtrip_dark(self):
        """仮想ゲームと同じ暗さ・ノイズでも、描いた文を読み戻せる"""
        import cv2
        from recognition import ocr
        g = np.full((160, 240, 3), (90, 70, 40), np.uint8)
        for text in ["やせいの キャタピーが\nとびだしてきた!", "うまく にげきれた!"]:
            h = ocr.render_text(g.copy(), text, "battle")
            d = np.clip(h * 0.1 + 12 + np.random.default_rng(1).normal(0, 1.2, h.shape), 0, 255).astype(np.uint8)
            fr = np.zeros((1080, 1920, 3), np.uint8)
            fr[0:1040, 180:1740] = cv2.resize(d, (1560, 1040), interpolation=cv2.INTER_NEAREST)
            self.assertEqual(ocr.read_text(fr, "battle")[0], text)

    def test_text_events(self):
        from recognition.text_events import parse
        if not __import__("recognition.names", fromlist=["x"]).species_by_jp():
            self.skipTest("日本語の名前の表（Pokemon Automation のリソース）が無い")
        e = parse("やせいの キャタピーが\nとびだしてきた!")
        self.assertEqual(e[0]["type"], "wild_appear")
        self.assertEqual(e[0]["species"], "SPECIES_CATERPIE")
        self.assertEqual(parse("うまく にげきれた!")[0]["type"], "fled")
        # 野生が逃げた（2026-12-09 ケーシィの テレポートを「捕まえた」と見込んでいた）
        self.assertIn("opp_fled", [x["type"] for x in parse("やせいの ケーシィは せんとうから\nりだつした!")])
        self.assertIn("opp_fled", [x["type"] for x in parse("やせいの ケーシィは\nテレポートした!")])
        self.assertEqual([x["type"] for x in parse("やせいの ビードルは\nたおれた!")], ["opp_fainted"])
        self.assertEqual([x["type"] for x in parse("ヒトカゲは たおれた!")], ["fainted"])
        lv = parse("ヒトカゲは レベル 9に\nあがった!")[0]
        self.assertEqual((lv["type"], lv["num"]), ("level_up", 9))
        mv = parse("あいての ゼニガメの\nたいあたり!")[0]
        self.assertEqual((mv["side"], mv["move"]), ("opp", "MOVE_TACKLE"))
        self.assertIn("nickname_q", [x["type"] for x in parse("つかまえた ピカチュウに\nニックネームを つけますか?")])

    def test_watcher_needs_two_reads(self):
        """表示途中の文を記録しないよう、同じ文が2回続けて読めたら確定する"""
        import cv2
        from recognition import ocr
        from recognition.textwatch import TextWatcher
        g = np.full((160, 240, 3), (90, 70, 40), np.uint8)
        h = ocr.render_text(g.copy(), "うまく にげきれた!", "battle")
        fr = np.zeros((1080, 1920, 3), np.uint8)
        fr[0:1040, 180:1740] = cv2.resize(h, (1560, 1040), interpolation=cv2.INTER_NEAREST)
        w = TextWatcher(write=False, stable_s=0.0)
        self.assertIsNone(w.update(fr, "battle", gba=h, frame_id=1))
        self.assertEqual(w.state, "TYPING")
        self.assertIsNone(w.update(fr, "battle", gba=h, frame_id=1))   # 同じ撮影を2回読んだだけでは確定しない
        rec = w.update(fr, "battle", gba=h, frame_id=2)
        self.assertEqual(rec["events"][0]["type"], "fled")
        self.assertEqual((rec["ready"], w.state), ("stable", "COMMITTED"))
        self.assertTrue(rec["events"][0]["event_id"].startswith(w.session_id + ":"))
        self.assertIsNone(w.update(fr, "battle", gba=h, frame_id=3))   # 同じ文は1回だけ

    @staticmethod
    def _battle_frame(text, arrow=False):
        import cv2
        from recognition import ocr
        g = np.full((160, 240, 3), (90, 70, 40), np.uint8)
        h = ocr.render_text(g.copy(), text, "battle")
        if arrow:
            h[142:146, 157:165] = (40, 40, 230)      # 送りの赤い▼（実機: x 157..164, y 142..145）
        fr = np.zeros((1080, 1920, 3), np.uint8)
        fr[0:1040, 180:1740] = cv2.resize(h, (1560, 1040), interpolation=cv2.INTER_NEAREST)
        return fr, h

    def test_watcher_states(self):
        """表示途中（TYPING）→ 一時的に安定（STABLE）→ 別の文へ切り替わって確定（next、途中まで = partial）・▼で確定（arrow）・選択肢で確定（choice）"""
        from recognition.textwatch import TextWatcher
        if not __import__("recognition.names", fromlist=["x"]).species_by_jp():
            self.skipTest("日本語の名前の表が無い")
        w = TextWatcher(write=False, stable_s=0.0)
        fr, h = self._battle_frame("バタフリーは\nねんりきを おぼえ")
        self.assertIsNone(w.update(fr, "battle", gba=h, frame_id=1))
        self.assertIsNone(w.update(fr, "battle", gba=h, frame_id=2))
        self.assertEqual(w.state, "STABLE")                     # 文末が「!」でなく▼も無い → まだ確定しない
        self.assertEqual(w.pop_events(), [])
        fr2, h2 = self._battle_frame("うまく にげきれた!")
        rec = w.update(fr2, "battle", gba=h2, frame_id=3)       # 別の文へ → 前の文を確定（途中まで）
        self.assertEqual((rec["ready"], rec["partial"]), ("next", True))
        self.assertEqual([e["type"] for e in rec["events"]], ["learned"])
        self.assertEqual(rec["message_id"] + 1, w.message_id)
        # ▼ が出ていれば、文末が「!」でなくても表示し終わったとみなす（▼ を2回の撮影で見る）
        w2 = TextWatcher(write=False, stable_s=10.0)
        fr3, h3 = self._battle_frame("バタフリーは\n30 けいけんちを もらった", arrow=True)
        self.assertIsNone(w2.update(fr3, "battle", gba=h3, frame_id=1))
        rec = w2.update(fr3, "battle", gba=h3, frame_id=2)
        self.assertEqual(rec["ready"], "arrow")
        self.assertEqual(rec["events"][0]["num"], 30)
        # はい/いいえ が出ていれば確定（choice）
        w3 = TextWatcher(write=False, stable_s=0.0)
        fr4, h4 = self._battle_frame("それでは…… しびれごなを\nおぼえるのを あきらめますか")
        w3.update(fr4, "yesno", gba=h4, frame_id=1)
        rec = w3.update(fr4, "yesno", gba=h4, frame_id=2)
        self.assertEqual((rec["ready"], rec["events"][0]["type"]), ("choice", "giveup_q"))

    def test_watcher_typing_frontier_and_growing_message(self):
        """2026-12-07 育成23 の3戦目: 描きかけの字を ▶ と読んでも同じ文の続きとみなす。毎回伸びて同じ表示を2回読めない
        まま次の文に替わっても、2回以上伸びた文は確定する（「とびだしてき」までで野生の出現として数える）"""
        import numpy as np
        from recognition.textwatch import TextWatcher
        if not __import__("recognition.names", fromlist=["x"]).species_by_jp():
            self.skipTest("日本語の名前の表が無い")
        w = TextWatcher(write=False, stable_s=10.0)
        seq = iter(["あ!やせいの\n▶", "あ!やせいの\nトラン", "あ!やせいの\nトランセルが", "あ!やせいの\nトランセルが とびだしてき",
                    "ゆけっ!"])
        w._read = lambda frame, gba, box, in_battle: (next(seq), 1.0, None)
        g = np.full((160, 240, 3), 200, np.uint8)
        recs = [w.update(g, "battle", gba=g, frame_id=i) for i in range(5)]
        done = [r for r in recs if r]
        self.assertEqual(len(done), 1)                        # 「▶」で割れず、1つの文として確定
        self.assertEqual((done[0]["ready"], done[0]["partial"]), ("next", True))
        self.assertEqual([e["type"] for e in done[0]["events"]], ["wild_appear"])
        # 1回だけ読めて伸びなかった文は、これまでどおり確定しない（読み違いかもしれない）
        w2 = TextWatcher(write=False, stable_s=10.0)
        seq2 = iter(["やせいの ビードルが", "ゆけっ!"])
        w2._read = lambda frame, gba, box, in_battle: (next(seq2), 1.0, None)
        self.assertIsNone(w2.update(g, "battle", gba=g, frame_id=1))
        self.assertIsNone(w2.update(g, "battle", gba=g, frame_id=2))

    def test_run_settings_file(self):
        """育成の設定のファイル: 正しい値だけ読み、誤りが1つでもあれば前の設定のまま。更新されたときだけ返す"""
        import json
        import os
        import tempfile
        from controller.run_settings import LiveSettings, validate, diff
        ok, err = validate({"target": {"Speed": 252, "Attack": 127, "SpAttack": 127}, "catch": False,
                            "decline_moves": ["SPECIES_BUTTERFREE:MOVE_SUPERSONIC", "MOVE_STUN_SPORE"], "_note": "x"})
        self.assertEqual(err, [])
        self.assertEqual(ok["target"]["Attack"], 127)
        for bad in ({"target": {"Speed": 300}}, {"target": {"Speed": 252, "Attack": 252, "SpAttack": 252}},
                    {"wanted": ["Spd"]}, {"catch": "no"}, {"until_move": ["MOVE_X"]}, {"map": "MAP_ROUTE1"},
                    {"catch_many": {"SPECIES_PIKACHU": "X"}}, {"ball_reserve": -1}):
            self.assertTrue(validate(bad)[1], bad)
        self.assertEqual(diff({"catch": True}, {"catch": False}), ["catch: true → false"])
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "s.json"
            msgs = []
            live = LiveSettings(path=p, log=msgs.append)
            self.assertIsNone(live.poll())                                   # ファイルが無い
            live.write({"target": {"Speed": 252}})
            self.assertIsNone(live.poll())                                   # 自分で書いた直後は読み直さない
            p.write_text(json.dumps({"target": {"Speed": 100}}), encoding="utf-8")
            os.utime(p, (1, 1))
            self.assertEqual(live.poll(), {"target": {"Speed": 100}})
            self.assertIsNone(live.poll())                                   # 変わっていない
            p.write_text("{壊れた", encoding="utf-8")
            os.utime(p, (2, 2))
            self.assertIsNone(live.poll())
            self.assertIn("前の設定のまま", msgs[-1])

    def test_move_used_with_kougeki(self):
        """技名の後ろに「こうげき」が付く文（2026-12-07 育成23 の実機の画面）"""
        if not __import__("recognition.names", fromlist=["x"]).species_by_jp():
            self.skipTest("日本語の名前の表が無い")
        from recognition.text_events import parse
        ev = parse("リザードの\nひっかく こうげき!")
        self.assertEqual([(e["type"], e["side"], e["move"]) for e in ev], [("move_used", "me", "MOVE_SCRATCH")])
        ev = parse("やせいの ピカチュウの\nなきごえ こうげき!")
        self.assertEqual([(e["type"], e["side"], e["move"]) for e in ev], [("move_used", "opp", "MOVE_GROWL")])
        self.assertEqual([e["type"] for e in parse("やせいの ビードルの\nどくばり!")], ["move_used"])

    def test_watcher_rereads_when_one_char_added(self):
        """1文字増えただけでも読み直す（2026-12-06 育成21: 見た目の差の平均で比べていたので「や」のまま ▼ で確定し、
        「やせいの ビードルは たおれた!」が記録されなかった）"""
        from recognition.textwatch import TextWatcher
        if not __import__("recognition.names", fromlist=["x"]).species_by_jp():
            self.skipTest("日本語の名前の表が無い")
        w = TextWatcher(write=False, stable_s=0.0)
        fid = 0
        for t in ("や", "やせ", "やせい"):
            fr, h = self._battle_frame(t)
            fid += 1
            w.update(fr, "battle", gba=h, frame_id=fid)
            self.assertEqual(w._cur, t)
        fr, h = self._battle_frame("やせいの ビードルは たおれた!", arrow=True)
        recs = []
        for _ in range(3):
            fid += 1
            r = w.update(fr, "battle", gba=h, frame_id=fid)
            if r:
                recs.append(r)
        self.assertEqual([r["text"] for r in recs], ["やせいの ビードルは たおれた!"])
        self.assertEqual(recs[0]["events"][0]["type"], "opp_fainted")

    def test_watcher_recalibrates_by_score(self):
        """一致度が低い読みでは、画素の取り方のずれを、実際に読んだ一致度で選び直す（2026-12-06 育成22: 外れたずれで
        「リザードの」が「リザー1Pの」0.79 になり捨てられていた）"""
        from recognition import ocr
        import recognition.textwatch as TW
        w = TW.TextWatcher(write=False, stable_s=0.0)
        w._off = (0, 2)
        frame = np.zeros((1080, 1920, 3), np.uint8)
        orig_s, orig_r = ocr.sample_gba, ocr.read_gba
        try:
            ocr.sample_gba = lambda fr, rect=None, off=(0, 0): ("g", tuple(off))
            ocr.read_gba = lambda g, kind="dialog": ("リザードの", 1.0, []) if g[1] == (2, 0) else ("リザー1Pの", 0.79, [])
            text, score, _ = w._read(frame, np.zeros((160, 240, 3), np.uint8), "battle", True)
        finally:
            ocr.sample_gba, ocr.read_gba = orig_s, orig_r
        self.assertEqual((text, score, w._off), ("リザードの", 1.0, (2, 0)))
        self.assertEqual(w.recal_log[-1]["to"], (2, 0))

    def test_watcher_sequence_log(self):
        """文の時系列: 読みが変わるたびに画像と結果、確定・閉じたの印を残す（同じ読みの繰り返しは残さない）"""
        import tempfile
        from recognition.textwatch import TextWatcher
        if not __import__("recognition.names", fromlist=["x"]).species_by_jp():
            self.skipTest("日本語の名前の表が無い")
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            w = TextWatcher(path=d / "s.jsonl", ledger=d / "l.jsonl", state_path=d / "st.json", low_dir=d / "low",
                            sample_dir=None, seq_dir=d / "seq", session_id="S", stable_s=0.0)
            fid = 0
            for t, arrow, n in (("や", False, 2), ("やせいの ビードルは たおれた!", True, 3)):
                fr, h = self._battle_frame(t, arrow)
                for _ in range(n):
                    fid += 1
                    w.update(fr, "battle", gba=h, frame_id=fid)
            w.update(np.zeros((1080, 1920, 3), np.uint8), "field_or_other", frame_id=fid + 1)
            idx = [json.loads(x) for x in (d / "seq" / "S" / "index.jsonl").read_text(encoding="utf-8").splitlines()]
            kinds = [r["kind"] for r in idx]
            self.assertEqual(kinds, ["read", "read", "commit", "close"])
            self.assertEqual(idx[1]["arrow"], True)
            self.assertEqual(idx[2]["events"][0][0], "opp_fainted")
            self.assertTrue((d / "seq" / "S" / idx[0]["file"]).exists())

    def test_watcher_alerts_and_restart(self):
        """表示途中でも安全に関わる文は警戒（alerts）に出す・再起動の直後に同じ文を確定しても出来事を二重に出さない"""
        import tempfile
        from pathlib import Path
        from recognition.textwatch import TextWatcher
        w = TextWatcher(write=False, stable_s=10.0)
        fr, h = self._battle_frame("リザードは どくを")
        w.update(fr, "battle", gba=h, frame_id=1)
        fr, h = self._battle_frame("リザードは どくを あびた")
        w.update(fr, "battle", gba=h, frame_id=2)
        self.assertEqual(w.pop_events(), [])                    # まだ確定していない（記録は更新しない）
        al = w.pop_alerts()
        self.assertTrue(al and al[0]["provisional"])
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            kw = dict(path=d / "s.jsonl", ledger=d / "l.jsonl", state_path=d / "st.json", low_dir=d / "low", sample_dir=d / "smp", seq_dir=d / "seq", stable_s=0.0)
            fr, h = self._battle_frame("バタフリーは\n30 けいけんちを もらった!")
            a = TextWatcher(session_id="A", **kw)
            a.update(fr, "battle", gba=h, frame_id=1)
            r1 = a.update(fr, "battle", gba=h, frame_id=2)
            self.assertEqual(r1["events"][0]["type"], "exp")
            a.mark_processed(r1["events"][0])
            b = TextWatcher(session_id="B", **kw)                # 再起動（同じ文がまだ画面にある）
            b.update(fr, "battle", gba=h, frame_id=3)
            r2 = b.update(fr, "battle", gba=h, frame_id=4)
            self.assertEqual(r2["dup_of_previous_session"], "A")
            self.assertEqual(r2["events"], [])
            led = [json.loads(x) for x in (d / "l.jsonl").read_text(encoding="utf-8").splitlines()]
            self.assertEqual([x.get("processed") for x in led], [False, True])


class TestBattleRules(unittest.TestCase):
    def test_wild_gender(self):
        from recognition.battle import wild_gender
        g = np.full((160, 240, 3), 200, np.uint8)
        self.assertIsNone(wild_gender(g))
        m = g.copy()
        m[20:24, 60:64] = (230, 120, 60)       # 青（BGR）= ♂
        self.assertEqual(wild_gender(m), "M")
        f = g.copy()
        f[20:24, 60:64] = (150, 80, 230)       # 赤み = ♀
        self.assertEqual(wild_gender(f), "F")

    def test_pp_skip(self):
        from battle.brain import pick_move
        party = [{"species": "SPECIES_CHARMANDER", "level": 11, "moves": ["MOVE_SCRATCH", "MOVE_GROWL", "MOVE_EMBER"]}]
        i, mv, _ = pick_move(party, "SPECIES_WEEDLE", "MAP_VIRIDIAN_FOREST")
        self.assertEqual(mv, "MOVE_EMBER")
        i, mv, _ = pick_move(party, "SPECIES_WEEDLE", "MAP_VIRIDIAN_FOREST", pp=[35, 40, 0])
        self.assertEqual(mv, "MOVE_SCRATCH")

    def test_needs_heal_by_pp(self):
        import controller.runner as R
        r = R.Runner.__new__(R.Runner)
        r.last_hp, r.heal_hp, r.pp_low, r.status_bad, r.move_use = 1.0, 0.5, 2, False, {}
        r.member_hp, r.main_species = {}, None
        party = [{"species": "SPECIES_CHARMANDER", "level": 11, "moves": ["MOVE_SCRATCH", "MOVE_GROWL", "MOVE_EMBER"]}]
        orig = R.load_party
        R.load_party = lambda: party
        try:
            r.pp = {"SPECIES_CHARMANDER": [35, 40, 3]}
            self.assertFalse(r.needs_heal())
            r.pp["SPECIES_CHARMANDER"][2] = 2
            self.assertTrue(r.needs_heal())
            self.assertIn("MOVE_EMBER", r.heal_reason())
            # メタルクロー（威力50）があっても、タイプ一致のひのこ（40×1.5）を主力とみなす
            party[0]["moves"].append("MOVE_METAL_CLAW")
            r.pp = {"SPECIES_CHARMANDER": [35, 40, 2, 35]}
            self.assertTrue(r.needs_heal())
            # 実際に多く使った技を主力とみなす
            r.move_use = {("SPECIES_CHARMANDER", 3): 5}
            self.assertFalse(r.needs_heal())
            # 最大 PP 5 のメガトンキックが主力: 残り 2 でも、ひのこ（半分以上の強さ）の PP があれば回復しに戻らない
            party[0]["moves"] = ["MOVE_SCRATCH", "MOVE_MEGA_KICK", "MOVE_EMBER", "MOVE_METAL_CLAW"]
            r.move_use = {("SPECIES_CHARMANDER", 1): 3}
            r.pp = {"SPECIES_CHARMANDER": [35, 2, 25, 35]}
            self.assertFalse(r.needs_heal())
            r.pp = {"SPECIES_CHARMANDER": [35, 2, 2, 2]}
            self.assertTrue(r.needs_heal())
            r.move_use = {}
            r.pp = {}
            self.assertFalse(r.needs_heal())       # PP が分からないときは HP だけで決める
            # 先頭で育てるトランセル: たいあたりの PP が切れたら回復（いとをはくでは倒せない）
            party[:] = [{"species": "SPECIES_METAPOD", "level": 9, "moves": ["MOVE_TACKLE", "MOVE_STRING_SHOT", "MOVE_HARDEN"]},
                        {"species": "SPECIES_CHARMELEON", "level": 16, "moves": ["MOVE_SCRATCH", "MOVE_EMBER"]}]
            r.main_species, r.move_use = "SPECIES_CHARMELEON", {}
            r.pp = {"SPECIES_CHARMELEON": [35, 20], "SPECIES_METAPOD": [5, 30, 30]}
            self.assertFalse(r.needs_heal())
            r.pp["SPECIES_METAPOD"][0] = 0
            self.assertTrue(r.needs_heal())
            self.assertIn("SPECIES_METAPOD", r.heal_reason())
            # 攻撃技を持たない先頭（コクーンのかたくなるだけ等）では、これでは回復しない（回復しても戦えないため）
            party[0] = {"species": "SPECIES_KAKUNA", "level": 7, "moves": ["MOVE_HARDEN"]}
            r.pp["SPECIES_KAKUNA"] = [0]
            self.assertFalse(r.needs_heal())
        finally:
            R.load_party = orig


    def test_weaken_move(self):
        from battle.brain import weaken_move
        strong = [{"species": "SPECIES_CHARMANDER", "level": 11, "moves": ["MOVE_SCRATCH", "MOVE_GROWL", "MOVE_EMBER"]}]
        # ヒトカゲ Lv11 のひっかくは急所でピカチュウ（Lv3〜5）を倒しうる → 弱らせる技は無い
        self.assertIsNone(weaken_move(strong, "SPECIES_PIKACHU", "MAP_VIRIDIAN_FOREST", 1.0))
        weak = [{"species": "SPECIES_CATERPIE", "level": 5, "moves": ["MOVE_TACKLE", "MOVE_STRING_SHOT"]}]
        i, mv, est = weaken_move(weak, "SPECIES_PIKACHU", "MAP_VIRIDIAN_FOREST", 1.0)
        self.assertEqual(mv, "MOVE_TACKLE")
        self.assertLess(est["max_crit"], est["hp"])
        self.assertIsNone(weaken_move(weak, "SPECIES_PIKACHU", "MAP_VIRIDIAN_FOREST", 0.5))   # 残りが少なければ使わない

    def test_status_events(self):
        from recognition.text_events import parse
        self.assertIn("status_me", [e["type"] for e in parse("ヒトカゲは まひして" + chr(10) + "わざが でにくくなった!")])
        kinds = [e["type"] for e in parse("やせいの ビードルは" + chr(10) + "やけどを おった!")]
        self.assertIn("opp_status", kinds)
        self.assertNotIn("status_me", kinds)


    def test_switch_for_weaken(self):
        import controller.runner as R
        r = R.Runner.__new__(R.Runner)
        presses = []
        r.press = lambda b, **k: presses.append(b)
        r.sleep = lambda t: None
        r.log = lambda m: None
        r.pp, r.allow_switch, r.max_weaken = {}, True, 3
        r.dry_run = True
        r.last_gba, r.pos, r.home_map = None, ("MAP_VIRIDIAN_FOREST", 31, 56), None
        party = [{"species": "SPECIES_CHARMANDER", "level": 11, "moves": ["MOVE_SCRATCH", "MOVE_GROWL", "MOVE_EMBER"]},
                 {"species": "SPECIES_CATERPIE", "level": 5, "moves": ["MOVE_TACKLE", "MOVE_STRING_SHOT"]}]
        from controller.safety import SafetyMonitor
        r.safety, r.lead_ko_risk, r.sub_ko_risk = SafetyMonitor(), 0.01, 0.07
        r.main_species = None
        orig = R.load_party
        R.load_party = lambda: party
        try:
            ctx = R.Ctx(in_battle="wild", mon={"species": "SPECIES_PIKACHU"})
            r.member_hp = {}
            # 入れ替え先のHPが分からなければ入れ替えない
            self.assertFalse(r._switch_for_weaken(ctx, party, 0, "MAP_VIRIDIAN_FOREST", 1.0))
            r.member_hp = {"SPECIES_CATERPIE": 0.5}
            # 入れ替えた先で倒されうる（HP 半分のキャタピー）なら入れ替えない
            self.assertFalse(r._switch_for_weaken(ctx, party, 0, "MAP_VIRIDIAN_FOREST", 1.0))
            r.member_hp = {"SPECIES_CATERPIE": 1.0}
            self.assertTrue(r._switch_for_weaken(ctx, party, 0, "MAP_VIRIDIAN_FOREST", 1.0))
            self.assertEqual(presses, ["UP", "LEFT", "DOWN", "A", "DOWN", "A", "A"])
            self.assertTrue(ctx.switched)
            # 弱らせる技を持つ手持ちがいなければ入れ替えない
            presses.clear()
            self.assertFalse(r._switch_for_weaken(R.Ctx(mon={"species": "SPECIES_PIKACHU"}), party[:1], 0, "MAP_VIRIDIAN_FOREST", 1.0))
            self.assertEqual(presses, [])
        finally:
            R.load_party = orig


class TestSafety(unittest.TestCase):
    def test_frozen_capture(self):
        from controller.safety import SafetyMonitor
        t = [0.0]
        m = SafetyMonitor(clock=lambda: t[0], freeze_s=4.0, freeze_presses=3)
        rng = np.random.default_rng(0)
        f = rng.integers(0, 255, (1080, 1920, 3), dtype=np.uint8)
        self.assertTrue(m.on_frame(f, 0).ok)
        t[0] = 5.0
        self.assertTrue(m.on_frame(f.copy(), 1).ok)       # 入力が少なければ止まっていて当然
        self.assertFalse(m.on_frame(f.copy(), 5).ok)      # 入力を送ったのに5秒同じ → 映像が止まっている
        g = f.copy()
        g[0, 0] += 1                                      # 撮影のノイズで1画素でも違えば動いている
        t[0] = 6.0
        self.assertTrue(m.on_frame(g, 9).ok)

    def test_attack_needs_known_non_shiny(self):
        from controller.safety import SafetyMonitor
        m = SafetyMonitor()
        self.assertTrue(m.approve_attack({"species": "SPECIES_WEEDLE", "shiny": False}).ok)
        self.assertFalse(m.approve_attack({"species": "SPECIES_WEEDLE", "shiny": None}).ok)
        self.assertFalse(m.approve_attack({"species": "SPECIES_WEEDLE", "shiny": True}).ok)
        self.assertFalse(m.approve_attack({"species": "UNKNOWN", "shiny": False}).ok)

    def test_stay_by_ko_risk(self):
        from controller.safety import SafetyMonitor, incoming_damage, my_max_hp_low
        m = SafetyMonitor()
        inc = incoming_damage("SPECIES_PIKACHU", "MAP_VIRIDIAN_FOREST", "SPECIES_CHARMANDER", 13)
        mx = my_max_hp_low("SPECIES_CHARMANDER", 13)
        self.assertTrue(m.approve_stay(1.0, mx, inc).ok)
        self.assertFalse(m.approve_stay(0.1, mx, inc).ok)
        self.assertFalse(m.approve_stay(None, mx, inc).ok)       # HPが分からなければ居続けない
        self.assertFalse(m.approve_stay(1.0, mx, None).ok)       # 被ダメージを見積もれなければ居続けない
        self.assertEqual(m.refusals[-1]["alt"], "run")

    def test_fixed_damage_moves(self):
        from battle.calc import Mon
        from controller.safety import move_max_damage
        a, d = Mon("SPECIES_MAGNEMITE", 20), Mon("SPECIES_CHARMANDER", 13)
        self.assertEqual(move_max_damage(a, d, "MOVE_SONIC_BOOM", 30), 20)     # 威力の式では0になる技も数える
        self.assertEqual(move_max_damage(a, d, "MOVE_GUILLOTINE", 30), 30)     # 一撃必殺は倒されうる


class TestTextWaiting(unittest.TestCase):
    def test_sign_and_false_positives(self):
        import cv2
        from recognition.screen import text_waiting
        from recognition.localize import to_gba
        from common.paths import WORK as work
        if not (work / "sign_board.png").exists():
            self.skipTest("実機の撮影画像が無い")
        self.assertTrue(text_waiting(to_gba(cv2.imread(str(work / "sign_board.png")))))     # 看板の灰色の枠と▼
        for name in ("pc_after_heal.png", "c2.png", "g5.png", "s_opt.png"):               # 赤いマット・設定・能力の画面
            self.assertFalse(text_waiting(to_gba(cv2.imread(str(work / name)))), name)
        from recognition.screen import sign_box
        if (work / "sign_board_last.png").exists():
            self.assertTrue(sign_box(to_gba(cv2.imread(str(work / "sign_board_last.png")))))   # 最後のページ（▼なし）
        for name in ("pc_after_heal.png", "c2.png", "g1.png", "s_opt.png"):
            self.assertFalse(sign_box(to_gba(cv2.imread(str(work / name)))), name)


class TestHpDigits(unittest.TestCase):
    """戦闘画面の自分の HP の数字（日本語版の「38/ 40」）"""
    def _draw(self, text):
        import numpy as np
        from recognition.hpdigits import digit_glyphs, BATTLE_HP
        g = np.full((160, 240, 3), (200, 230, 230), np.uint8)
        x0, x1, y0 = BATTLE_HP
        gl = dict(digit_glyphs())
        x = x0 + 4
        for ch in text:
            if ch in gl:
                g[y0:y0 + 6, x:x + 7][gl[ch]] = (60, 60, 60)
            elif ch == "/":
                for i in range(6):
                    g[y0 + 5 - i, x + i // 2 + 1] = (60, 60, 60)
            x += 8
        return g

    def test_synthetic(self):
        from recognition.hpdigits import battle_hp
        self.assertEqual(battle_hp(self._draw("38/ 40"))[:2], (38, 40))
        self.assertEqual(battle_hp(self._draw(" 9/ 22"))[:2], (9, 22))
        self.assertEqual(battle_hp(self._draw("17/ 51"))[:2], (17, 51))
        import numpy as np
        self.assertIsNone(battle_hp(np.full((160, 240, 3), 200, np.uint8)))      # 数字が無い

    def test_real_screens(self):
        import cv2
        from recognition.hpdigits import battle_hp
        cases = {"near_threshold/20261206_163337_000003243a300141": (38, 40),
                 "near_threshold/20261206_163925_10501b1312153e0e": (44, 46),
                 "near_threshold/20261206_203227_50501b0331353e0e": (9, 22)}
        n = 0
        for f, want in cases.items():
            p = ROOT / "data" / "dataset" / f"{f}_gba.png"
            if p.exists():
                self.assertEqual(battle_hp(cv2.imread(str(p)))[:2], want, f)
                n += 1
        if not n:
            self.skipTest("実機の画面が無い")


class TestBorder(unittest.TestCase):
    """マップの外は境界ブロックで埋める（fieldmap.c GetBorderBlockAt: border[(x mod 幅) + (y mod 高さ) * 幅]）"""
    def test_border_canvas_phase(self):
        import numpy as np
        from recognition.localize import _border_canvas, PAD_TILES, TILE
        b = np.zeros((2 * TILE, 2 * TILE, 3), np.uint8)
        for i, (bx, by) in enumerate([(0, 0), (1, 0), (0, 1), (1, 1)]):
            b[by * TILE:(by + 1) * TILE, bx * TILE:(bx + 1) * TILE] = 10 * (i + 1)
        c = _border_canvas(b, ((PAD_TILES * 2 + 3) * TILE, (PAD_TILES * 2 + 5) * TILE, 3))
        at = lambda mx, my: int(c[(my + PAD_TILES) * TILE, (mx + PAD_TILES) * TILE, 0])
        self.assertEqual(at(0, 0), 10)      # border[0]
        self.assertEqual(at(-1, 0), 20)     # x = -1 → 1
        self.assertEqual(at(-1, -1), 40)    # x, y = -1 → border[3]
        self.assertEqual(at(4, 3), 30)      # x 0, y 1 → border[2]

    def test_forest_edge_matches(self):
        # トキワの森 (4,13): 画面の左3列がマップの外（木）。黒で埋めていたときは 0.56、境界ブロックで 0.9 以上
        import cv2
        from recognition.localize import Localizer
        p = ROOT / "logs" / "stops" / "20261206_204022" / "gba.png"
        if not p.exists():
            self.skipTest("実機の画面が無い")
        L = Localizer(maps={"MAP_VIRIDIAN_FOREST"})
        g = cv2.imread(str(p))
        self.assertGreater(L.score_at(g, "MAP_VIRIDIAN_FOREST", 4, 13), 0.9)
        self.assertEqual((L.locate(g)[0].x, L.locate(g)[0].y), (4, 13))
        ex = L.explain(g, "MAP_VIRIDIAN_FOREST", 4, 13, map_size=(40, 66))
        self.assertLessEqual(ex["bad_tiles"], 3)


class TestFly(unittest.TestCase):
    """そらをとぶ: 地図のカーソルの初期位置と動かし方（region_map.c GetPlayerPositionOnRegionMap）"""

    def test_cursor(self):
        from navigation import fly
        from navigation.world import World
        w = World()
        # 3ばんどうろ（幅 84、区画は 4 マス × 1 マス、左上 (5,4)）: x // 21 マス目
        h = w.maps["MAP_ROUTE3"].header
        self.assertEqual(fly.cursor_start(h, 0, 5), (5, 4))
        self.assertEqual(fly.cursor_start(h, 83, 5), (8, 4))
        self.assertEqual(fly.cursor_start(w.maps["MAP_PEWTER_CITY"].header, 10, 10), (4, 4))
        self.assertEqual(fly.cell("MAPSEC_CERULEAN_CITY"), (14, 3))
        self.assertEqual(fly.cursor_moves((4, 4), (14, 3)), ["RIGHT"] * 10 + ["UP"])
        self.assertEqual(fly.landing("MAPSEC_PEWTER_CITY"), ("MAP_PEWTER_CITY", 17, 26))
        self.assertTrue(fly.can_fly_from(h))
        self.assertFalse(fly.can_fly_from(w.maps["MAP_PEWTER_CITY_MART"].header))
        self.assertEqual([s for s, _ in fly.destinations({"FLAG_WORLD_MAP_PEWTER_CITY"})], ["MAPSEC_PEWTER_CITY"])


class TestLowAccept(unittest.TestCase):
    """位置の一致が低くても、続きの位置で別のマップより十分高ければフィールドとみなす（トキワの森の北の入口 0.63）"""
    def test_low_accept(self):
        import controller.runner as R
        from recognition.localize import Hit
        r = R.Runner.__new__(R.Runner)
        r.graph = {"MAP_VIRIDIAN_FOREST": {"MAP_ROUTE2"}}           # つながったマップ
        r.pos = ("MAP_VIRIDIAN_FOREST", 5, 11)
        h = Hit("MAP_VIRIDIAN_FOREST", 5, 10, 0.63, (0, -1))
        hits = [h, Hit("MAP_SAFARI_ZONE_WEST", 12, 23, 0.26, (0, -1))]
        self.assertTrue(r._low_accept_ok(h, hits, None))
        # 別のマップの候補との差が小さい → 採らない
        self.assertFalse(r._low_accept_ok(h, [h, Hit("MAP_ROUTE2", 3, 3, 0.5, (0, -1))], None))
        # つながっていないマップ（ワープしないと行けない）は小さい差でよい。差が無ければ採らない
        self.assertTrue(r._low_accept_ok(h, [h, Hit("MAP_THREE_ISLAND_BERRY_FOREST", 3, 3, 0.52, (0, -1))], None))
        self.assertFalse(r._low_accept_ok(h, [h, Hit("MAP_THREE_ISLAND_BERRY_FOREST", 3, 3, 0.58, (0, -1))], None))
        # 直前の位置から遠い（続きの位置でない） → 採らない
        r.pos = ("MAP_VIRIDIAN_FOREST", 30, 50)
        self.assertFalse(r._low_accept_ok(h, hits, None))
        # 行き先（ワープ先）の近くなら採る
        self.assertTrue(r._low_accept_ok(h, hits, ("MAP_VIRIDIAN_FOREST", 5, 10)))
        r.pos = None
        self.assertFalse(r._low_accept_ok(h, hits, None))
        # 始め（位置が分からない）は、マップの名前だけでは採らない（似た別のマスを採ってしまう）
        self.assertFalse(r._low_accept_ok(h, hits, None, prior=["MAP_VIRIDIAN_FOREST"]))
        # 座標つきの開始位置（--start）の近くなら採る
        self.assertTrue(r._low_accept_ok(h, hits, ("MAP_VIRIDIAN_FOREST", 5, 13)))


class TestMenus(unittest.TestCase):
    """START メニュー・手持ち画面の読み取り（実機の撮影画像が手元にあるときだけ）"""
    def test_party_screen(self):
        import cv2
        from common.paths import WORK
        from recognition import menus, ocr
        f = WORK / "party_screen.png"
        if not f.exists():
            self.skipTest("実機の撮影画像が無い")
        ps = menus.party_screen(ocr.sample_gba(cv2.imread(str(f)), off=(0, 0)))
        got = [(x.get("species"), x.get("level"), x.get("gender")) for x in ps["slots"]]
        self.assertEqual(got, [("SPECIES_CATERPIE", 12, "M"), ("SPECIES_CHARMANDER", 14, "M"), ("SPECIES_PIKACHU", 3, "F"),
                               ("SPECIES_PIKACHU", 3, "F"), ("SPECIES_PIKACHU", 5, "M"), ("SPECIES_PIKACHU", 3, "M")])
        self.assertEqual(ps["selected"], 0)


class TestTrainee(unittest.TestCase):
    def _runner(self, party):
        import controller.runner as R
        from controller.safety import SafetyMonitor
        r = R.Runner.__new__(R.Runner)
        r.presses = []
        r.press = lambda b, **k: r.presses.append(b)
        r.sleep = lambda t: None
        r.log = lambda m: None
        r.safety, r.lead_ko_risk, r.sub_ko_risk = SafetyMonitor(), 0.01, 0.07
        r.main_species = "SPECIES_CHARMANDER"
        r.trainees = {"SPECIES_CATERPIE", "SPECIES_METAPOD", "SPECIES_BUTTERFREE"}
        r.pos, r.home_map = ("MAP_VIRIDIAN_FOREST", 31, 56), None
        r.member_hp = {}
        r.dry_run = True
        self._orig = R.load_party
        R.load_party = lambda: party
        self.addCleanup(lambda: setattr(R, "load_party", self._orig))
        # 進化すると図鑑の記録（data/story_replay/dex.json）に足すので、試験では本物の記録に書かない
        from state import dex
        orig_add = dex.add
        dex.add = lambda species, how, path=None: False
        self.addCleanup(lambda: setattr(dex, "add", orig_add))
        return r, R

    def test_switch_to_main(self):
        party = [{"species": "SPECIES_CATERPIE", "level": 5, "moves": ["MOVE_TACKLE", "MOVE_STRING_SHOT"]},
                 {"species": "SPECIES_CHARMANDER", "level": 14, "moves": ["MOVE_SCRATCH", "MOVE_GROWL", "MOVE_EMBER", "MOVE_METAL_CLAW"]}]
        r, R = self._runner(party)
        ctx = R.Ctx(in_battle="wild", mon={"species": "SPECIES_WEEDLE"})
        self.assertFalse(r._switch_to(ctx, "SPECIES_CHARMANDER"))          # ヒトカゲのHPが分からない
        r.member_hp = {"SPECIES_CHARMANDER": 1.0}
        self.assertTrue(r._switch_to(ctx, "SPECIES_CHARMANDER"))
        self.assertEqual(r.presses, ["UP", "LEFT", "DOWN", "A", "DOWN", "A", "A"])
        self.assertFalse(r._switch_to(ctx, "SPECIES_CHARMANDER"))          # 1戦1回まで

    def test_same_species_twice(self):
        """同じ種類が2匹（バタフリー Lv10 と Lv16）: 記録は uid で分け、レベル・技・進化は1匹だけ直す（2026-12-06）"""
        from battle.brain import ensure_uids
        party = ensure_uids([
            {"species": "SPECIES_METAPOD", "level": 9, "moves": ["MOVE_TACKLE", "MOVE_STRING_SHOT", "MOVE_HARDEN"]},
            {"species": "SPECIES_CHARMELEON", "level": 16, "moves": ["MOVE_EMBER"]},
            {"species": "SPECIES_BUTTERFREE", "level": 16, "moves": ["MOVE_TACKLE", "MOVE_STRING_SHOT", "MOVE_SLEEP_POWDER"]}])
        r, R = self._runner(party)
        orig_save = R.save_party
        R.save_party = lambda p_: None
        self.addCleanup(lambda: setattr(R, "save_party", orig_save))
        r.dry_run, r.member_hp_exact, r.move_use = False, {}, {}
        r.pp = {"SPECIES_METAPOD": [11, 40, 30], "SPECIES_BUTTERFREE": [35, 40, 15]}
        r.member_hp = {"SPECIES_METAPOD": 0.5, "SPECIES_BUTTERFREE": 1.0}
        ctx = R.Ctx(in_battle="wild", mon={"species": "SPECIES_CATERPIE"}, active="SPECIES_METAPOD")
        r._ctx = ctx
        r._party_update("SPECIES_METAPOD", level=10)
        ctx.evo_uid = "SPECIES_METAPOD"
        r._party_evolve("SPECIES_METAPOD", "SPECIES_BUTTERFREE")
        self.assertEqual([p_["uid"] for p_ in party], ["SPECIES_BUTTERFREE#2", "SPECIES_CHARMELEON", "SPECIES_BUTTERFREE"])
        # 進化先が Lv10 で覚える技は予定だけ（レベルや進化だけで覚えたと断定しない。次期開発指示 1.3）
        self.assertEqual(party[0]["moves"][-1], "MOVE_HARDEN")
        self.assertEqual(r.expect_moves["SPECIES_BUTTERFREE#2"], ["MOVE_CONFUSION"])
        r._party_learn("SPECIES_BUTTERFREE#2", "MOVE_CONFUSION")               # 文「バタフリーは ねんりきを おぼえた」で確かめた
        self.assertEqual(party[0]["moves"][-1], "MOVE_CONFUSION")
        self.assertEqual(r.expect_moves["SPECIES_BUTTERFREE#2"], [])
        self.assertEqual(r.pp["SPECIES_BUTTERFREE#2"], [11, 40, 30, 25])
        self.assertEqual(r.pp["SPECIES_BUTTERFREE"], [35, 40, 15])           # もう1匹のバタフリーの PP は混ざらない
        self.assertEqual(r.member_hp, {"SPECIES_BUTTERFREE#2": 0.5, "SPECIES_BUTTERFREE": 1.0})
        self.assertEqual(ctx.active, "SPECIES_BUTTERFREE#2")
        self.assertEqual(party[2]["level"], 16)
        # 文の「バタフリーは レベル 11 に あがった」は、レベル 10 の方（場に出ている方）
        self.assertEqual(r._resolve("SPECIES_BUTTERFREE", ctx, level=11), "SPECIES_BUTTERFREE#2")
        ctx.active = None
        self.assertEqual(r._resolve("SPECIES_BUTTERFREE", ctx, level=17), "SPECIES_BUTTERFREE")
        self.assertEqual(r._battle_order(R.Ctx()), ["SPECIES_BUTTERFREE#2", "SPECIES_CHARMELEON", "SPECIES_BUTTERFREE"])

    def test_textfix_phrases(self):
        """言い回しの補正: 自信の無い字（差が小さい・?）で、辞書の字が候補に入っているときだけ直す（実機の「けいけんちモ」）"""
        from recognition.textfix import correct
        if not __import__("recognition.names", fromlist=["x"]).moves_by_jp():
            self.skipTest("日本語の名前の表が無い")

        def chars(text, unsure=None):
            out = []
            for i, ch in enumerate(text):
                if ch == "\n":
                    out.append(None)
                elif unsure and i in unsure:
                    out.append({"ch": ch, "s": 0.68, "margin": 0.03, "cands": [[ch, 0.68], [unsure[i], 0.65]]})
                else:
                    out.append({"ch": ch, "s": 1.0, "margin": 0.4, "cands": [[ch, 1.0]]})
            return out
        raw = "ヒトカゲは\n14 けいけんちモ もらった!"
        text, fixes = correct(raw, chars(raw, {raw.index("モ"): "を"}))
        self.assertEqual(text, "ヒトカゲは\n14 けいけんちを もらった!")
        self.assertEqual(fixes[0]["kind"], "phrase")
        # 候補に無ければ直さない
        self.assertEqual(correct(raw, chars(raw, {raw.index("モ"): "ぢ"}))[0], raw)
        # 自信のある字は直さない（さがった を あがった にしない。どちらも辞書にある言い回し）
        raw2 = "リザードの\nすばやさが さがった!"
        c2 = chars(raw2)
        c2[raw2.index("さが")]["cands"].append(["あ", 0.6])
        self.assertEqual(correct(raw2, c2)[0], raw2)
        # 字の詳細が無ければ言い回しの補正はしない
        self.assertEqual(correct(raw)[0], raw)

    def test_learn_question_and_forget(self):
        """はい/いいえ の問いは画面の文を読み直して決める（2026-12-06「あきらめますか」に「わすれさせますか」の答えを押し続けた）。
        文で「忘れた」と確かめた技は記録から消す（PP も）"""
        if not __import__("recognition.names", fromlist=["x"]).species_by_jp():
            self.skipTest("日本語の名前の表が無い")
        party = [{"species": "SPECIES_BUTTERFREE", "level": 14,
                  "moves": ["MOVE_TACKLE", "MOVE_STRING_SHOT", "MOVE_CONFUSION", "MOVE_POISON_POWDER"]}]
        r, R = self._runner(party)
        fr, _h = TestOCR._battle_frame("それでは…… しびれごなを\nおぼえるのを あきらめますか")
        r.src = type("S", (), {"frame": lambda self_: fr})()
        self.assertEqual(r._question_now(R.Ctx(in_battle="wild")), "giveup_q")
        fr2, _h = TestOCR._battle_frame("しびれごなの かわりに\nほかの わざを わすれさせますか")
        r.src = type("S", (), {"frame": lambda self_: fr2})()
        self.assertEqual(r._question_now(R.Ctx(in_battle="wild")), "forget_q")
        orig_save = R.save_party
        R.save_party = lambda p_: None
        self.addCleanup(lambda: setattr(R, "save_party", orig_save))
        r.dry_run, r.pp = False, {"SPECIES_BUTTERFREE": [35, 40, 18, 35]}
        r._party_forget("SPECIES_BUTTERFREE", "MOVE_STRING_SHOT")
        self.assertEqual(party[0]["moves"], ["MOVE_TACKLE", "MOVE_CONFUSION", "MOVE_POISON_POWDER"])
        self.assertEqual(r.pp["SPECIES_BUTTERFREE"], [35, 18, 35])
        r._party_learn("SPECIES_BUTTERFREE", "MOVE_SLEEP_POWDER")
        self.assertEqual(party[0]["moves"][-1], "MOVE_SLEEP_POWDER")
        self.assertEqual(r.pp["SPECIES_BUTTERFREE"], [35, 18, 35, 15])

    def test_verified_learn_phrases(self):
        """2026-12-06 実機の画面で確かめた言い回し（ねむりごな を覚えるとき）"""
        if not __import__("recognition.names", fromlist=["x"]).species_by_jp():
            self.skipTest("日本語の名前の表が無い")
        from recognition.text_events import parse
        ev = parse("バタフリーは いとをはくの\nつかいかたを きれいに わすれた!")
        self.assertEqual([(e["type"], e["species"], e["move"]) for e in ev],
                         [("forgot", "SPECIES_BUTTERFREE", "MOVE_STRING_SHOT")])
        ev = parse("バタフリーは\nねむりごなを おぼえた!")
        self.assertEqual([(e["type"], e["move"]) for e in ev], [("learned", "MOVE_SLEEP_POWDER")])
        self.assertEqual(parse("そして……!"), [])
        self.assertEqual([e["type"] for e in parse("ねむりごなの かわりに\nほかの わざを わすれさせますか?")], ["forget_q"])

    def test_hold_for_question_in_battle(self):
        """技の問い（わすれさせますか?）の文のあと、戦闘の文送りの B を押さない（2026-12-06 育成22: 戦闘中の はい/いいえ を
        判定できず B で いいえ と答え続けた）。判定できないまま続けば止まる。ニックネームの問いは B のままでよい"""
        party = [{"species": "SPECIES_BUTTERFREE", "level": 15, "moves": ["MOVE_TACKLE"]}]
        r, R = self._runner(party)
        r.text = type("T", (), {"recent": lambda self_, n=8: ["わすれさせますか?"]})()
        r.evolve_ok = True
        ctx = R.Ctx(in_battle="wild", last_q="forget_q")
        self.assertTrue(r._hold_for_question(ctx, "battle"))
        self.assertEqual(r.presses, [])
        ctx.q_wait = R.Runner.Q_WAIT_MAX
        with self.assertRaises(R.Stop):
            r._hold_for_question(ctx, "battle")
        ctx2 = R.Ctx(in_battle="wild", last_q="nickname_q")
        self.assertFalse(r._hold_for_question(ctx2, "battle"))
        ctx3 = R.Ctx(in_battle="wild", last_q="want_learn")             # 「おぼえたい……!」は▼で送る文
        self.assertFalse(r._hold_for_question(ctx3, "battle"))

    def test_battle_yesno_screen(self):
        """戦闘中の はい/いいえ（戦闘の枠の上に右寄りで出る）を yesno と判定する。問いの文だけの画面は battle のまま"""
        import cv2
        from common.paths import WORK as work
        from recognition.localize import to_gba
        from recognition.screen import ScreenClassifier, UI_DIR
        files = ["battle_log/yesno_battle.png", "battle_log/yesno_battle2.png", "battle_log/battle_after_question.png"]
        if not all((work / f).exists() for f in files) or not (UI_DIR / "yesno_b_0.png").exists():
            self.skipTest("実機の撮影画像が無い")
        c = ScreenClassifier()
        st = c.classify(to_gba(cv2.imread(str(work / files[0]))))
        self.assertEqual((st.kind, st.cursor), ("yesno", "yes"))
        self.assertEqual(c.classify(to_gba(cv2.imread(str(work / files[1])))).kind, "yesno")
        self.assertEqual(c.classify(to_gba(cv2.imread(str(work / files[2])))).kind, "battle")
        for name in ("battle_log/220318.png", "battle_log/220334.png", "s_r1.png", "g2.png"):
            if (work / name).exists():
                st = c.classify(to_gba(cv2.imread(str(work / name))))
                self.assertLess(st.scores["yesno_b"], 0.8, name)

    def test_turn_inputs_reach_telemetry(self):
        """草むらでその場で向きを変える入力も、入力の表示（デバッグ表示）へ送る（2026-12-07: 表示が B の押下だけだった）"""
        import numpy as np
        from telemetry.client import NullTelemetry
        from recognition.screen import ScreenState
        r, R = self._runner([{"species": "SPECIES_CHARMELEON", "level": 17, "moves": ["MOVE_EMBER"]}])
        r.tm = NullTelemetry()
        sent = []
        r.pad = type("P", (), {"press": lambda self_, b, ms=80, release_ms=120: sent.append(b)})()
        r.src = type("S", (), {"frame": lambda self_: np.zeros((1080, 1920, 3), np.uint8)})()
        kinds = iter(["field_or_other", "field_or_other", "battle"])
        r.cls = type("C", (), {"classify": lambda self_, g: ScreenState(next(kinds))})()
        r.facing, r.spin_ms, r.spin_release_ms, r.spin_hist, r.trace = "UP", 40, 40, [], []
        try:
            r._spin_until_ui(R.Ctx(), max_turns=3)
        except Exception:
            pass
        got = [(b, k) for _, b, _, k in r.tm.inputs]
        self.assertTrue(sent)
        self.assertEqual(got[:len(sent)], [(b, "turn") for b in sent])
        from telemetry.client import Telemetry
        t = Telemetry(enabled=False)
        t.input("UP", 133, kind="hold", note="移動", delay=266)
        self.assertEqual(list(t.inputs)[-1][1:], ("UP", 133, "hold"))

    def test_stop_request(self):
        party = [{"species": "SPECIES_CHARMELEON", "level": 16, "moves": ["MOVE_EMBER"]}]
        r, R = self._runner(party)
        p = R.stop_request_path(True)
        p.unlink(missing_ok=True)
        r.check_stop_request()                                           # 予約なし → そのまま
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text('{"reason": "テスト"}', encoding="utf-8")
        with self.assertRaises(R.StopRequested) as cm:
            r.check_stop_request()
        self.assertIn("テスト", str(cm.exception))
        self.assertFalse(p.exists())                                     # 止まったら予約は消える

    def test_resume_argv(self):
        """ブラウザーの再開: 前回の指定のまま、--start/--where を止まった位置に、始めるときだけの指示は外す"""
        import importlib.util
        spec = importlib.util.spec_from_file_location("run_control", Path(__file__).resolve().parents[1] / "scripts" / "run_control.py")
        run_control = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(run_control)            # scripts を sys.path に入れない（scripts/viewer.py が viewer を隠す）
        last = {"argv": ["--mode", "ev", "--where", "MAP_VIRIDIAN_FOREST", "--start", "MAP_VIRIDIAN_FOREST,4,14,DOWN",
                         "--read-party", "--pc-first", "--heal-first", "--real", "--allow-real"]}
        out = run_control.resume_argv(last, {"map": "MAP_PEWTER_CITY_POKEMON_CENTER_1F", "x": 7, "y": 8})
        self.assertEqual(out, ["--mode", "ev", "--read-party", "--real", "--allow-real", "--where",
                               "MAP_PEWTER_CITY_POKEMON_CENTER_1F", "--start", "MAP_PEWTER_CITY_POKEMON_CENTER_1F,7,8,DOWN"])

    def test_ensure_uids(self):
        from battle.brain import ensure_uids, species_of
        p = ensure_uids([{"species": "SPECIES_BUTTERFREE"}, {"species": "SPECIES_BUTTERFREE"}, {"species": "SPECIES_PIDGEY"}])
        self.assertEqual([x["uid"] for x in p], ["SPECIES_BUTTERFREE", "SPECIES_BUTTERFREE#2", "SPECIES_PIDGEY"])
        q = ensure_uids([p[1], p[0], p[2]])                              # 並べ替えても同じ1匹を指す
        self.assertEqual([x["uid"] for x in q], ["SPECIES_BUTTERFREE#2", "SPECIES_BUTTERFREE", "SPECIES_PIDGEY"])
        q = ensure_uids([{"species": "SPECIES_BUTTERFREE", "uid": "SPECIES_METAPOD"}])   # 種類と合わない uid は付け直す
        self.assertEqual(q[0]["uid"], "SPECIES_BUTTERFREE")
        self.assertEqual(species_of("SPECIES_BUTTERFREE#2"), "SPECIES_BUTTERFREE")

    def test_conditions(self):
        """状態異常・混乱・メロメロの記録（UI 用）"""
        from recognition.text_events import parse
        party = [{"species": "SPECIES_CHARMELEON", "level": 16, "moves": ["MOVE_EMBER"]}]
        r, R = self._runner(party)
        r.conds, r.opp_conds, r.status_bad = {}, [], False
        ctx = R.Ctx(in_battle="wild", active="SPECIES_CHARMELEON")
        for t in ("やせいの ピカチュウの せいでんき! リザードは まひして わざが でにくくなった!",
                  "リザードは こんらんした!", "あいての ピカチュウは メロメロに なった!"):
            for e in parse(t):
                if e["type"] in ("cond", "cond_cured") and e.get("side"):
                    r._cond_event(e, ctx)
        self.assertEqual(r.conds, {"SPECIES_CHARMELEON": ["まひ", "こんらん"]})
        self.assertEqual(r.opp_conds, ["メロメロ"])
        self.assertTrue(r.status_bad)
        r._clear_volatile()                                               # 戦闘が終わると混乱・メロメロは治る
        self.assertEqual(r.conds, {"SPECIES_CHARMELEON": ["まひ"]})
        self.assertEqual(r.opp_conds, [])
        self.assertEqual([e["side"] for e in parse("わけも わからず じぶんを こうげきした!") if e["type"] == "cond"], [None])

    def test_guess_evolver_and_evolve(self):
        party = [{"species": "SPECIES_CATERPIE", "level": 7, "moves": ["MOVE_TACKLE"]},
                 {"species": "SPECIES_CHARMANDER", "level": 14, "moves": ["MOVE_EMBER"]}]
        r, R = self._runner(party)
        self.assertEqual(r._guess_evolver(), "SPECIES_CATERPIE")         # ヒトカゲは Lv16 まで進化しない
        r.dry_run, r.pp = True, {"SPECIES_CATERPIE": [30]}
        r.member_hp = {"SPECIES_CATERPIE": 0.8}
        r._party_evolve(None, "SPECIES_METAPOD")
        self.assertEqual(r.pp, {"SPECIES_METAPOD": [30]})
        self.assertEqual(r.member_hp, {"SPECIES_METAPOD": 0.8})

    def test_evolution_default_allowed(self):
        # 進化は既定で許す。cancel_evolution の種類と、だれか分からないときだけ B
        r, R = self._runner([{"species": "SPECIES_CHARMANDER", "level": 15, "moves": ["MOVE_EMBER"]}])
        from controller.runner import Ctx
        r.evolve_ok, r.cancel_evolution = False, set()
        ctx = Ctx()
        self.assertEqual(r._battle_key(ctx), "B")                          # 進化の話が無いときは B で送る
        ctx.evo = "SPECIES_CHARMANDER"
        self.assertEqual(r._battle_key(ctx), "A")
        ctx.evo = "UNKNOWN"
        self.assertEqual(r._battle_key(ctx), "A")                          # キャンセルする種類が手持ちにいない
        r.cancel_evolution = {"SPECIES_CHARMANDER"}
        self.assertEqual(r._battle_key(ctx), "B")                          # いる → 分からないので B
        ctx.evo = "SPECIES_CHARMANDER"
        self.assertEqual(r._battle_key(ctx), "B")
        self.assertEqual(r._level_evo_target("SPECIES_CHARMANDER"), "SPECIES_CHARMELEON")
        self.assertIsNone(r._level_evo_target("SPECIES_PIKACHU"))         # かみなりのいし

    def test_evo_hint_event(self):
        from recognition.text_events import parse
        if not __import__("recognition.names", fromlist=["x"]).species_by_jp():
            self.skipTest("日本語の名前の表（Pokemon Automation のリソース）が無い")
        self.assertIn("evo_hint", [e["type"] for e in parse("......おや!? キャ")])
        self.assertIn("evo_hint", [e["type"] for e in parse("……おや1? キャ")])            # 実機の読み違い
        ev = parse("おや!? キャタピーの ようすが......!")
        self.assertEqual([e["type"] for e in ev if e["type"] in ("evolving", "evo_hint")], ["evolving", "evo_hint"])
        self.assertEqual(next(e for e in ev if e["type"] == "evolving")["species"], "SPECIES_CATERPIE")

    def test_caught_mark(self):
        import numpy as np
        from recognition.battle import caught_mark
        g = np.full((160, 240, 3), 200, np.uint8)
        self.assertIsNone(caught_mark(g))                                   # HP 枠が無い
        g[26:40, 13:15] = 50                                                # 枠の左の縁
        self.assertFalse(caught_mark(g))
        g[33:39, 21:27] = 60                                                # ボールの印
        self.assertTrue(caught_mark(g))

    def test_learned_event(self):
        """技を覚えた文（実機は「あたらしく」が無い）。表示途中の「おぼえ」でも当て、おぼえたい・おぼえずに には当てない"""
        from recognition.text_events import parse
        if not __import__("recognition.names", fromlist=["x"]).species_by_jp():
            self.skipTest("日本語の名前の表（Pokemon Automation のリソース）が無い")
        for t in ("バタフリーは\nねんりきを おぼえた!", "バタフリーは\nねんりきを おぼえ",
                  "1 2の ポカン! バタフリーは いとをはくを きれいに わすれた! そして バタフリーは ねんりきを おぼえた!"):
            e = [x for x in parse(t) if x["type"] == "learned"]
            self.assertEqual(len(e), 1, t)
            self.assertEqual((e[0]["species"], e[0]["move"]), ("SPECIES_BUTTERFREE", "MOVE_CONFUSION"), t)
        # 実機の記録（2026-12-06）: 「覚えたい」の文の表示途中の「おぼえた」を「覚えた」と取り違えて、しびれごなを記録した
        for t in ("バタフリーは あたらしく\nしびれごなを おぼえた", "バタフリーは あたらしく\nしびれごなを おぼえたい…",
                  "バタフリーは あたらしく\nしびれごなを", "バタフリーは しびれごなを\nおぼえずに おわった!",
                  "しかし バタフリーは わざを 4つ\nおぼえるので せいいっぱいだ!", "それでは…… しびれごなを\nおぼえるのを あきらめますか?"):
            self.assertNotIn("learned", [x["type"] for x in parse(t)], t)
        w = [x for x in parse("バタフリーは あたらしく\nしびれごなを おぼえたい…") if x["type"] == "want_learn"][0]
        self.assertEqual((w["species"], w["move"]), ("SPECIES_BUTTERFREE", "MOVE_STUN_SPORE"))
        self.assertIn("want_learn", [x["type"] for x in parse("バタフリーは あたらしく\nしびれごなを おぼえた")])
        self.assertIn("moves_full", [x["type"] for x in parse("しかし バタフリーは わざを 4つ\nおぼえるので せいいっぱいだ!")])
        self.assertEqual([x["type"] for x in parse("しびれごなの かわりに\nほかの わざを わすれさせますか?")], ["forget_q"])
        self.assertEqual([x["type"] for x in parse("それでは…… しびれごなを\nおぼえるのを あきらめますか?")], ["giveup_q"])
        nl = [x for x in parse("バタフリーは しびれごなを\nおぼえずに おわった!") if x["type"] == "not_learned"][0]
        self.assertEqual(nl["move"], "MOVE_STUN_SPORE")
        fg = [x for x in parse("1 2の ポカン! バタフリーは いとをはくを きれいに わすれた!") if x["type"] == "forgot"][0]
        self.assertEqual((fg["species"], fg["move"]), ("SPECIES_BUTTERFREE", "MOVE_STRING_SHOT"))

    def test_congrats_event(self):
        from recognition.text_events import parse
        self.assertIn("congrats", [e["type"] for e in parse("おめでとう! トランセルは\nバタフ")])

    def test_heal_when_any_member_low(self):
        party = [{"species": "SPECIES_CATERPIE", "level": 5, "moves": ["MOVE_TACKLE"]},
                 {"species": "SPECIES_CHARMANDER", "level": 14, "moves": ["MOVE_EMBER"]}]
        r, R = self._runner(party)
        r.last_hp, r.heal_hp, r.pp_low, r.status_bad, r.move_use, r.pp = 1.0, 0.5, 2, False, {}, {}
        r.member_hp = {"SPECIES_CATERPIE": 0.4, "SPECIES_CHARMANDER": 1.0}
        self.assertTrue(r.needs_heal())
        self.assertIn("SPECIES_CATERPIE", r.heal_reason())


class TestViewer(unittest.TestCase):
    def test_viewer_selftest(self):
        try:
            import tkinter
            tkinter.Tk().destroy()
        except Exception as e:   # 画面の無い環境
            self.skipTest(f"tkinter 使用不可: {e}")
        from viewer.app import main
        self.assertTrue(main(selftest=True))



# ---------------- ゲーム状態の統合管理 ----------------
class TestGameState(unittest.TestCase):
    def _records(self, tmp):
        party = [
            {"species": "SPECIES_CATERPIE", "level": 12, "gender": "M", "moves": ["MOVE_TACKLE"], "pp": [20],
             "hp_frac_seen": 1.0, "screen_seen_at": "2026-12-06T15:50:55"},
            {"species": "SPECIES_PIKACHU", "level": 3, "gender": "F", "moves": ["MOVE_GROWL"], "pp": [40]},
            {"species": "SPECIES_PIKACHU", "level": 5, "gender": "M", "moves": ["MOVE_THUNDER_SHOCK"], "pp": [30]},
        ]
        (tmp / "party.json").write_text(json.dumps(party), encoding="utf-8")
        (tmp / "tally.json").write_text(json.dumps({"mon": "SPECIES_CATERPIE", "ev": {"Speed": 3}, "balls": 6}),
                                        encoding="utf-8")
        return tmp / "party.json", tmp / "tally.json", tmp / "none.json"

    def test_records_are_estimates(self):
        import tempfile
        from state.game_state import GameState, ESTIMATED
        with tempfile.TemporaryDirectory() as d:
            st = GameState.from_records(*self._records(Path(d)))
        self.assertEqual(len(st.party), 3)
        # 手元の記録から読んだ値は、画面で確かめた時刻があっても推定
        self.assertEqual(st.party[0].level.status, ESTIMATED)
        self.assertIn("画面", st.party[0].level.source)
        self.assertEqual(st.balls.value, 6)
        self.assertEqual(st.balls.at, "")             # 時刻の分からない推定に今の時刻を入れない
        self.assertEqual(st.party[0].evs.value, {"Speed": 3})
        # 位置の記録が無い・HP を画面で見ていないものは不明として挙がる
        self.assertIn("position", st.unknowns())
        self.assertIn("party.1.hp_frac", st.unknowns())

    def test_party_screen_confirms_and_keeps_moves(self):
        import tempfile
        from state.game_state import GameState, CONFIRMED
        with tempfile.TemporaryDirectory() as d:
            st = GameState.from_records(*self._records(Path(d)))
        screen = {"slots": [
            {"present": True, "species": "SPECIES_PIKACHU", "level": 5, "gender": "M", "hp_frac": 0.5},
            {"present": True, "species": "SPECIES_CATERPIE", "level": 13, "gender": "M", "hp_frac": 1.0},
            {"present": True, "species": "SPECIES_PIKACHU", "level": 3, "gender": "F", "hp_frac": 1.0},
            {"present": False},
        ]}
        st.observe_party_screen(screen, at="2026-12-06T16:00:00")
        self.assertEqual([m.species.value for m in st.party],
                         ["SPECIES_PIKACHU", "SPECIES_CATERPIE", "SPECIES_PIKACHU"])
        # 同じ種類でも性別で正しい個体の技を引き継ぐ
        self.assertEqual(st.party[0].moves.value, ["MOVE_THUNDER_SHOCK"])
        self.assertEqual(st.party[2].moves.value, ["MOVE_GROWL"])
        self.assertEqual(st.party[1].level.value, 13)
        self.assertEqual(st.party[1].level.status, CONFIRMED)
        self.assertTrue(st.party[0].hp_frac.fresh(60, now="2026-12-06T16:00:30"))
        self.assertFalse(st.party[0].hp_frac.fresh(60, now="2026-12-06T16:05:00"))

    def test_roundtrip_and_set(self):
        import tempfile
        from state.game_state import GameState, confirmed
        with tempfile.TemporaryDirectory() as d:
            st = GameState.from_records(*self._records(Path(d)))
            st.set("party.1.hp_frac", confirmed(0.25, "screen:battle", "2026-12-06T16:01:00"))
            st.save(Path(d) / "state.json")
            st2 = GameState.load(Path(d) / "state.json")
        self.assertEqual(st2.to_dict(), st.to_dict())
        self.assertEqual(st2.get("party.1.hp_frac").value, 0.25)
        self.assertIn("ボール: 6", st2.summary())


# ---------------- デバッグ表示のテレメトリー ----------------
class TestTelemetry(unittest.TestCase):
    def test_geometry_matches_to_gba(self):
        from telemetry.client import geometry
        from recognition.localize import to_gba
        frame = np.zeros((1080, 1920, 3), np.uint8)
        frame[0:1040, 180:1740] = 200            # GBA 画面の範囲だけ明るい
        g = geometry(frame.shape)
        self.assertEqual(g["gba_rect"], [180, 0, 1560, 1040])
        self.assertAlmostEqual(g["scale_x"], 6.5)
        self.assertGreater(to_gba(frame).min(), 150)   # 同じ範囲を切り出している
        g2 = geometry((540, 960, 3))
        self.assertEqual(g2["gba_rect"], [90, 0, 780, 520])

    def test_udp_nonblocking_and_received(self):
        import socket
        from telemetry.client import Telemetry, det
        rx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        rx.bind(("127.0.0.1", 0))
        rx.settimeout(2)
        tm = Telemetry(port=rx.getsockname()[1], mode="DRY_RUN")
        tm.frame(np.zeros((1080, 1920, 3), np.uint8), np.zeros((160, 240, 3), np.uint8), force=True, screen="field",
                 detections=[det("player_tile", (112, 72, 128, 88), score=0.9, threshold=0.72, status="ok")])
        m = json.loads(rx.recv(65535).decode("utf-8"))
        self.assertEqual(m["type"], "frame")
        self.assertEqual(m["detections"][0]["space"], "gba")
        self.assertIn("gba_jpeg", m)
        tm.input("A", 80)
        self.assertEqual(json.loads(rx.recv(65535).decode("utf-8"))["button"], "A")
        rx.close()
        # 受け手がいなくても例外を出さない
        tm2 = Telemetry(port=1, mode="DRY_RUN")
        tm2.log("技: MOVE_EMBER")
        self.assertEqual(tm2.logs[-1]["cat"], "BATTLE")

    def test_collector_dedupes(self):
        import tempfile
        from telemetry.dump import Collector
        g = np.random.default_rng(0).integers(0, 255, (160, 240, 3), dtype=np.uint8)
        with tempfile.TemporaryDirectory() as d:
            c = Collector(root=Path(d), min_interval=0)
            self.assertIsNotNone(c.offer(g, "unknown"))
            self.assertIsNone(c.offer(g.copy(), "unknown"))          # 同じ見た目は保存しない
            self.assertIsNotNone(c.offer(255 - g, "unknown"))
            self.assertEqual(Collector(root=Path(d)).hashes.__len__(), 2)   # 起動し直しても重複を覚えている

    def test_stop_dump(self):
        import tempfile
        from unittest import mock
        from telemetry import dump
        from telemetry.client import Telemetry, det
        frame = np.zeros((1080, 1920, 3), np.uint8)
        tm = Telemetry(port=1)
        tm.frame(frame, None, force=True, detections=[det("ocr_line", (11, 120, 229, 137), status="info")])
        tm.input("B", 80)
        with tempfile.TemporaryDirectory() as d:
            with mock.patch.object(dump, "STOPS", Path(d)):
                out = dump.save_stop_dump("試験", frame=frame, last_msg=tm.recent[-1], telemetry=tm)
            info = json.loads((out / "info.json").read_text(encoding="utf-8"))
            self.assertEqual(info["reason"], "試験")
            self.assertEqual(len(info["inputs_30s"]), 1)
            for f in ("raw.png", "gba.png", "annotated.png"):
                self.assertTrue((out / f).exists())
            self.assertTrue(list((out / "rois").glob("*.png")))
            self.assertTrue(list((out / "preproc").glob("ocr_*.png")))


class TestBattleAI(unittest.TestCase):
    """戦闘AIの強化（2026-12-06）: 期待ターン数・PP の節約・能力の段階・トレーナー戦・相手のレベル・捕獲前の状態異常"""
    CH = {"species": "SPECIES_CHARMELEON", "level": 17, "moves": ["MOVE_SCRATCH", "MOVE_GROWL", "MOVE_EMBER", "MOVE_METAL_CLAW"]}

    def test_eff_shown(self):
        from battle.calc import Mon, _eff_safe
        a, d = Mon("SPECIES_CHARMELEON", 17), Mon("SPECIES_METAPOD", 5)
        self.assertEqual(_eff_safe(a, d, "MOVE_EMBER"), 2.0)          # 以前は types を関数として呼んで常に None
        self.assertEqual(_eff_safe(a, d, "MOVE_SCRATCH"), 1.0)

    def test_ko_turns_fixed_damage(self):
        from battle.calc import Mon, ko_turns
        a, d = Mon("SPECIES_VOLTORB", 20), Mon("SPECIES_PIDGEY", 10)
        t, k1, k2 = ko_turns(a, d, "MOVE_SONIC_BOOM", 20)               # 20 ダメージ・命中 90
        self.assertAlmostEqual(k1, 0.9, places=6)
        self.assertAlmostEqual(k2, 0.99, places=6)
        self.assertAlmostEqual(t, 1 / 0.9, places=3)
        t, _, _ = ko_turns(a, d, "MOVE_SONIC_BOOM", 40)
        self.assertAlmostEqual(t, 2 / 0.9, places=2)
        self.assertEqual(ko_turns(a, Mon("SPECIES_GASTLY", 10), "MOVE_SONIC_BOOM", 20)[0], float("inf"))  # ゴーストに効かない

    def test_pp_tiebreak(self):
        from battle.brain import pick_move
        # キャタピーはひっかくでもひのこでも1発。PP の残りが多い ひっかく を選ぶ（ひのこを節約）
        idx, mv, est = pick_move([self.CH], "SPECIES_CATERPIE", "MAP_VIRIDIAN_FOREST", opp_level=4, pp=[35, 40, 25, 35])
        self.assertEqual(mv, "MOVE_SCRATCH")
        self.assertEqual(est["turns"], 1.0)
        idx, mv, _ = pick_move([self.CH], "SPECIES_CATERPIE", "MAP_VIRIDIAN_FOREST", opp_level=4, pp=[5, 40, 25, 35])
        self.assertEqual(mv, "MOVE_METAL_CLAW")       # 命中 95 は 100 と同点扱い（差 0.053 < 0.1）。PP が多い方
        # トランセルはひのこなら1発、ひっかくは2発 → ひのこ（ターン数が優先）
        idx, mv, _ = pick_move([self.CH], "SPECIES_METAPOD", "MAP_VIRIDIAN_FOREST", opp_level=5, pp=[35, 40, 25, 35])
        self.assertEqual(mv, "MOVE_EMBER")

    def test_stages(self):
        from battle.calc import Mon, damage_range
        a = Mon("SPECIES_CHARMELEON", 17)
        base = damage_range(a, Mon("SPECIES_METAPOD", 5), "MOVE_SCRATCH")
        hard = damage_range(a, Mon("SPECIES_METAPOD", 5, stages={"Defense": 2}), "MOVE_SCRATCH")
        self.assertLess(hard[1], base[1])                                  # かたくなる2回で物理が通りにくい
        self.assertEqual(damage_range(a, Mon("SPECIES_METAPOD", 5, stages={"Defense": 2}), "MOVE_EMBER"),
                         damage_range(a, Mon("SPECIES_METAPOD", 5), "MOVE_EMBER"))   # 特殊は防御の段階に関係ない
        crit = damage_range(a, Mon("SPECIES_METAPOD", 5, stages={"Defense": 2}), "MOVE_SCRATCH", crit=True)
        self.assertEqual(crit, damage_range(a, Mon("SPECIES_METAPOD", 5), "MOVE_SCRATCH", crit=True))  # 急所は上がった防御を無視
        low = damage_range(Mon("SPECIES_CHARMELEON", 17, stages={"Attack": -1}), Mon("SPECIES_METAPOD", 5), "MOVE_SCRATCH")
        self.assertLess(low[1], base[1])

    def test_stage_text(self):
        from recognition.text_events import parse
        if not __import__("recognition.names", fromlist=["x"]).species_by_jp():
            self.skipTest("日本語の名前の表（Pokemon Automation のリソース）が無い")
        ev = [e for e in parse("やせいの トランセルの\nぼうぎょりょくが あがった!") if e["type"] == "stage"]
        self.assertEqual([(e["side"], e["stat"], e["delta"], e["species"]) for e in ev], [("opp", "Defense", 1, "SPECIES_METAPOD")])
        ev = [e for e in parse("リザードの\nすばやさが さがった") if e["type"] == "stage"]
        self.assertEqual([(e["side"], e["stat"], e["delta"]) for e in ev], [("me", "Speed", -1)])
        self.assertEqual([e for e in parse("リザードの こうげきりょくは これいじょう さがらない") if e["type"] == "stage"], [])

    def test_runner_stages(self):
        import controller.runner as R
        r = R.Runner.__new__(R.Runner)
        r.log = lambda m: None
        r.conds, r.opp_conds = {}, []
        ctx = R.Ctx(in_battle="wild", active="SPECIES_CHARMELEON")
        r._stage_event({"side": "opp", "stat": "Defense", "delta": 1}, ctx)
        r._stage_event({"side": "opp", "stat": "Defense", "delta": 6}, ctx)
        r._stage_event({"side": "me", "stat": "Speed", "delta": -1, "species": "SPECIES_CHARMELEON"}, ctx)
        r._stage_event({"side": "me", "stat": "Attack", "delta": -1, "species": "SPECIES_BUTTERFREE"}, ctx)   # 場にいない
        self.assertEqual(r._stages(), {"opp": {"Defense": 6}, "me": {"Speed": -1}})
        r._clear_volatile("SPECIES_CHARMELEON")                          # 引っ込めると自分の段階は戻る
        self.assertEqual(r._stages(), {"opp": {"Defense": 6}, "me": {}})
        r._clear_volatile()                                              # 戦闘の終わり
        self.assertEqual(r._stages(), {"me": {}, "opp": {}})

    def test_trainer_mon(self):
        from battle import trainers
        self.assertIn("TRAINER_LEADER_BROCK", trainers.map_trainer_ids("MAP_PEWTER_CITY_GYM"))
        g = trainers.guess_mon("MAP_PEWTER_CITY_GYM", "SPECIES_ONIX")
        self.assertEqual((g["trainer"], g["level"]), ("TRAINER_LEADER_BROCK", 14))
        g = trainers.guess_mon("MAP_VIRIDIAN_FOREST", "SPECIES_WEEDLE", level=6)
        self.assertEqual((g["level"], g["candidates"]), (6, 1))
        self.assertIsNone(trainers.guess_mon("MAP_VIRIDIAN_FOREST", "SPECIES_ONIX"))

    def test_trainer_battle_picks_move(self):
        """トレーナー戦でも技を選ぶ（以前は常に1番目の技）"""
        import controller.runner as R
        r = R.Runner.__new__(R.Runner)
        r.log = lambda m: None
        r.pos, r.home_map, r.last_gba = ("MAP_PEWTER_CITY_GYM", 5, 5), None, None
        ctx = R.Ctx(in_battle="trainer", trainer_mon={"species": "SPECIES_ONIX"}, trainer_seen=["SPECIES_GEODUDE", "SPECIES_ONIX"])
        info = r._opp_info(ctx)
        self.assertEqual((info["level"], info["trainer"]), (14, "TRAINER_LEADER_BROCK"))
        from battle.brain import pick_move
        sq = {"species": "SPECIES_IVYSAUR", "level": 16, "moves": ["MOVE_TACKLE", "MOVE_GROWL", "MOVE_VINE_WHIP", "MOVE_LEECH_SEED"]}
        _, mv, _ = pick_move([sq], "SPECIES_ONIX", "MAP_PEWTER_CITY_GYM", opp_level=info["level"], opp_moves=info["moves"],
                             opp_ivs=info["ivs"])
        self.assertEqual(mv, "MOVE_VINE_WHIP")

    def test_opp_level(self):
        from recognition.hpdigits import digit_glyphs, opp_level, OPP_LEVEL
        gl = dict(digit_glyphs())
        def draw(text):
            g = np.full((160, 240, 3), (200, 230, 230), np.uint8)
            x, _, y0 = OPP_LEVEL
            x += 1
            for ch in text:
                g[y0:y0 + 6, x:x + 7][gl[ch]] = (60, 60, 60)
                x += 8
            return g
        self.assertEqual(opp_level(draw("4"))[0], 4)
        self.assertEqual(opp_level(draw("14"))[0], 14)
        self.assertIsNone(opp_level(np.full((160, 240, 3), 200, np.uint8)))

    def test_status_before_catch(self):
        from battle.brain import status_move
        bf = [{"species": "SPECIES_BUTTERFREE", "level": 15, "moves": ["MOVE_CONFUSION", "MOVE_TACKLE", "MOVE_POISON_POWDER", "MOVE_SLEEP_POWDER"]}]
        self.assertEqual(status_move(bf, "SPECIES_PIKACHU")[1], "MOVE_SLEEP_POWDER")
        self.assertIsNone(status_move(bf, "SPECIES_PIKACHU", opp_status="まひ"))      # もう状態異常
        self.assertIsNone(status_move(bf, "SPECIES_PIKACHU", pp=[25, 35, 35, 0]))    # どくのこな は使わない
        bf[0]["moves"][3] = "MOVE_STUN_SPORE"
        self.assertEqual(status_move(bf, "SPECIES_PIKACHU")[1], "MOVE_STUN_SPORE")
        tw = [{"species": "SPECIES_PIKACHU", "level": 10, "moves": ["MOVE_THUNDER_WAVE"]}]
        self.assertIsNone(status_move(tw, "SPECIES_GEODUDE"))                          # でんじは は じめん に効かない

    def test_battle_menu_uses_stages_and_pp(self):
        """戦闘コマンドの画面で、能力の段階・残りPP・画面のレベルを使って技を選び、カーソルを動かす"""
        from unittest import mock
        import controller.runner as R
        from controller.safety import SafetyMonitor
        from telemetry.client import NullTelemetry
        party = [dict(self.CH)]
        r = R.Runner.__new__(R.Runner)
        r.presses, r.logs = [], []
        r.press = lambda b, **k: r.presses.append(b)
        r.log = r.logs.append
        r.tm, r.safety = NullTelemetry(), SafetyMonitor()
        r.pos, r.home_map, r.last_gba = ("MAP_VIRIDIAN_FOREST", 5, 13), None, np.zeros((160, 240, 3), np.uint8)
        r.member_hp, r.member_hp_exact, r.last_hp, r.run_hp, r.catch_hp = {}, {}, 1.0, 0.3, 0.5
        r.max_train_turns, r.balls, r.ball_floor = 8, 5, 5
        r.pp, r.move_use = {"SPECIES_CHARMELEON": [35, 40, 25, 35]}, {}
        r._save_pp = lambda: None
        r.conds, r.opp_conds = {}, []
        r.dry_run = True
        ctx = R.Ctx(in_battle="wild", active="SPECIES_CHARMELEON",
                    mon={"species": "SPECIES_METAPOD", "shiny": False, "level": 5})
        with mock.patch.object(R, "load_party", lambda: party), mock.patch.object(R, "hp_fraction", lambda g: 1.0),                 mock.patch.object(R, "battle_hp", lambda g: None), mock.patch.object(R, "opp_hp_fraction", lambda g: 1.0):
            r.handle_ui("battle_menu", None, ctx)
            self.assertEqual(r.presses[-4:], ["UP", "LEFT", "DOWN", "A"])          # 左下（3番目）
            self.assertIn("MOVE_EMBER", " ".join(r.logs))               # トランセルには ひのこ（1発）
            self.assertEqual(r.pp["SPECIES_CHARMELEON"], [35, 40, 24, 35])
            # ひのこの PP が切れ、相手が かたくなる を使った。ひっかく と メタルクロー はどちらも2発（差 0.1 以内）で
            # PP も同じなので、並びの前の ひっかく
            r.presses.clear()
            r.logs.clear()
            r._stage_event({"side": "opp", "stat": "Defense", "delta": 1}, ctx)
            r.pp["SPECIES_CHARMELEON"][2] = 0
            r.handle_ui("battle_menu", None, ctx)
            self.assertIn("MOVE_SCRATCH", " ".join(r.logs))
            self.assertIn("Defense", " ".join(r.logs))                  # 段階をログに出す
            self.assertEqual(r.presses[-3:], ["UP", "LEFT", "A"])       # 左上（1番目）
            r.presses.clear()
            r.pp["SPECIES_CHARMELEON"][0] = 0                            # ひっかくも PP 切れ → メタルクロー
            r.handle_ui("battle_menu", None, ctx)
            self.assertEqual(r.presses[-5:], ["UP", "LEFT", "RIGHT", "DOWN", "A"])   # 右下（4番目）

    def test_deadline_prefers_sure_move(self):
        """倒される前に出せる回数（deadline）があるとき、その回数までに倒す確率で技を選ぶ（2026-12-09 命中を下げられて外した）"""
        from battle.calc import Mon, choose_move
        a = Mon("SPECIES_CHARMELEON", 20, moves=["MOVE_MEGA_KICK", "MOVE_SWIFT"], stages={"Accuracy": -2})
        d = Mon("SPECIES_RATTATA", 16)
        self.assertEqual(choose_move(a, d, dfn_hp=30, deadline=1)[1], "MOVE_MEGA_KICK")   # 1回しかないなら賭ける
        self.assertEqual(choose_move(a, d, dfn_hp=30, deadline=2)[1], "MOVE_SWIFT")       # 2回あれば必ず当たる技で確実に

    RIVAL_SQ = dict(opp_level=18, opp_moves=["MOVE_TACKLE", "MOVE_TAIL_WHIP", "MOVE_WITHDRAW", "MOVE_WATER_GUN"],
                    opp_ivs={k: 12 for k in ("HP", "Attack", "Defense", "Speed", "SpAttack", "SpDefense")})
    CH20 = {"species": "SPECIES_CHARMELEON", "level": 20, "moves": ["MOVE_SCRATCH", "MOVE_MEGA_KICK", "MOVE_EMBER", "MOVE_METAL_CLAW"]}
    BF29 = {"species": "SPECIES_BUTTERFREE", "level": 29, "moves": ["MOVE_TACKLE", "MOVE_SLEEP_POWDER", "MOVE_CONFUSION", "MOVE_GUST"]}

    def test_matchup_rival_squirtle(self):
        """ライバルのゼニガメ（からにこもる +2・しっぽをふる・みずでっぽう）: リザードは不利、バタフリーは勝てる"""
        from battle.brain import matchup
        ch = matchup(self.CH20, "SPECIES_SQUIRTLE", "MAP_CERULEAN_CITY", my_hp_frac=0.6, my_stages={"Accuracy": -1},
                     opp_stages={"Defense": 2}, **self.RIVAL_SQ)
        bf = matchup(self.BF29, "SPECIES_SQUIRTLE", "MAP_CERULEAN_CITY", opp_stages={"Defense": 2}, **self.RIVAL_SQ)
        self.assertLess(ch["p_win"], 0.4)
        self.assertGreater(bf["p_win"], 0.9)
        conf = matchup(self.BF29, "SPECIES_SQUIRTLE", "MAP_CERULEAN_CITY", confused=True, **self.RIVAL_SQ)
        self.assertLessEqual(conf["acts"], bf["acts"] // 2)                 # 混乱は技を出せる回数を半分に見る

    def _tactic_runner(self, party):
        import controller.runner as R
        from telemetry.client import NullTelemetry
        r = R.Runner.__new__(R.Runner)
        r.logs, r.switched_to = [], []
        r.log = r.logs.append
        r.tm = NullTelemetry()
        r.pos, r.home_map, r.last_gba = ("MAP_CERULEAN_CITY", 24, 6), None, np.zeros((160, 240, 3), np.uint8)
        r.member_hp = {p_["species"]: 1.0 for p_ in party}
        r.pp, r.conds, r.opp_conds = {}, {}, []
        info = dict(species="SPECIES_SQUIRTLE", level=18, moves=self.RIVAL_SQ["opp_moves"], ivs=self.RIVAL_SQ["opp_ivs"])
        r._opp_info = lambda ctx: info
        r._switch_to = lambda ctx, u, why="", check_stay=True: (r.switched_to.append((u, why, check_stay)), True)[1]
        return r, R

    def test_tactical_switch(self):
        """トレーナー戦で不利なら勝てる手持ちへ入れ替える。有利なら入れ替えない。同じ相手には戻さない"""
        from unittest import mock
        party = [dict(self.CH20), dict(self.BF29)]
        r, R = self._tactic_runner(party)
        ctx = R.Ctx(in_battle="trainer", active="SPECIES_CHARMELEON")
        r.stages = {"me": {"Accuracy": -1}, "opp": {"Defense": 2}}
        with mock.patch.object(R, "load_party", lambda: party), mock.patch.object(R, "opp_hp_fraction", lambda g: 1.0):
            self.assertTrue(r._tactical_switch(ctx, 0.6))
            self.assertEqual(r.switched_to[0][0], "SPECIES_BUTTERFREE")
            self.assertFalse(r.switched_to[0][2])                           # 野生の安全監視は使わない
            self.assertIn(("SPECIES_CHARMELEON", "SPECIES_SQUIRTLE"), ctx.benched)
            # バタフリーが場にいて有利: 入れ替えない
            ctx2 = R.Ctx(in_battle="trainer", active="SPECIES_BUTTERFREE",
                         order=["SPECIES_BUTTERFREE", "SPECIES_CHARMELEON"], switched=True)
            r.stages = {"me": {}, "opp": {}}
            r.switched_to.clear()
            self.assertFalse(r._tactical_switch(ctx2, 1.0))
            # バタフリーが混乱: リザードは同じゼニガメに負けて引っ込めたので戻さない
            ctx2.benched.add(("SPECIES_CHARMELEON", "SPECIES_SQUIRTLE"))
            r.conds = {"SPECIES_BUTTERFREE": ["こんらん"]}
            self.assertFalse(r._tactical_switch(ctx2, 1.0))
            self.assertEqual(r.switched_to, [])

    def test_once_only_tutor_skipped(self):
        """1回しか使えない教え技の手順は使わない（2026-12-09 メガトンキックを勝手に覚えさせた）。チュートリアルは別"""
        import controller.runner as R
        op = {"op": "talk", "map": "MAP_ROUTE4", "x": 49, "y": 3, "script": "Route4_EventScript_MegaKickTutor",
              "answers": [{"yes": True, "text": "Text_MegaKickTeach"}, {"yes": True, "text": "Text_MoveCanOnlyBeLearnedOnce"}]}
        self.assertIn("教え技", R.Runner.once_only(op))
        self.assertIsNone(R.Runner.once_only({"op": "step_on", "script": "ViridianCity_EventScript_TutorialTriggerRight"}))
        r = R.Runner.__new__(R.Runner)
        r.logs = []
        r.log = r.logs.append
        r.dry_run = True
        self.assertEqual(r.run_op(op, None), "skipped")
        self.assertIn("勝手に使わない", " ".join(r.logs))

    def test_items_data(self):
        """回復の道具: 店の品の並び・買う物・使う道具の選び方（2026-12-09 「回復アイテムを適宜買ったり使ったりして」）"""
        from battle import items as I
        ml = I.mart_lists()
        self.assertEqual(ml["MAP_CERULEAN_CITY_MART"][:3], ["ITEM_POKE_BALL", "ITEM_SUPER_POTION", "ITEM_POTION"])
        want = I.shopping_list("MAP_CERULEAN_CITY_MART", {"ITEM_ANTIDOTE": 4})
        self.assertEqual(want[0][:3], ("ITEM_SUPER_POTION", 1, 700))          # HP の道具は店にある強いほう1種類
        self.assertNotIn("ITEM_ANTIDOTE", [w[0] for w in want])             # もう足りている
        self.assertEqual(sum(n * p for _, _, p, n in I.shopping_list("MAP_CERULEAN_CITY_MART", {}, have_money=800)) <= 800, True)
        self.assertEqual(I.best_hp_item({"ITEM_POTION": 1, "ITEM_SUPER_POTION": 1}, 15), "ITEM_POTION")
        self.assertEqual(I.best_hp_item({"ITEM_POTION": 1, "ITEM_SUPER_POTION": 1}, 40), "ITEM_SUPER_POTION")
        self.assertIsNone(I.best_hp_item({}, 40))
        self.assertEqual(I.cure_item({"ITEM_ANTIDOTE": 1, "ITEM_FULL_HEAL": 1}, "psn"), "ITEM_ANTIDOTE")
        self.assertIsNone(I.cure_item({"ITEM_ANTIDOTE": 1}, "par"))

    def test_battle_item_when_losing(self):
        """トレーナー戦で不利・入れ替え先が無いとき、回復で勝つ確率が大きく上がるならキズぐすりを使う"""
        from unittest import mock
        import controller.runner as R
        from battle import items as I
        party = [dict(self.CH20)]
        r, R = self._tactic_runner(party)
        used = []
        r.battle_item_hook = lambda it, slot: (used.append((it, slot)), True)[1]
        r.dry_run = False
        info = dict(species="SPECIES_MACHOP", level=13, moves=["MOVE_LOW_KICK", "MOVE_LEER", "MOVE_FOCUS_ENERGY"],
                    ivs={k: 12 for k in ("HP", "Attack", "Defense", "Speed", "SpAttack", "SpDefense")})
        r._opp_info = lambda ctx: info
        ctx = R.Ctx(in_battle="trainer", active="SPECIES_CHARMELEON")
        r.stages = {"me": {}, "opp": {}}
        with mock.patch.object(R, "load_party", lambda: party), mock.patch.object(R, "opp_hp_fraction", lambda g: 1.0),                 mock.patch.object(I, "load_bag", lambda path=None: {"ITEM_SUPER_POTION": 2}):
            r._tactical_switch(ctx, 0.15)
        self.assertEqual(used, [("ITEM_SUPER_POTION", 0)])
        # 道具が無ければ使わない
        used.clear()
        ctx2 = R.Ctx(in_battle="trainer", active="SPECIES_CHARMELEON")
        with mock.patch.object(R, "load_party", lambda: party), mock.patch.object(R, "opp_hp_fraction", lambda g: 1.0),                 mock.patch.object(I, "load_bag", lambda path=None: {}):
            self.assertFalse(r._tactical_switch(ctx2, 0.15))
        self.assertEqual(used, [])

    def test_item_fix_ok(self):
        """道具で直せる理由（HP・だれのか分かる状態異常）だけのときに道具を試す。PP・倒れた・だれか分からない状態異常はセンター"""
        import controller.runner as R
        r = R.Runner.__new__(R.Runner)
        r.pp_low, r.move_use, r.pp, r.main_species = 2, {}, {}, None
        r.member_hp, r.conds, r.status_bad = {"A": 0.3}, {}, False
        with __import__("unittest").mock.patch.object(R, "load_party", lambda: []):
            self.assertTrue(r._item_fix_ok())
            r.member_hp["B"] = 0.0
            self.assertFalse(r._item_fix_ok())
            r.member_hp = {"A": 0.3}
            r.status_bad = True
            self.assertFalse(r._item_fix_ok())
            r.conds = {"A": ["どく"]}
            self.assertTrue(r._item_fix_ok())

    def test_note_switch_order(self):
        """入れ替えは戦闘中の手持ち画面の先頭と k 番目の交換。2回目の入れ替えでも並びが分かる"""
        from unittest import mock
        import controller.runner as R
        party = [{"species": s_, "level": 10, "moves": []} for s_ in ("SPECIES_A", "SPECIES_B", "SPECIES_C")]
        r = R.Runner.__new__(R.Runner)
        ctx = R.Ctx(in_battle="trainer")
        with mock.patch.object(R, "load_party", lambda: party):
            r._note_switch(ctx, 2)
            self.assertEqual(r._battle_order(ctx), ["SPECIES_C", "SPECIES_B", "SPECIES_A"])
            r._note_switch(ctx, 1)
            self.assertEqual(r._battle_order(ctx), ["SPECIES_B", "SPECIES_C", "SPECIES_A"])

    def test_wild_confused_flees(self):
        """野生戦で混乱・命中 -2 なら逃げる理由になる"""
        import controller.runner as R
        r = R.Runner.__new__(R.Runner)
        r.conds = {"SPECIES_X": ["こんらん"]}
        ctx = R.Ctx(in_battle="wild", active="SPECIES_X")
        self.assertIn("混乱", r._hindered(ctx))
        r.conds = {}
        r.stages = {"me": {"Accuracy": -2}, "opp": {}}
        self.assertIn("命中", r._hindered(ctx))
        r.stages = {"me": {"Accuracy": -1}, "opp": {}}
        self.assertIsNone(r._hindered(ctx))

    def test_first_strike(self):
        from battle.brain import first_strike
        self.assertEqual(first_strike([self.CH], "SPECIES_CATERPIE", "MAP_VIRIDIAN_FOREST"), "me")
        self.assertEqual(first_strike([self.CH], "SPECIES_CATERPIE", "MAP_VIRIDIAN_FOREST", my_stages={"Speed": -6},
                                      my_status="par"), "opp")


class TestDebugServerRestricted(unittest.TestCase):
    """スマホなど、この PC 以外から: 合言葉なしは見るだけ（制限モード）、合言葉を入れると操作もできる（2026-12-07）"""

    def test_restricted_mode_and_login(self):
        import asyncio
        sys.path.append(str(ROOT / "scripts"))
        import debug_server as ds
        from aiohttp.test_utils import TestClient, TestServer

        async def run():
            saved = ds.LOOPBACK
            ds.LOOPBACK = ()                          # 試験の接続（127.0.0.1）を、ほかの機器からとして扱う
            try:
                c = TestClient(TestServer(ds.make_app(ds.Hub(), token="t" * 24)))
                await c.start_server()
                same = {"X-FRLG": "1", "Origin": f"http://{c.host}:{c.port}"}
                try:
                    r = await c.get("/")
                    self.assertEqual(r.status, 200)                          # 合言葉なしでも見られる
                    self.assertEqual((await (await c.get("/api/auth")).json())["auth"], False)
                    # 操作は断る（存在しない操作の名前で試す。実機の停止予約には触れない）
                    r = await c.post("/api/control/zzz", headers=same)
                    self.assertEqual(r.status, 403)
                    self.assertIn("制限モード", (await r.json())["msg"])
                    r = await c.post("/api/login", json={"k": "x" * 24}, headers=same)
                    self.assertEqual(r.status, 403)                          # 違う合言葉
                    r = await c.post("/api/login", json={"k": "t" * 24})
                    self.assertEqual(r.status, 403)                          # このページからの送信でない
                    r = await c.post("/api/login", json={"k": "t" * 24}, headers=same)
                    self.assertEqual(r.status, 200)
                    self.assertEqual((await (await c.get("/api/auth")).json())["auth"], True)
                    r = await c.post("/api/control/zzz", headers=same)
                    self.assertEqual(r.status, 404)                          # 合言葉の後は操作の口まで届く
                    r = await c.post("/api/logout", headers=same)
                    self.assertEqual(r.status, 200)
                    self.assertEqual((await (await c.get("/api/auth")).json())["auth"], False)
                    for _ in range(5):                                        # 間違いが続いたら受け付けない
                        await c.post("/api/login", json={"k": "x" * 24}, headers=same)
                    r = await c.post("/api/login", json={"k": "t" * 24}, headers=same)
                    self.assertEqual(r.status, 429)
                finally:
                    await c.close()
            finally:
                ds.LOOPBACK = saved

        asyncio.run(run())


class TestBlackNotUi(unittest.TestCase):
    """暗転（ドアの出入り）は会話・イベントに数えない。数えると、踏むと起きるイベントへ向かう途中でドアを出ただけで
    手順を終えていた（2026-12-08 ニビのランニングシューズ）"""

    def test_black_does_not_count(self):
        from controller.runner import Runner, Ctx
        r = Runner.__new__(Runner)
        r.sleep = lambda t: None
        ctx = Ctx()
        Runner.handle_ui(r, "black", None, ctx)
        self.assertEqual(ctx.ui, 0)


class TestChooseForget(unittest.TestCase):
    """レベルアップの5つ目の技: ひでん技は忘れない・弱い技だけ入れ替える（2026-12-08）"""

    def test_choose(self):
        from battle.learn import choose_forget
        cm = ["MOVE_SCRATCH", "MOVE_CUT", "MOVE_EMBER", "MOVE_METAL_CLAW"]
        self.assertIsNone(choose_forget("SPECIES_CHARMELEON", cm, "MOVE_SCARY_FACE"))
        self.assertEqual(choose_forget("SPECIES_CHARMELEON", cm, "MOVE_FLAMETHROWER"), 0)
        hm = ["MOVE_CUT", "MOVE_FLASH", "MOVE_SURF", "MOVE_STRENGTH"]
        self.assertIsNone(choose_forget("SPECIES_CHARMELEON", hm, "MOVE_FLAMETHROWER"))


class TestSpinTiles(unittest.TestCase):
    """回転床（ロケット団アジト）: 乗るとその向きに滑り、止まる床か壁で止まる（2026-12-08）"""

    def test_spin_slide(self):
        from navigation.pathfind import Planner, State
        p = Planner(world())
        got = {(st.action, st.direction, ns.x, ns.y) for ns, st in p.neighbors(State("MAP_ROCKET_HIDEOUT_B2F", 9, 19, 3, False))}
        # (9,20) は右向きの回転床。(13,20) の止まる床まで 4 マス滑る
        self.assertIn(("spin", "DOWN", 13, 20), got)

    def test_dynamic_warp(self):
        from navigation.pathfind import find_route, State, Options
        st = State("MAP_ROCKET_HIDEOUT_ELEVATOR", 0, 3, 3, False)
        self.assertFalse(find_route(world(), st, "MAP_ROCKET_HIDEOUT_B4F", (19, 5)).get("found"))
        r = find_route(world(), st, "MAP_ROCKET_HIDEOUT_B4F", (19, 5),
                       opts=Options(dynamic_warp=("MAP_ROCKET_HIDEOUT_B4F", 20, 23)))
        self.assertTrue(r.get("found"))


class TestHoldMs(unittest.TestCase):
    """長押しの長さ: 向きが分からないときも、離す時刻がマスの境目に来ない（2026-12-08）"""

    def test_hold_ms(self):
        from controller.runner import hold_ms, STEP_MS, TURN_MS, HOLD_EARLY_MS
        for n in (2, 3, 5):
            self.assertEqual(hold_ms(n, "UP", "UP"), n * STEP_MS - HOLD_EARLY_MS)
            self.assertEqual(hold_ms(n, "UP", "DOWN"), n * STEP_MS - HOLD_EARLY_MS + TURN_MS)
            self.assertEqual(hold_ms(n, "UP", frozenset(["UP"])), hold_ms(n, "UP", "UP"))
            self.assertEqual(hold_ms(n, "UP", frozenset(["LEFT", "DOWN"])), hold_ms(n, "UP", "DOWN"))
            ms = hold_ms(n, "UP", frozenset(["UP", "LEFT"]))
            # d を向いていた: n マス目は (n-1)*STEP .. n*STEP。違う向きだった: TURN_MS だけ後ろへずれる
            for start in (0, TURN_MS):
                lo, hi = start + (n - 1) * STEP_MS, start + n * STEP_MS
                self.assertGreaterEqual(min(ms - lo, hi - ms), (STEP_MS - TURN_MS) / 2 - 1)


if __name__ == "__main__":
    unittest.main()


class TestBike(unittest.TestCase):
    """自転車: 乗っているときは 1 マス 6 フレームで、B を押さずに一続きの入力にする。乗れないマップに入ったら降りたとみなす"""

    def _runner(self):
        import controller.runner as R
        from navigation.world import World
        r = R.Runner.__new__(R.Runner)
        r.w = World()
        r.log = lambda m: None
        r.sleep = lambda t: None
        r.on_bike, r.bike_ok, r.bike_short, r.no_bike_maps = True, True, 0, set()
        r.can_run, r.surfing, r.healing, r.dry_run = True, False, False, True
        r.trace, r.blocked = [], set()
        held = []

        class Pad:
            def queue_holds(self, h):
                held.extend(h)

            def busy(self):
                return False

        class Tm:
            def input(self, *a, **k):
                pass
        r.pad, r.tm = Pad(), Tm()
        return r, R, held

    def test_bike_chain_timing(self):
        r, R, held = self._runner()
        r.pos = ("MAP_ROUTE6", 10, 20)
        moves = [{"map_id": "MAP_ROUTE6", "x": 10, "y": 20 - i, "dir": "UP", "action": "walk"} for i in range(1, 5)]
        r.wait_field = lambda ctx, prior=(), expect=None, **k: tuple(expect)
        self.assertEqual(r._walk_chain(moves, R.Ctx(), False), "ok")
        self.assertEqual(len(held), 1)
        btns, ms = held[0]
        self.assertEqual(btns, ("UP",))                       # 自転車では B を押さない
        self.assertAlmostEqual(ms, 3.5 * R.BIKE_EXACT, delta=2)  # 4 マス目の途中で離す

    def test_bike_maps(self):
        r, R, held = self._runner()
        self.assertTrue(r._bike_map("MAP_ROUTE6"))
        self.assertFalse(r._bike_map("MAP_CERULEAN_CITY_POKEMON_CENTER_1F"))
        step = {"map_id": "MAP_CERULEAN_CITY_POKEMON_CENTER_1F", "x": 7, "y": 8, "dir": "UP", "action": "walk"}
        self.assertFalse(r.bike_tile(step))


class TestHmPlan(unittest.TestCase):
    def test_slaves(self):
        from battle.hm_plan import teach_target, can_learn
        party = [{"species": "SPECIES_CHARMELEON", "moves": ["MOVE_SCRATCH", "MOVE_GROWL", "MOVE_EMBER", "MOVE_METAL_CLAW"]},
                 {"species": "SPECIES_NIDORINO", "moves": ["MOVE_LEER", "MOVE_PECK", "MOVE_POISON_STING", "MOVE_DOUBLE_KICK"]},
                 {"species": "SPECIES_SPEAROW", "moves": ["MOVE_PECK", "MOVE_GROWL"]}]
        # いあいぎりは手順ではリザード指定でも、秘伝技要員のニドリーノへ（にらみつける を忘れる）
        self.assertEqual(teach_target({"move": "MOVE_CUT", "mon": "SPECIES_CHARMELEON", "forget": "MOVE_GROWL"}, party), (1, "MOVE_LEER"))
        self.assertEqual(teach_target({"move": "MOVE_FLY", "mon": "SPECIES_FEAROW"}, party), (2, None))
        k, why = teach_target({"move": "MOVE_SURF", "mon": "SPECIES_NIDOKING"}, party)
        self.assertIsNone(k)
        self.assertFalse(can_learn("SPECIES_NIDORINO", "MOVE_SURF"))
        self.assertTrue(can_learn("SPECIES_NIDOKING", "MOVE_SURF"))


class TestMoveLog(unittest.TestCase):
    """技の記録（2026-12-09 ユーザー「技が有用だったかどうかを記録しよう」）"""

    def test_stream_miss_and_ko(self):
        import json
        from battle.move_log import from_stream

        def ln(text, *events, t="2026-12-09T10:00:00"):
            return json.dumps({"t": t, "screen": "battle", "text": text, "events": list(events), "battle": "wild"})
        me = {"type": "move_used", "species": "SPECIES_CHARMELEON", "move": "MOVE_MEGA_KICK", "side": "me"}
        opp = {"type": "move_used", "species": "SPECIES_DROWZEE", "move": "MOVE_POUND", "side": "opp"}
        lines = [ln("リザードの\nメガトンキック!", me, t="2026-12-09T10:00:01"),
                 ln("しかし リザードの\nこうげきは はずれた!", {"type": "missed"}, t="2026-12-09T10:00:02"),
                 ln("やせいの スリープの\nはたく!", opp, t="2026-12-09T10:00:03"),
                 ln("しかし やせいの スリープの\nこうげきは はずれた!", {"type": "missed"}, t="2026-12-09T10:00:04"),
                 ln("リザードの\nメガトンキック!", me, t="2026-12-09T10:00:05"),
                 ln("きゅうしょに あたった!", {"type": "critical"}, t="2026-12-09T10:00:06"),
                 ln("やせいの スリープは たおれた!", {"type": "opp_fainted"}, t="2026-12-09T10:00:07")]
        uses = from_stream(lines)
        self.assertEqual([(u["hit"], u["crit"], u["ko"]) for u in uses], [(False, False, False), (True, True, True)])

    def test_live_damage(self):
        import tempfile
        from pathlib import Path
        from battle.move_log import MoveLog
        p = Path(tempfile.mkdtemp()) / "m.jsonl"
        ml = MoveLog(p)
        ml.start("SPECIES_CHARMELEON", "MOVE_METAL_CLAW", opp_hp_before=1.0)
        ml.event({"type": "move_used", "side": "me", "move": "MOVE_METAL_CLAW"})
        ml.turn_end(0.4)
        d = json.loads(p.read_text(encoding="utf-8").splitlines()[0])
        self.assertTrue(d["hit"])
        self.assertAlmostEqual(d["damage_frac"], 0.6)

    def test_spare_move_in_wild(self):
        import controller.runner as R
        r = R.Runner.__new__(R.Runner)
        table = [{"idx": 1, "move": "MOVE_MEGA_KICK", "turns": 1.333, "acc": 0.75, "pp_left": 4},
                 {"idx": 3, "move": "MOVE_METAL_CLAW", "turns": 1.9, "acc": 0.95, "pp_left": 30},
                 {"idx": 0, "move": "MOVE_SCRATCH", "turns": 2.6, "acc": 1.0, "pp_left": 30}]
        alt = r._spare_move(table, "MOVE_MEGA_KICK", {"turns": 1.333, "acc": 0.75, "pp_left": 4})
        self.assertEqual(alt["move"], "MOVE_METAL_CLAW")
        # 確かな技でも倒すのに 1 ターン以上多くかかるなら温存しない
        self.assertIsNone(r._spare_move(table[:1] + table[2:], "MOVE_MEGA_KICK", {"turns": 1.333, "acc": 0.75, "pp_left": 4}))


class TestMovePlan(unittest.TestCase):
    """この先の強い相手への効き目で技を選ぶ（2026-12-09 ユーザー「どの技を覚えさせておくのが1番ストーリー攻略に使えるか」）"""

    def test_flamethrower_replaces_weak_move(self):
        from battle.moveplan import choose_forget_plan, upcoming
        me = {"species": "SPECIES_CHARMELEON", "level": 34,
              "moves": ["MOVE_SCRATCH", "MOVE_MEGA_KICK", "MOVE_EMBER", "MOVE_METAL_CLAW"]}
        k = choose_forget_plan(me, "MOVE_FLAMETHROWER", trainers=upcoming(["TRAINER_LEADER_MISTY"]))
        self.assertIsNotNone(k)
        self.assertNotEqual(me["moves"][k], "MOVE_MEGA_KICK")

    def test_no_change_for_useless_move(self):
        from battle.moveplan import choose_forget_plan, upcoming
        me = {"species": "SPECIES_BUTTERFREE", "level": 40,
              "moves": ["MOVE_SLEEP_POWDER", "MOVE_CONFUSION", "MOVE_GUST", "MOVE_PSYBEAM"]}
        self.assertIsNone(choose_forget_plan(me, "MOVE_SAFEGUARD", trainers=upcoming()))

    def test_hm_kept(self):
        from battle.moveplan import choose_forget_plan, upcoming
        me = {"species": "SPECIES_NIDORINO", "level": 22, "moves": ["MOVE_CUT", "MOVE_PECK", "MOVE_POISON_STING", "MOVE_DOUBLE_KICK"]}
        k = choose_forget_plan(me, "MOVE_HORN_ATTACK", trainers=upcoming())
        self.assertNotEqual(k, 0)


class TestBallConfirm(unittest.TestCase):
    """ボールを投げる前に、選んでいる行の名前と数を画面で確かめる（2026-12-10。マスターボールの誤使用を防ぐ）"""

    def test_choice(self):
        from recognition.bag import ball_choice
        rows = [("マスターボール", 1), ("モンスターボール", 7), ("とじる", None)] + [("", None)] * 3
        self.assertEqual(ball_choice({"rows": rows, "cursor": 0}, 7), ("move", "DOWN", 1))   # 先頭がマスターボール
        self.assertEqual(ball_choice({"rows": rows, "cursor": 1}, 7), ("ok", "モンスターボール", 7))
        self.assertEqual(ball_choice({"rows": rows, "cursor": 1}, 5)[0], "ok")                # 数の違いは呼ぶ側で読み直す
        only_master = [("マスターボール", 1), ("とじる", None)] + [("", None)] * 4
        self.assertEqual(ball_choice({"rows": only_master, "cursor": 0}, 0)[0], "stop")
        self.assertEqual(ball_choice(None, 3)[0], "stop")
        self.assertEqual(ball_choice({"rows": [("モンスターボール", None)] + [("", None)] * 5, "cursor": 0}, 3)[0], "stop")
        self.assertEqual(ball_choice({"rows": [("モンスターボール??", 2)] + [("", None)] * 5, "cursor": 0}, 2),
                         ("ok", "モンスターボール", 2))

    def _runner(self, screens):
        import controller.runner as R
        r = R.Runner.__new__(R.Runner)
        r.presses, r.logs = [], []
        r.press = lambda b, **k: r.presses.append(b)
        r.sleep = lambda t: None
        r.log = r.logs.append
        r.dry_run = False
        r.balls = 7
        it = iter(screens)
        cur = {"s": None}

        def fake_read(_g):
            cur["s"] = next(it, cur["s"])
            return cur["s"]
        from recognition import bag
        orig = (bag.bag_screen, bag.bag_any, bag.item_menu)
        bag.bag_screen, bag.bag_any, bag.item_menu = fake_read, (lambda g: False), (lambda g: None)
        self.addCleanup(lambda: setattr(bag, "bag_screen", orig[0]) or setattr(bag, "bag_any", orig[1])
                        or setattr(bag, "item_menu", orig[2]))

        class Src:
            def frame(self):
                return np.zeros((1080, 1920, 3), np.uint8)
        r.src = Src()
        return r, R

    def test_moves_off_master_ball(self):
        rows = [("マスターボール", 1), ("モンスターボール", 7)] + [("", None)] * 4
        r, R = self._runner([{"rows": rows, "cursor": 0}, {"rows": rows, "cursor": 1}])
        self.assertEqual(r._confirm_ball(), "モンスターボール")
        self.assertEqual(r.presses, ["DOWN"])

    def test_count_mismatch_follows_screen(self):
        rows = [("モンスターボール", 4)] + [("", None)] * 5
        r, R = self._runner([{"rows": rows, "cursor": 0}] * 5)
        r._confirm_ball()
        self.assertEqual(r.balls, 4)          # 3 回読んで同じなら画面の数に合わせる

    def test_unreadable_stops(self):
        r, R = self._runner([None] * 200)
        with self.assertRaises(R.Stop):
            r._confirm_ball()


class TestStopDump(unittest.TestCase):
    """停止時の保存の共通処理（telemetry/dump.dump_stop）: autoplay からも使う（2026-12-10）"""

    def test_dump_and_handoff(self):
        import tempfile
        from telemetry import dump
        from telemetry.client import NullTelemetry
        tmp = Path(tempfile.mkdtemp())
        orig = dump.STOPS
        dump.STOPS = tmp
        self.addCleanup(lambda: setattr(dump, "STOPS", orig))

        class Text:
            def recent(self, n):
                return ["やせいの ポッポが とびだしてきた!"]

        class R:
            pass
        r = R()
        r.tm, r.dry_run, r.last_gba = NullTelemetry(), True, np.zeros((160, 240, 3), np.uint8)
        r.pos, r.facing, r.balls, r.text = ("MAP_ROUTE1", 5, 6), "DOWN", 3, Text()
        r.cur_op = {"op": "talk", "map": "MAP_ROUTE1"}
        r.last_plan = {"from": ["MAP_ROUTE1", 5, 6], "goal": ["MAP_ROUTE1", 5, 9], "found": True, "n_steps": 3}
        r.tm.battle(choice="MOVE_EMBER")

        class Pad:
            def status(self, query=False):
                return {"port": "DRY", "query": query}
        d = dump.dump_stop(r, "試験の停止", log=lambda m: None, pad=Pad())
        self.assertIsNotNone(d)
        info = json.loads((d / "info.json").read_text(encoding="utf-8"))
        self.assertEqual(info["reason"], "試験の停止")
        self.assertEqual(info["runner"]["cur_op"]["op"], "talk")
        self.assertEqual(info["m5stack"]["query"], False)
        self.assertEqual(info["battle_decisions"][0]["choice"], "MOVE_EMBER")
        h = (d / "handoff.md").read_text(encoding="utf-8")
        self.assertIn("試験の停止", h)
        self.assertIn("replay_dump.py", h)


class TestDoubleBattle(unittest.TestCase):
    """ダブルバトル（controller/double.py）: 対象を選ぶキー（pokefirered HandleInputChooseTarget）と場の読み取り"""

    def fld(self, oL=True, oR=True, mL=True, mR=True):
        return {"opp": {"L": {"present": oL, "hp": 1.0}, "R": {"present": oR, "hp": 1.0}},
                "me": {"L": {"present": mL, "hp": 1.0}, "R": {"present": mR, "hp": 1.0}}}

    def test_target_presses(self):
        from controller.double import target_presses
        f = self.fld()
        self.assertEqual(target_presses(None, f, "L", "MOVE_PSYBEAM", "L"), ["A"])          # 初めは相手の左
        self.assertEqual(target_presses(None, f, "L", "MOVE_PSYBEAM", "R"), ["LEFT", "A"])  # 左 1 回で相手の右
        self.assertEqual(target_presses(None, f, "R", "MOVE_KNOCK_OFF", "ally"), ["RIGHT", "A"])
        self.assertEqual(target_presses(None, f, "L", "MOVE_GROWL", "L"), [])               # 相手 2 匹の技は選ばない
        self.assertEqual(target_presses(None, f, "L", "MOVE_RECYCLE", None), [])            # 自分の技
        # 相手の左がいない: 初めから相手の右
        self.assertEqual(target_presses(None, self.fld(oL=False), "L", "MOVE_PSYBEAM", "R"), ["A"])
        # 自分以外に生きているのが 1 匹だけ: 対象を選ぶ画面は出ない
        self.assertEqual(target_presses(None, self.fld(oL=False, mR=False), "L", "MOVE_PSYBEAM", "R"), [])

    def test_double_field_image(self):
        import cv2
        from recognition import battle as rb
        p = ROOT / "logs" / "stops" / "20261210_050058" / "gba.png"
        if not p.exists():
            self.skipTest("実機の画像が無い")
        g = cv2.imread(str(p))
        f = rb.double_field(g)
        self.assertIsNotNone(f)
        self.assertTrue(all(f[s][q]["present"] for s in ("opp", "me") for q in ("L", "R")))
        self.assertEqual(rb.double_opp_name(g, "L")["species"], "SPECIES_RAPIDASH")
        self.assertEqual(rb.double_opp_name(g, "R")["species"], "SPECIES_NINETALES")

    def test_party_layout_single(self):
        import cv2
        from recognition import menus
        p = ROOT / "logs" / "party_sel1.png"
        if not p.exists():
            self.skipTest("実機の画像が無い")
        ps = menus.party_screen(cv2.imread(str(p)))
        self.assertEqual(ps["layout"], "single")
        self.assertEqual(ps["selected"], 1)
