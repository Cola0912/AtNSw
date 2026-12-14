"""フィールドの1手ずつのシミュレーション＋イベントスクリプトの簡易実行。

目的: 入力列（方向キー・Aボタン）を与えたとき、プレイヤーの位置・向き・ゲーム進行状態（フラグ/VAR）がどう変わるかを、
pokefirered の仕様に沿って追う。経路探索用の Planner.neighbors を1マス移動の判定に使い回す。

根拠（pokefirered）
- 座標イベント: 到着したマスで x,y 一致かつ（高さ一致 or イベント側0）で VAR==値 なら起動（GetCoordEventScriptAtPosition）
- BGイベント: 正面マスで同じ高さ条件、向き条件 BG_EVENT_PLAYER_FACING_*（GetInteractedBackgroundEventScript）
- 話しかけ: 正面のオブジェクト → 正面がカウンター(MB_COUNTER)ならその先のオブジェクト → BGイベント の順
- 看板への歩き込み: 上下方向を押し続けて正面が MB_SIGNPOST（スクリプト付き）/ ポケセン・ショップ看板(北向き)なら起動
  （TrySetUpWalkIntoSignpostScript）
- マップ進入: ワープ時 ON_TRANSITION → ON_LOAD → ON_WARP_INTO_MAP_TABLE → ON_FRAME_TABLE、接続移動時 ON_TRANSITION → ON_FRAME_TABLE。
  FLAG_TEMP_* / VAR_TEMP_* は進入時に0（ClearTempFieldEventData）
- スクリプトの applymovement は衝突判定なしで動く。walk_* / slide_* / jump_* は1マス、jump_2_* は2マス、in_place / face_* は向きのみ
- 条件分岐の値が分からない（はい/いいえ、手持ち確認の special 等）ときは推測せず、そこで実行を止めて「不確定」を返す
"""
import os
import copy
import re
import sqlite3

from common.paths import DB_PATH
from navigation.gamestate import GameState
from navigation.pathfind import Planner, Options, State, update_elevation, elevations_compatible
from navigation.world import DIRS, DIR_SOUTH, DIR_NORTH, DIR_WEST, DIR_EAST, DIR_NAME
from parsers.constants import load_constants
from parsers.scripts import parse_scripts

DIR_BY_NAME = {"UP": DIR_NORTH, "DOWN": DIR_SOUTH, "LEFT": DIR_WEST, "RIGHT": DIR_EAST}
MOVE_DIR = {"up": DIR_NORTH, "down": DIR_SOUTH, "left": DIR_WEST, "right": DIR_EAST}
OPPOSITE = {DIR_NORTH: DIR_SOUTH, DIR_SOUTH: DIR_NORTH, DIR_WEST: DIR_EAST, DIR_EAST: DIR_WEST}
ASM_CONSTS = {"YES": 1, "NO": 0}   # asm/macros/event.inc
STEP1_RE = re.compile(r"^(?:walk|walk_slow|walk_slower|walk_slowest|walk_fast|walk_faster|walk_fastest|player_run|run|"
                      r"slide|ride_water_current|jump)_(up|down|left|right)$")
STEP2_RE = re.compile(r"^jump_2_(up|down|left|right)$")
TURN_RE = re.compile(r"^(?:face|walk_in_place\w*|jump_in_place|jump_in_place_\w+)_(up|down|left|right)$")
QUERY_CMDS = {"checkitem", "checkmoney", "checkcoins", "checkpcitem", "checkdecor", "checkdecorspace", "checkpartymove",
              "getpartysize", "checkobjectat", "checkplayerjump", "getpricereduction", "checkcoinspace",
              "checkmonmodernfatefulencounter", "checkfieldmove", "random"}
YESNO_TYPES = {"MSGBOX_YESNO"}



# src/seagallop.c sSeag（SEAGALLOP_* → 着く所）
SEAGALLOP_DEST = {0: ("MAP_VERMILION_CITY", 0x17, 0x20), 1: ("MAP_ONE_ISLAND_HARBOR", 8, 5),
                  2: ("MAP_TWO_ISLAND_HARBOR", 8, 5), 3: ("MAP_THREE_ISLAND_HARBOR", 8, 5),
                  4: ("MAP_FOUR_ISLAND_HARBOR", 8, 5), 5: ("MAP_FIVE_ISLAND_HARBOR", 8, 5),
                  6: ("MAP_SIX_ISLAND_HARBOR", 8, 5), 7: ("MAP_SEVEN_ISLAND_HARBOR", 8, 5),
                  8: ("MAP_CINNABAR_ISLAND", 0x15, 7), 9: ("MAP_NAVEL_ROCK_HARBOR", 8, 5),
                  10: ("MAP_BIRTH_ISLAND_HARBOR", 8, 5)}

class Unknown(Exception):
    pass


class _End(Exception):
    pass


class SimPlanner(Planner):
    """オブジェクト位置は Sim の動的状態を使い、座標イベントは Sim 側で到着後に判定する"""
    def __init__(self, sim, **kw):
        super().__init__(sim.w, **kw)
        self.sim = sim

    def objects(self, mid):
        return self.sim.objects_at(mid)

    def extra_cost(self, mid):
        m = self.w.maps[mid]
        import numpy as np
        return np.zeros((m.height, m.width), np.float32)

    def _coord_triggers(self, mid, x, y):
        return False


class Sim:
    def __init__(self, world, labels=None, consts=None, gs=None, assume_bag_space=True, yesno=None, yesno_default=None,
                 db_path=DB_PATH):
        self.w = world
        self.labels = labels if labels is not None else parse_scripts()
        self.consts = consts if consts is not None else load_constants()
        self.consts.update(ASM_CONSTS)
        self.gs = gs or GameState.new_game(db_path)
        self.assume_bag_space = assume_bag_space
        self.choices = []                       # はい/いいえ 以外の選択肢の答え（項目番号。船の行き先など）
        self.yesno = list(yesno or [])          # はい/いいえ の答え（指定がなければ yesno_default、それも無ければ不確定）
        self.yesno_default = yesno_default      # 1=はい（Aで決定・カーソル初期位置）/ 0=いいえ / None=不確定
        self.state = None
        self.facing = DIR_SOUTH
        self.perm_pos = {}       # (map, npc_index) -> (x, y)   setobjectxyperm
        self.dyn_pos = {}        # 現在マップ npc_index -> (x, y)
        self.dyn_hidden, self.dyn_shown = set(), set()
        self.metatile_coll = {}  # 現在マップ (x, y) -> collision
        self.dynamic_warp = None
        self.log = []            # 起きたこと
        self.assumptions = []
        self.unknown_cmds = {}
        self.uncertain = []      # 不確定になった理由
        con = sqlite3.connect(db_path)
        con.row_factory = sqlite3.Row
        self.map_dir = {r["map_id"]: r["name_en"] for r in con.execute("SELECT map_id, name_en FROM maps")}
        self.bg = {}
        for r in con.execute("SELECT * FROM events WHERE kind='bg_events'"):
            self.bg.setdefault((r["map_id"], r["x"], r["y"]), []).append(dict(r))
        self.hidden = {(r["map_id"], r["x"], r["y"]): dict(r) for r in con.execute("SELECT * FROM hidden_items")}
        con.close()
        self.planner = SimPlanner(self, opts=Options(npc_policy="state", game_state=self.gs, ignore_trainers=True))
        self.mb = {k: v for k, v in self.w.bvals.items()}

    # ---------- 状態 ----------
    def clone(self):
        s = copy.copy(self)
        s.gs = copy.deepcopy(self.gs)
        for k in ("perm_pos", "dyn_pos", "metatile_coll"):
            setattr(s, k, dict(getattr(self, k)))
        s.dyn_hidden, s.dyn_shown = set(self.dyn_hidden), set(self.dyn_shown)
        s.log, s.assumptions, s.uncertain = [], [], []
        s.unknown_cmds = {}
        s.planner = SimPlanner(s, opts=Options(npc_policy="state", game_state=s.gs, ignore_trainers=True))
        return s

    def npc(self, mid, idx):
        for n in self.w.maps[mid].npcs:
            if n["npc_index"] == idx:
                return n
        return None

    def npc_pos(self, mid, n):
        if self.state and mid == self.state.map_id and n["npc_index"] in self.dyn_pos:
            return self.dyn_pos[n["npc_index"]]
        return self.perm_pos.get((mid, n["npc_index"]), (n["x"], n["y"]))

    def npc_visible(self, mid, n):
        cur = self.state and mid == self.state.map_id
        if cur and n["npc_index"] in self.dyn_hidden:
            return False
        if cur and n["npc_index"] in self.dyn_shown:
            return True
        return self.gs.npc_visible(n["flag"])

    def objects_at(self, mid):
        out = {}
        for n in self.w.maps[mid].npcs:
            if self.npc_visible(mid, n):
                out[self.npc_pos(mid, n)] = n
        return out

    def resolve_local(self, lid, mid=None):
        """LOCALID名 / 数値 / VAR_LAST_TALKED → npc_index（プレイヤーは 'player'）"""
        mid = mid or self.state.map_id
        if lid in ("LOCALID_PLAYER", "OBJ_EVENT_ID_PLAYER") or self.consts.get(lid) == 255:
            return "player"
        if lid == "VAR_LAST_TALKED":
            return self.last_talked
        for n in self.w.maps[mid].npcs:
            if n["local_id"] == lid:
                return n["npc_index"]
        v = self._int(lid)
        if v is not None:
            return "player" if v == 255 else v - 1
        return None

    def _int(self, s):
        try:
            return int(s, 0)
        except (TypeError, ValueError):
            v = self.consts.get(s)
            return v if isinstance(v, int) else None

    # ---------- マップ進入 ----------
    def enter_map(self, st: State, via="warp"):
        self.state = st
        self.gs.flags = {f for f in self.gs.flags if not f.startswith("FLAG_TEMP_") and f != "FLAG_SYS_USE_STRENGTH"}
        for k in [k for k in self.consts if k.startswith("VAR_TEMP_") and re.fullmatch(r"VAR_TEMP_[0-9A-F]", k)]:
            self.gs.vars[k] = 0
            self.gs.unknown_vars.discard(k)
        # オブジェクトのテンプレートはマップ読み込みのたびにヘッダから読み直される（LoadObjEventTemplatesFromHeader）
        # ため、setobjectxyperm の効果はそのマップにいる間だけ
        self.perm_pos = {}
        self.dyn_pos, self.dyn_hidden, self.dyn_shown, self.metatile_coll = {}, set(), set(), {}
        self.log.append({"ev": "enter", "map": st.map_id, "x": st.x, "y": st.y, "via": via})
        # 接続を渡ったときも LoadMapFromCameraTransition → InitMap が MAP_SCRIPT_ON_LOAD を流す（fieldmap.c）。
        # 前は接続のときに流さず、5 の島の草原へ戻ると倉庫の扉が閉じたままになった（2026-12-13）
        types = ["MAP_SCRIPT_ON_TRANSITION", "MAP_SCRIPT_ON_LOAD"] + (["MAP_SCRIPT_ON_WARP_INTO_MAP_TABLE"]
                                                                     if via == "warp" else [])
        for t in types:
            self.run_map_script(t)
        for _ in range(4):
            if not self.run_map_script("MAP_SCRIPT_ON_FRAME_TABLE"):
                break

    def map_scripts(self, mid):
        lab = self.labels.get(f"{self.map_dir.get(mid)}_MapScripts")
        return [(a[0], a[1]) for c, a in (lab["cmds"] if lab else []) if c == "map_script" and len(a) >= 2]

    def run_map_script(self, typ):
        for t, lab in self.map_scripts(self.state.map_id):
            if t != typ:
                continue
            if typ.endswith("_TABLE"):
                tab = self.labels.get(lab)
                for c, a in (tab["cmds"] if tab else []):
                    if c != "map_script_2" or len(a) < 3:
                        continue
                    cur = self.gs.var(a[0])
                    if cur is None:
                        self.uncertain.append(f"{typ} {a[0]} が不明")
                        continue
                    if cur == self._int(a[1]):
                        self.run_script(a[2], kind=typ)
                        return True
                return False
            self.run_script(lab, kind=typ)
        return False

    # ---------- スクリプト実行 ----------
    def val(self, a, local):
        if a in local:
            if local[a] is None:
                raise Unknown(f"{a} が不明")
            return local[a]
        if a.startswith("VAR_"):
            v = self.consts.get(a)
            if isinstance(v, int) and v >= 0x8000:
                raise Unknown(f"特殊VAR {a} が未設定")
            r = self.gs.var(a)
            if r is None:
                raise Unknown(f"{a} が不明")
            return r
        v = self._int(a)
        if v is None and a.startswith("LOCALID_") and self.state:
            for n in self.w.maps[self.state.map_id].npcs:   # map.json の local_id は配列順+1
                if n["local_id"] == a:
                    return n["npc_index"] + 1
        if v is None:
            raise Unknown(f"定数 {a} が解決できない")
        return v

    def setv(self, name, value, local):
        v = self.consts.get(name)
        if isinstance(v, int) and v >= 0x8000:
            local[name] = value
        elif value is None:
            self.gs.vars.pop(name, None)
            self.gs.unknown_vars.add(name)
        else:
            self.gs.vars[name] = value
            self.gs.unknown_vars.discard(name)

    def run_script(self, root, kind="script", last_talked=None, limit=4000):
        """戻り値: {"status": ok/uncertain/missing, "reason", "warp"}"""
        if not root or root in ("0x0", "0") or root not in self.labels:
            return {"status": "missing", "script": root}
        self.last_talked = last_talked
        local = {"VAR_FACING": self.facing, "VAR_LAST_TALKED": (last_talked + 1) if isinstance(last_talked, int) else None,
                 "VAR_RESULT": None}
        rec = {"ev": "script", "kind": kind, "script": root, "status": "ok", "changes": [],
               "start_at": [self.state.map_id, self.state.x, self.state.y, self.facing]}  # 起動した瞬間の位置と向き
        self.log.append(rec)
        self._pending_warp = None
        stack, lab, pc, cmp_ = [], root, 0, None
        steps = 0
        try:
            while True:
                steps += 1
                if steps > limit:
                    raise Unknown("命令数の上限")
                cmds = self.labels[lab]["cmds"]
                if pc >= len(cmds):     # ラベルの終わりは次のラベルへ続く（アセンブリの並び）
                    nxt = self._next_label(lab)
                    if not nxt:
                        break
                    lab, pc = nxt, 0
                    continue
                c, a = cmds[pc]
                pc += 1
                jump = None
                if c == "end":
                    break
                if c == "return":
                    if not stack:
                        break
                    lab, pc = stack.pop()
                    continue
                if c == "goto":
                    jump = ("goto", a[0])
                elif c == "call":
                    jump = ("call", a[0])
                elif c in ("compare", "compare_var_to_value", "compare_var_to_var"):
                    cmp_ = (self.val(a[0], local), self.val(a[1], local))
                elif c == "switch":
                    local["VAR_0x8000"] = self.val(a[0], local)
                elif c == "case":
                    if local.get("VAR_0x8000") is None:
                        raise Unknown("switch の値が不明")
                    if local["VAR_0x8000"] == self.val(a[0], local):
                        jump = ("goto", a[1])
                elif re.fullmatch(r"(goto|call)_if_(eq|ne|lt|ge|le|gt)", c):
                    kindj, op = c.split("_if_")
                    if len(a) >= 3:
                        x, y, dest = self.val(a[0], local), self.val(a[1], local), a[2]
                    else:
                        if cmp_ is None:
                            raise Unknown("比較結果がない")
                        (x, y), dest = cmp_, a[-1]
                    if {"eq": x == y, "ne": x != y, "lt": x < y, "ge": x >= y, "le": x <= y, "gt": x > y}[op]:
                        jump = (kindj, dest)
                elif re.fullmatch(r"(goto|call)_if_(set|unset)", c):
                    kindj, op = c.split("_if_")
                    s = a[0] in self.gs.flags
                    if s == (op == "set"):
                        jump = (kindj, a[1])
                elif re.fullmatch(r"(goto|call)_if_(defeated|not_defeated)", c):
                    kindj, op = c.split("_if_")
                    if len(a) == 1:
                        a = a[0].split()          # 区切りのカンマが抜けた行（RocketHideout_B1F_OnLoad）
                    d = a[0] in self.gs.defeated_trainers
                    if d == (op == "defeated"):
                        jump = (kindj, a[1])
                elif re.fullmatch(r"(goto|call)_if_(questlog|not_questlog)", c):
                    if c.endswith("not_questlog"):      # 回想（クエストログ再生）中ではない
                        jump = (c.split("_if_")[0], a[0])
                elif c in ("setvar", "setorcopyvar"):
                    self.setv(a[0], self.val(a[1], local) if not (c == "setorcopyvar" and a[1].startswith("VAR_"))
                              else self.val(a[1], local), local)
                    rec["changes"].append(f"{a[0]}={a[1]}")
                elif c in ("addvar", "subvar"):
                    cur = self.val(a[0], local)
                    self.setv(a[0], cur + (1 if c == "addvar" else -1) * self.val(a[1], local), local)
                    rec["changes"].append(f"{a[0]}{'+=' if c == 'addvar' else '-='}{a[1]}")
                elif c == "copyvar":
                    try:
                        v = self.val(a[1], local)
                    except Unknown:
                        v = None
                    self.setv(a[0], v, local)
                elif c in ("setflag", "setworldmapflag"):
                    self.gs.flags.add(a[0])
                    rec["changes"].append(f"+{a[0]}")
                elif c == "clearflag":
                    self.gs.flags.discard(a[0])
                    rec["changes"].append(f"-{a[0]}")
                elif c == "checkplayergender":
                    local["VAR_RESULT"] = self.consts.get("MALE", 0)
                elif c == "getplayerxy":
                    self.setv(a[0], self.state.x, local)
                    self.setv(a[1], self.state.y, local)
                elif c == "specialvar" and a[1] == "GetSelectedSeagallopDestination":
                    # 船の行き先の表（script_menu.c DrawSeagallopDestinationMenu / GetSelectedSeagallopDestination）。
                    # 0 ページ: バーミリオン〜4 の島のうち出発地を除く 4 つ・その他・やめる。1 ページ: 5〜7（出発地が 5 以上なら 4〜7 から除く）の 3 つ・その他・やめる
                    start_ = self.val("VAR_0x8004", local)
                    page_ = self.val("VAR_0x8005", local)
                    if page_ == 1:
                        dests_ = [d for d in ((5, 6, 7) if start_ < 5 else (4, 5, 6, 7)) if d != start_][:3]
                    else:
                        dests_ = [d for d in (0, 1, 2, 3, 4) if d != start_][:4]
                    k_ = self.choices.pop(0) if self.choices else None
                    if k_ is None:
                        raise Unknown("船の行き先の選び方が無い")
                    res_ = dests_[k_] if k_ < len(dests_) else (self.consts.get("SEAGALLOP_MORE", 254) if k_ == len(dests_) else 127)
                    self.setv(a[0], res_, local)
                elif c == "specialvar" and a[1] == "GetPokedexCount":
                    # 図鑑の数（src/pokedex.c）: VAR_0x8005 = 見つけた数、VAR_0x8006 = 捕まえた数。仮想ゲームでは
                    # 記録の数（gs.dex_caught）か、無ければカントーを捕まえ終えた数（151）とみなす
                    n_ = getattr(self.gs, "dex_caught", None) or 151
                    local["VAR_0x8005"], local["VAR_0x8006"] = n_, n_
                    self._assume(f"図鑑の数は {n_}")
                    self.setv(a[0], 1, local)
                elif c == "specialvar":
                    self.setv(a[0], self._specialvar(a[1]), local)
                elif c == "checkmoney" and self.assume_bag_space:
                    # 店・サファリの入場料など。仮想ゲームでは足りるとみなす（実機では文と画面で確かめる）
                    local["VAR_RESULT"] = 1
                    self._assume(f"お金が足りる（checkmoney {a[0] if a else ''}）")
                elif c == "getpartysize" and self.assume_bag_space:
                    # 手持ちの数。仮想ゲームでは 6 匹未満（空きがある）とみなす
                    local["VAR_RESULT"] = 1
                    self._assume("手持ちに空きがある（getpartysize）")
                elif c in QUERY_CMDS:
                    local["VAR_RESULT"] = None
                elif c in ("checkitemspace",):
                    if self.assume_bag_space:
                        local["VAR_RESULT"] = 1
                        self._assume("かばんに空きがある（checkitemspace=TRUE）")
                    else:
                        local["VAR_RESULT"] = None
                elif c in ("giveitem", "additem"):
                    local["VAR_RESULT"] = 1 if self.assume_bag_space else None
                    rec["changes"].append(f"item:{a[0]}")
                    if self.assume_bag_space:
                        self._assume("かばんに空きがある（アイテム入手成功）")
                elif c == "giveitem_msg":
                    rec["changes"].append(f"item:{a[1] if len(a) > 1 else a[0]}")
                elif c == "finditem":
                    rec["changes"].append(f"item:{a[0]}")
                    if not self.assume_bag_space:
                        raise Unknown("かばんの空きが不明")
                    self._assume("かばんに空きがある（finditem）")
                    self._remove_object("VAR_LAST_TALKED", None, rec)
                elif c == "givemon":
                    rec["changes"].append(f"mon:{a[0]}")
                elif c in ("yesnobox", "multichoice", "multichoicedefault", "multichoicegrid") or \
                        (c == "msgbox" and len(a) > 1 and a[1] in YESNO_TYPES):
                    yn_menu = c.startswith("multichoice") and len(a) > 2 and a[2] == "MULTICHOICE_YES_NO"
                    if (c in ("yesnobox", "msgbox") or yn_menu) and (self.yesno or self.yesno_default is not None):
                        text = a[0] if c == "msgbox" and a else ""
                        if "nickname" in text.lower():
                            ans = 0   # ニックネームは付けない（遊び方の方針）。分岐は名前入力だけで、フラグは変わらない
                        else:
                            ans = self.yesno.pop(0) if self.yesno else self.yesno_default
                        # yesnobox / MSGBOX_YESNO は YES=1。multichoice の MULTICHOICE_YES_NO は項目番号（はい=0）
                        local["VAR_RESULT"] = (0 if ans else 1) if yn_menu else ans
                        rec["changes"].append(f"answer={ans}" + (f"@{text}" if text else ""))
                        if not self.yesno:
                            self._assume(f"はい/いいえ は {'はい' if ans else 'いいえ'} と答える（既定値）")
                    elif c.startswith("multichoice") and self.choices:
                        local["VAR_RESULT"] = self.choices.pop(0)
                        rec["changes"].append(f"choice={local['VAR_RESULT']}@{a[2] if len(a) > 2 else ''}")
                    else:
                        local["VAR_RESULT"] = None
                elif c.startswith("trainerbattle"):
                    r = self._trainerbattle(c, a, rec)
                    if r == "end":
                        break
                    if r:
                        jump = ("goto", r)
                elif c in ("removeobject", "hideobjectat"):
                    self._remove_object(a[0], a[1] if len(a) > 1 else None, rec, flag=(c == "removeobject"))
                elif c in ("addobject", "showobjectat"):
                    idx = self.resolve_local(a[0])
                    if isinstance(idx, int):
                        self.dyn_hidden.discard(idx)
                        self.dyn_shown.add(idx)
                elif c == "setobjectxyperm":
                    idx = self.resolve_local(a[0])
                    if isinstance(idx, int):
                        self.perm_pos[(self.state.map_id, idx)] = (self.val(a[1], local), self.val(a[2], local))
                elif c == "setobjectxy":
                    idx = self.resolve_local(a[0])
                    xy = (self.val(a[1], local), self.val(a[2], local))
                    if idx == "player":
                        self._set_player(*xy)
                    elif isinstance(idx, int):
                        self.dyn_pos[idx] = xy
                elif c == "copyobjectxytoperm":
                    idx = self.resolve_local(a[0])
                    if isinstance(idx, int):
                        n = self.npc(self.state.map_id, idx)
                        if n:
                            self.perm_pos[(self.state.map_id, idx)] = self.npc_pos(self.state.map_id, n)
                elif c == "applymovement":
                    self._applymovement(a[0], a[1], a[2] if len(a) > 2 else None, rec)
                elif c == "turnobject":
                    if self.resolve_local(a[0]) == "player":
                        self.facing = self.val(a[1], local)
                elif c in ("warp", "warpsilent", "warpdoor", "warphole", "warpteleport", "warpspinenter",
                           "warp_with_fade", "warpmossdeepgym", "warpsootopolislegend"):
                    self._pending_warp = (c, a)
                elif c == "setdynamicwarp":
                    self.dynamic_warp = a
                elif c == "setmetatile":
                    from navigation.closures import door_coll
                    self.metatile_coll[(self.val(a[0], local), self.val(a[1], local))] = \
                        1 if door_coll(a[2], self._int(a[3])) else 0
                elif c in ("special", "callnative", "callstd", "msgbox", "message", "lock", "lockall", "release",
                           "releaseall", "faceplayer", "waitmovement", "waitmessage", "closemessage", "delay",
                           "playse", "waitse", "playbgm", "fadedefaultbgm", "textcolor", "famechecker", "waitstate",
                           "fadescreen", "playfanfare", "waitfanfare", "playmoncry", "waitmoncry", "setobjectmovementtype",
                           "setrespawn", "waitbuttonpress", "savebgm", "pokemart", "bufferspeciesname",
                           "bufferitemname", "bufferstdstring", "buffernumberstring", "showmonpic", "hidemonpic",
                           "delay_16", "delay_8", "delay_4", "setfieldeffectargument", "dofieldeffect",
                           "waitfieldeffect", "opendoor", "closedoor", "waitdooranim", "setwildbattle",
                           "dowildbattle", "showmoneybox", "hidemoneybox", "updatemoneybox", "removemoney",
                           "addmoney", "removeitem", "fadeoutbgm", "fadeinbgm", "playmoncry", "getspeciesname",
                           "settrainerflag", "cleartrainerflag", "setrespawn", "incrementgamestat", "msgreceiveditem",
                           "map_script", "map_script_2", "step_end", "nop", "nop1", "goto_if_unset",
                           "braillemessage", "braillemessage_wait", "getbraillestringwidth", "signmsg", "normalmsg",
                           "loadword", "setmonmove"):
                    if c in ("settrainerflag",):
                        self.gs.defeated_trainers.add(a[0])
                    elif c == "cleartrainerflag":
                        self.gs.defeated_trainers.discard(a[0])
                    elif c == "special" and a:
                        rec.setdefault("specials", []).append(a[0])
                        if a[0] == "SetHiddenItemFlag" and isinstance(local.get("VAR_0x8004"), int):
                            # VAR_0x8004 の番号のフラグを立てる（シルフの扉 FLAG_SILPH_*_DOOR_* など）
                            num = local["VAR_0x8004"]
                            fname = next((k for k, v in self.consts.items() if k.startswith("FLAG_") and v == num), None)
                            if fname:
                                self.gs.flags.add(fname)
                        if a[0] == "EnableNationalPokedex":
                            self.gs.flags.add("FLAG_SYS_NATIONAL_DEX")
                        if a[0] == "DoSeagallopFerryScene":
                            # 船（src/seagallop.c sSeag）: VAR_0x8006 の行き先の港へ移る
                            dest = self.val("VAR_0x8006", local)
                            to = SEAGALLOP_DEST.get(dest)
                            if to is None:
                                raise Unknown(f"船の行き先 {dest} が不明")
                            self._pending_warp = ("warp", [to[0], "255", str(to[1]), str(to[2])])
                        if a[0] == "StartMarowakBattle":
                            # シルフスコープを持っていれば正体が分かり、倒すと VAR_RESULT = FALSE（CB2_EndMarowakBattle）
                            self._assume("ポケモンタワーのガラガラの幽霊に勝つ")
                            self.setv("VAR_RESULT", 0, local)
                else:
                    self.unknown_cmds[c] = self.unknown_cmds.get(c, 0) + 1
                if jump:
                    if jump[1] not in self.labels:
                        raise Unknown(f"ラベル {jump[1]} がない")
                    if jump[0] == "call":
                        stack.append((lab, pc))
                    lab, pc = jump[1], 0
        except Unknown as e:
            rec["status"] = "uncertain"
            rec["reason"] = str(e)
            rec["at"] = f"{lab}#{pc}"
            self.uncertain.append(f"{root}: {e}")
        if self._pending_warp:
            rec["warp"] = self._do_script_warp(*self._pending_warp)
        return rec

    def _next_label(self, lab):
        d = self.labels[lab]
        nxt = d.get("next")
        return nxt if nxt in self.labels else None

    def _assume(self, s):
        if s not in self.assumptions:
            self.assumptions.append(s)

    def _specialvar(self, func):
        """結果が場面から決まる special だけ値を返す（src/ の実装で確認したもの）。それ以外は不明"""
        if func == "GetPlayerFacingDirection":
            return self.facing
        if func == "IsPlayerNotInTrainerTowerLobby":     # gMapHeader が MAP_TRAINER_TOWER_LOBBY でなければ TRUE
            return 0 if self.state.map_id == "MAP_TRAINER_TOWER_LOBBY" else 1
        if func == "IsNationalPokedexEnabled":           # 全国図鑑（src/pokedex.c）。旗で持つ
            return 1 if "FLAG_SYS_NATIONAL_DEX" in self.gs.flags else 0
        if func == "BufferUnionRoomPlayerName":          # ワイヤレス通信の相手がいなければ 0
            self._assume("ワイヤレス通信の相手はいない")
            return 0
        return None

    def _trainerbattle(self, c, a, rec):
        tr = a[0]
        if c == "trainerbattle":   # 生の形式: type, trainer, ...
            tr = a[1] if len(a) > 1 else a[0]
        defeated = tr in self.gs.defeated_trainers
        if c in ("trainerbattle_no_intro", "trainerbattle_earlyrival"):
            self.gs.defeated_trainers.add(tr)
            rec["changes"].append(f"battle:{tr}")
            self._assume("スクリプト内のトレーナー戦は終了して続行する")
            return None
        if defeated:
            return None             # 倒した後の会話へ続く
        self.gs.defeated_trainers.add(tr)
        rec["changes"].append(f"battle:{tr}")
        self._assume("話しかけ・視線によるトレーナー戦は勝つ")
        ev = None
        if c == "trainerbattle_single" and len(a) >= 4:
            ev = a[3]
        elif c == "trainerbattle_double" and len(a) >= 5:
            ev = a[4]
        return ev if ev and ev in self.labels else "end"

    def _remove_object(self, lid, mapname, rec, flag=True):
        mid = mapname if mapname and mapname.startswith("MAP_") else self.state.map_id
        idx = self.resolve_local(lid, mid) if mid in self.w.maps else None
        if not isinstance(idx, int):
            self.uncertain.append(f"removeobject {lid} の対象が不明")
            return
        n = self.npc(mid, idx)
        if n is None:
            return
        if flag and n["flag"] not in (None, "", "0"):
            self.gs.flags.add(n["flag"])
            rec["changes"].append(f"+{n['flag']}(removeobject)")
        if mid == self.state.map_id:
            self.dyn_hidden.add(idx)
            self.dyn_shown.discard(idx)

    def _set_player(self, x, y):
        m = self.w.maps[self.state.map_id]
        if m.inside(x, y):
            e = update_elevation(self.state.elev, int(m.elevation[self.state.y, self.state.x]), int(m.elevation[y, x]))
            self.state = State(self.state.map_id, x, y, e, self.state.surf)

    def _applymovement(self, lid, mov, mapname, rec):
        idx = self.resolve_local(lid)
        lab = self.labels.get(mov)
        if lab is None:
            raise Unknown(f"移動 {mov} がない")
        if idx == "player":
            x, y = self.state.x, self.state.y
        elif isinstance(idx, int):
            n = self.npc(self.state.map_id, idx)
            if n is None:
                return
            x, y = self.npc_pos(self.state.map_id, n)
        else:
            self.uncertain.append(f"applymovement {lid} の対象が不明")
            return
        for c, _ in lab["cmds"]:
            if c == "step_end":
                break
            m1, m2, mt = STEP1_RE.match(c), STEP2_RE.match(c), TURN_RE.match(c)
            if m2 or m1:
                d = MOVE_DIR[(m2 or m1).group(1)]
                k = 2 if m2 else 1
                dx, dy = DIRS[d]
                x, y = x + dx * k, y + dy * k
                if idx == "player":
                    self.facing = d
            elif mt:
                if idx == "player":
                    self.facing = MOVE_DIR[mt.group(1)]
            elif re.search(r"_(up|down|left|right)$", c) and not c.startswith(("lock", "unlock")):
                raise Unknown(f"移動命令 {c} は未対応")
        if idx == "player":
            self._set_player(x, y)
            rec["changes"].append(f"player→({x},{y})")
        else:
            self.dyn_pos[idx] = (x, y)

    def _do_script_warp(self, c, a):
        mid = a[0]
        if mid not in self.w.maps:
            self.uncertain.append(f"{c} 先 {mid} が不明")
            return None
        dm = self.w.maps[mid]
        args = a[1:]
        if len(args) >= 3:
            x, y = self._int(args[1]), self._int(args[2])
            if x is None or x < 0:
                args = args[:1]
        if len(args) == 2:
            x, y = self._int(args[0]), self._int(args[1])
        elif len(args) == 1:
            wid = self._int(args[0])
            ws = sorted((w for lst in dm.warps.values() for w in lst), key=lambda w: w["warp_id"])
            cand = [w for w in ws if w["warp_id"] == wid]
            if not cand:
                self.uncertain.append(f"{c} {mid} warp{wid} の座標が不明")
                return None
            x, y = cand[0]["x"], cand[0]["y"]
        elif len(args) == 0:
            self.uncertain.append(f"{c} {mid} 座標指定なし")
            return None
        arr = self.planner._arrive({"dest_map": mid, "dest_x": x, "dest_y": y, "resolved": 1})
        if not arr:
            return None
        st, note = arr
        self.enter_map(st, via="warp")
        return {"map": mid, "x": st.x, "y": st.y, "note": note}

    # ---------- 入力 ----------
    def front(self):
        m = self.w.maps[self.state.map_id]
        t = self.planner._target(m, self.state.x, self.state.y, self.facing)
        return t

    def walk(self, d):
        """方向 d に1マス進もうとする。戻り値 (結果, 情報)。結果: moved / bump / warp / event / sign / trainer / ledge"""
        self.facing = d
        st = self.state
        m = self.w.maps[st.map_id]
        # 看板への歩き込み（上下のみ）
        if d in (DIR_NORTH, DIR_SOUTH):
            t = self.front()
            if t:
                tm, tx, ty, _ = t
                tb = int(tm.behavior[ty, tx])
                bn = self.w.bname.get(tb, "")
                script = None
                if bn in ("MB_POKEMON_CENTER_SIGN", "MB_POKEMART_SIGN") and d == DIR_NORTH:
                    script = "EventScript_PokecenterSign" if "CENTER" in bn else "EventScript_PokemartSign"
                elif bn in ("MB_INDIGO_PLATEAU_SIGN_1", "MB_INDIGO_PLATEAU_SIGN_2"):
                    script = "EventScript_Indigo_UltimateGoal" if bn.endswith("1") else "EventScript_Indigo_HighestAuthority"
                elif bn == "MB_SIGNPOST":
                    ev = self._bg_at(tm.map_id, tx, ty, self._front_elev())
                    script = ev["script"] if ev and ev["type"] == "sign" else None
                if script:
                    r = self.run_script(script, kind="walk_into_sign")
                    return "sign", r
        # 台本の setmetatile で通れるようになったマス（クチバジムの扉など）は、地図の衝突が 1 でも通す
        self.planner.opts.open_tiles = {(st.map_id, x, y) for (x, y), v in self.metatile_coll.items() if not v}
        step = None
        for ns, s in self.planner.neighbors(st):
            if s.direction == DIR_NAME[d]:
                step = s
                break
        # 矢印・階段のワープは今いるマスで方向を押すと起きる（正面のマスの衝突は関係ない。ゲームコーナーの隠し階段）
        here_warp = step is not None and step.action in ("warp_arrow", "warp_stair")
        if not here_warp and self.metatile_coll:
            t = self.front()
            if t and t[0].map_id == st.map_id and self.metatile_coll.get((t[1], t[2])):
                return "bump", None
        if step is None:
            if "FLAG_SYS_USE_STRENGTH" in self.gs.flags:
                r = self._push_boulder(d)
                if r:
                    return r
            return "bump", None
        if step.action.startswith("warp"):
            self.log.append({"ev": step.action, "from": [st.map_id, st.x, st.y], "note": step.note})
            self.enter_map(step.state, via="warp")
            return "warp", step
        crossed = step.action == "connection"
        self.state = step.state
        if crossed:
            self.enter_map(step.state, via="connection")
        r = self._after_step()
        if r:
            return r
        return ("ledge" if step.action == "ledge" else "moved"), step

    def turn(self, d):
        self.facing = d

    def _push_boulder(self, d):
        """かいりきの岩を押す（field_player_avatar.c TryPushBoulder）。押せたら ("pushed", 情報)、押せなければ None。
        岩が床のスイッチに乗れば座標イベントの台本、穴に入れば消して下の階の岩を出す"""
        from navigation.sokoban import _enter_ok, MB_FALL_WARP, MB_STRENGTH_BUTTON
        st = self.state
        m = self.w.maps[st.map_id]
        dx, dy = DIRS[d]
        tx, ty = st.x + dx, st.y + dy
        objs = self.objects_at(st.map_id)
        n = objs.get((tx, ty))
        if not n or "PUSHABLE_BOULDER" not in (n.get("graphics_id") or ""):
            return None
        bx, by = tx + dx, ty + dy
        blocked = {(x, y) for y in range(m.height) for x in range(m.width) if m.collision[y, x]}
        for (x, y), v in self.metatile_coll.items():
            (blocked.add if v else blocked.discard)((x, y))
        k = {DIR_NORTH: "U", DIR_SOUTH: "D", DIR_WEST: "L", DIR_EAST: "R"}[d]
        if (bx, by) in objs or not _enter_ok(m, blocked, int(m.elevation[ty, tx]), tx, ty, bx, by, k, fall_ok=True):
            return None
        idx = n["npc_index"]
        self.dyn_pos[idx] = (bx, by)
        info = {"boulder": idx, "to": [bx, by]}
        b = int(m.behavior[by, bx])
        if b == MB_FALL_WARP:
            # 消える（removeobject と同じく自分の旗を立てる）。下の階の岩の旗（trainer_type 欄）を下ろす
            self.dyn_hidden.add(idx)
            if n.get("flag") and n["flag"] != "0":
                self.gs.flags.add(n["flag"])
            reveal = n.get("trainer_type") or ""
            if reveal.startswith("FLAG_"):
                self.gs.flags.discard(reveal)
            info["fell"] = True
        elif b == MB_STRENGTH_BUTTON:
            for ev in self.w.coord_events.get((st.map_id, bx, by), []):
                info["switch"] = self.run_script(ev["script"], kind="boulder_switch")
        self.log.append({"ev": "boulder", "map": st.map_id, **info})
        return "pushed", info

    def _after_step(self):
        st = self.state
        for ev in self.w.coord_events.get((st.map_id, st.x, st.y), []):
            if ev["type"] != "trigger" or not (ev["elevation"] == st.elev or ev["elevation"] == 0):
                continue
            cur = self.gs.var(ev["var"]) if ev["var"] else None
            want = self._int(ev["var_value"])
            if cur is None or want is None:
                self.uncertain.append(f"座標イベント {ev['script']} の {ev['var']} が不明")
                continue
            if cur == want:
                r = self.run_script(ev["script"], kind="coord_event")
                return "event", r
        # トレーナーの視線
        m = self.w.maps[st.map_id]
        vec = {"up": DIR_NORTH, "down": DIR_SOUTH, "left": DIR_WEST, "right": DIR_EAST}
        objs = self.objects_at(st.map_id)
        for t in m.trainers:
            n = self.npc(st.map_id, t["npc_index"])
            if not n or not t["sight_range"] or not self.npc_visible(st.map_id, n):
                continue
            tids = n.get("trainer_ids") or []
            if not tids or set(tids) <= self.gs.defeated_trainers:
                continue
            tx, ty = self.npc_pos(st.map_id, n)
            dirs = self._sight_dirs(t, n)
            if len(dirs) > 1:
                self._assume("向きが変わるトレーナーは、取り得るどの向きでも見つかるとみなす")
            for d in dirs:
                dx, dy = DIRS[d]
                for i in range(1, t["sight_range"] + 1):
                    x, y = tx + dx * i, ty + dy * i
                    if (x, y) == (st.x, st.y):
                        if not elevations_compatible(st.elev, n["elevation"] or 0):
                            break
                        self.dyn_pos[n["npc_index"]] = (st.x - dx, st.y - dy)
                        self.facing = OPPOSITE[d]
                        r = self.run_script(n["script"], kind="trainer_sight", last_talked=n["npc_index"])
                        r["trainer"] = tids
                        return "trainer", r
                    if not m.inside(x, y) or m.collision[y, x] != 0 or (x, y) in objs:
                        break
        return None

    @staticmethod
    def _sight_dirs(t, n):
        """視線の向き。MOVEMENT_TYPE 名に含まれる方向（FACE_UP_AND_LEFT → 上・左）。方向が無い型（LOOK_AROUND 等）は4方向"""
        vec = {"up": DIR_NORTH, "down": DIR_SOUTH, "left": DIR_WEST, "right": DIR_EAST}
        if t["facing"] in vec:
            return [vec[t["facing"]]]
        mt = (n.get("movement_type") or "").upper()
        ds = [vec[w.lower()] for w in re.findall(r"(UP|DOWN|LEFT|RIGHT)", mt.replace("MOVEMENT_TYPE_", ""))]
        return sorted(set(ds)) or list(vec.values())

    def _front_elev(self):
        st = self.state
        m = self.w.maps[st.map_id]
        return 0 if int(m.elevation[st.y, st.x]) == 0 else st.elev

    def _bg_at(self, mid, x, y, elev):
        for e in self.bg.get((mid, x, y), []):
            if e["elevation"] == elev or e["elevation"] == 0:
                return e
        return None

    def press_a(self):
        """正面に話しかける。戻り値 (種類, 情報)"""
        t = self.front()
        if not t:
            return "nothing", None
        tm, tx, ty, _ = t
        objs = self.objects_at(tm.map_id)
        st = self.state
        n = objs.get((tx, ty))
        tb = int(tm.behavior[ty, tx])
        if n is None and tb == self.mb.get("MB_COUNTER"):
            dx, dy = DIRS[self.facing]
            n = objs.get((tx + dx, ty + dy))
        if n is not None:
            # 人の高さは毎フレーム足元のマスの高さに合わせられる（event_object_movement.c
            # UpdateObjectEventElevationAndPriority → ObjectEventUpdateElevation。高さ 15 のマスでは変わらない）
            nx_, ny_ = self.npc_pos(tm.map_id, n)
            te_ = int(tm.elevation[ny_, nx_]) if tm.inside(nx_, ny_) else 15
            n_elev = (n["elevation"] or 0) if te_ == 15 else te_
        if n is not None and (elevations_compatible(st.elev, n_elev) or tb == self.mb.get("MB_COUNTER")):
            r = self.run_script(n["script"], kind="talk", last_talked=n["npc_index"])
            r["npc"] = [tm.map_id, n["npc_index"], n["local_id"], n["graphics_id"]]
            return "npc", r
        e = self._bg_at(tm.map_id, tx, ty, self._front_elev())
        if e:
            need = {"BG_EVENT_PLAYER_FACING_NORTH": DIR_NORTH, "BG_EVENT_PLAYER_FACING_SOUTH": DIR_SOUTH,
                    "BG_EVENT_PLAYER_FACING_EAST": DIR_EAST, "BG_EVENT_PLAYER_FACING_WEST": DIR_WEST}
            if e["type"] == "hidden_item":
                h = self.hidden.get((tm.map_id, tx, ty))
                if h and h["flag"] and h["flag"] not in self.gs.flags and not h["underfoot"]:
                    self.gs.flags.add(h["flag"])
                    rec = {"ev": "hidden_item", "item": h["item"], "flag": h["flag"], "x": tx, "y": ty}
                    self.log.append(rec)
                    return "hidden_item", rec
            elif need.get(e["player_facing_dir"], self.facing) == self.facing:
                r = self.run_script(e["script"], kind="bg_event")
                r["bg"] = [tm.map_id, e["event_index"], tx, ty]
                return "bg", r
        if not st.surf and "FLAG_BADGE05_GET" in self.gs.flags:
            # 水に向いて A → なみのり（手持ちが覚えているかは仮想ゲームでは分からないので、覚えているとみなす）
            old = self.planner.caps.surf
            self.planner.caps.surf = True
            try:
                step = next((s_ for _, s_ in self.planner.neighbors(st)
                             if s_.direction == DIR_NAME[self.facing] and s_.action == "surf_start"), None)
            finally:
                self.planner.caps.surf = old
            if step is not None:
                self._assume("手持ちのだれかが なみのり を覚えている")
                self.state = step.state
                rec = {"ev": "surf_start", "x": step.state.x, "y": step.state.y}
                self.log.append(rec)
                return "surf", rec
        if st.surf and self.facing == DIR_NORTH and "FLAG_BADGE07_GET" in self.gs.flags:
            # 北の滝に向いて A → たきのぼり（field_control_avatar.c。手持ちが覚えているとみなす）
            old = self.planner.caps.waterfall
            self.planner.caps.waterfall = True
            try:
                step = next((s_ for _, s_ in self.planner.neighbors(st)
                             if s_.direction == DIR_NAME[self.facing] and s_.action == "waterfall"), None)
            finally:
                self.planner.caps.waterfall = old
            if step is not None:
                self._assume("手持ちのだれかが たきのぼり を覚えている")
                self.state = step.state
                rec = {"ev": "waterfall", "x": step.state.x, "y": step.state.y}
                self.log.append(rec)
                return "surf", rec
        bn = self.w.bname.get(tb, str(tb))
        if bn not in ("MB_NORMAL",):
            rec = {"ev": "metatile", "behavior": bn, "x": tx, "y": ty}
            self.log.append(rec)
            return "metatile", rec
        return "nothing", None
