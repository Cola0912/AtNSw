"""経路探索（マップ内 A* とマップ間の階層探索）。
移動判定は pokefirered のソースに合わせている:
- GetCollisionAtCoords（src/event_object_movement.c）:
  範囲外 → 衝突ビット≠0 / 方向ブロック → 高さ不一致 → オブジェクト
- 方向ブロック: 今いるマスに gOppositeDirectionBlockedMetatileFuncs、進入先に gDirectionBlockedMetatileFuncs
- 高さ: IsElevationMismatchAt / ObjectEventUpdateElevation
- 段差: 進入先が IsJump<方向> なら2マス先へ（CheckForObjectEventCollision では衝突結果より先に判定）
- 波乗り開始: IsPlayerFacingSurfableFishableWater（高さ不一致・自分の高さ3・地形WATER）
- 波乗り終了: CanStopSurfing（高さ不一致・進入先の高さ3・オブジェクト無し）
- ワープ（src/field_control_avatar.c）:
  踏む型 = IsWarpMetatileBehavior かつワープイベント / 矢印型 = 矢印の方向を押す /
  階段型 = 左系は西、右系は東を押す / 扉 = 北向きで正面が MB_WARP_DOOR かつワープイベント
- ワープ到着（src/overworld.c, src/field_fadetransition.c）:
  高さは0で初期化。水面なら波乗り状態（ふたご島B3F/B4Fを除く）。扉（WarpDoor_2 / NonAnimDoor）に着いたら南へ1歩自動歩行
未対応: 氷・滑る床・回転床・水流・強制歩行・滝登り・自転車・怪力岩の押し出し（通行不可として扱う）
"""
import heapq
import itertools
from collections import deque
from dataclasses import dataclass, field, asdict

import numpy as np

from navigation.world import (DIRS, DIR_NAME, DIR_NORTH, DIR_SOUTH, DIR_EAST, DIR_WEST, SEAFOAM_ON_FOOT_MAPS,
                              TILE_TERRAIN_WATER, OBSTACLE_GFX_BOULDER, OBSTACLE_GFX_CUT, OBSTACLE_GFX_SMASH, World)

OPPOSITE_BLOCK = {DIR_SOUTH: "IsSouthBlocked", DIR_NORTH: "IsNorthBlocked", DIR_WEST: "IsWestBlocked", DIR_EAST: "IsEastBlocked"}
TARGET_BLOCK = {DIR_SOUTH: "IsNorthBlocked", DIR_NORTH: "IsSouthBlocked", DIR_WEST: "IsEastBlocked", DIR_EAST: "IsWestBlocked"}
# 回転床（ロケット団アジト）: 乗るとその向きに滑り続け、止まる床か、ぶつかる所で止まる。途中の回転床で向きが変わる
# （src/field_player_avatar.c TryUpdatePlayerSpinDirection / DoForcedMovement）
SPIN = {"IsSpinRight": DIR_EAST, "IsSpinLeft": DIR_WEST, "IsSpinUp": DIR_NORTH, "IsSpinDown": DIR_SOUTH}
JUMP = {DIR_SOUTH: "IsJumpSouth", DIR_NORTH: "IsJumpNorth", DIR_WEST: "IsJumpWest", DIR_EAST: "IsJumpEast"}
ARROW = {DIR_SOUTH: "IsSouthArrowWarp", DIR_NORTH: "IsNorthArrowWarp", DIR_WEST: "IsWestArrowWarp", DIR_EAST: "IsEastArrowWarp"}
STAIR = {DIR_WEST: ("IsDirectionalUpLeftStairWarp", "IsDirectionalDownLeftStairWarp"),
         DIR_EAST: ("IsDirectionalUpRightStairWarp", "IsDirectionalDownRightStairWarp")}


def elevation_mismatch(player_e, tile_e):
    """IsElevationMismatchAt"""
    if player_e == 0 or tile_e == 0 or tile_e == 15:
        return False
    return player_e != tile_e


def update_elevation(player_e, prev_tile_e, cur_tile_e):
    """ObjectEventUpdateElevation: 今か前のマスが15なら据え置き、それ以外は今のマスの高さ"""
    if cur_tile_e == 15 or prev_tile_e == 15:
        return player_e
    return cur_tile_e


def elevations_compatible(a, b):
    """AreElevationsCompatible"""
    return a == 0 or b == 0 or a == b


@dataclass
class Costs:
    """コストの重み（実測値ではない既定の重み。用途に応じて変更する）"""
    walk: float = 1.0
    run_factor: float = 0.5        # 走れる場所での1歩の倍率（caps.run が真のとき）
    surf: float = 0.5              # 波乗りは走りと同速（PlayerNotOnBikeMoving: PlayerWalkFast）
    ledge: float = 1.5
    warp: float = 6.0              # 暗転を伴うマップ切替
    connection: float = 0.0        # 地続きのマップ切替（追加分）
    surf_start: float = 6.0
    surf_stop: float = 1.0
    field_move: float = 8.0        # いあいぎり・いわくだき
    encounter: float = 2.0         # 野生が出るマスに入るたび
    trainer_sight: float = 30.0    # 未対戦トレーナーの視線マス
    npc_wander: float = 2.0        # 歩き回るNPCの移動範囲
    turn: float = 0.0


@dataclass
class Caps:
    """プレイヤーの能力（バッジ・秘伝・道具）"""
    run: bool = False
    surf: bool = False
    cut: bool = False
    rock_smash: bool = False
    waterfall: bool = False


@dataclass
class Options:
    npc_policy: str = "block_all"         # block_all / block_unflagged / ignore / state（game_state のフラグで出現判定）
    game_state: object = None             # navigation.gamestate.GameState。指定時は NPC 出現・VAR・撃破済みトレーナーに使う
    diagnose: bool = False                # 診断用: NPC・起動する座標イベントのマスを高コストで通過可とする
    npc_penalty: float = 1000.0
    hidden_npcs: set = field(default_factory=set)       # (map_id, npc_index) 非表示とみなすNPC
    defeated_trainers: set = field(default_factory=set) # (map_id, npc_index)
    ignore_trainers: bool = False
    use_warps: bool = True
    use_connections: bool = True
    vars: dict = field(default_factory=dict)   # 既知のVAR値。座標イベントの VAR==値 なら起動するとみなしそのマスを避ける
    allow_coord: set = field(default_factory=set)   # (map_id, x, y) 起動する座標イベントでも踏んでよいマス（イベントを起こす目的地）
    blocked_tiles: set = field(default_factory=set)  # (map_id, x, y) 実際に進めなかったマス（その場にいるNPCなど）
    open_tiles: set = field(default_factory=set)     # (map_id, x, y) 台本の setmetatile で通れるようになったマス（クチバジムの扉など）
    dynamic_warp: tuple = None                       # (map_id, x, y) 行き先が MAP_DYNAMIC のワープ（エレベーター）の着く所（台本の setdynamicwarp）


@dataclass(frozen=True)
class State:
    map_id: str
    x: int
    y: int
    elev: int
    surf: bool


@dataclass
class Step:
    state: State
    action: str              # start / walk / run / surf / ledge / surf_start / surf_stop / cut / smash / connection / warp_*
    direction: str | None
    cost: float
    note: str = ""


class Planner:
    def __init__(self, world: World, costs: Costs | None = None, caps: Caps | None = None, opts: Options | None = None):
        self.w = world
        self.costs = costs or Costs()
        self.caps = caps or Caps()
        self.opts = opts or Options()
        self._obj = {}
        self._extra = {}
        self.unsupported_hits = set()

    # ---------- マップごとの前計算 ----------
    def objects(self, mid):
        """(x,y) -> NPC行（初期位置）。npc_policy に従う"""
        if mid in self._obj:
            return self._obj[mid]
        out = {}
        gs = self.opts.game_state
        if self.opts.npc_policy in ("block_all", "block_unflagged", "state"):
            for n in self.w.maps[mid].npcs:
                if (mid, n["npc_index"]) in self.opts.hidden_npcs:
                    continue
                if self.opts.npc_policy == "block_unflagged" and n["flag"] not in (None, "", "0"):
                    continue
                if self.opts.npc_policy == "state" and gs is not None and not gs.npc_visible(n["flag"]):
                    continue
                out[(n["x"], n["y"])] = n
        self._obj[mid] = out
        return out

    def extra_cost(self, mid):
        """マスに入るときの追加コスト（トレーナー視線・徘徊NPC）"""
        if mid in self._extra:
            return self._extra[mid]
        m = self.w.maps[mid]
        c = np.zeros((m.height, m.width), np.float32)
        objs = self.objects(mid)
        for n in objs.values():
            rx, ry = n["movement_range_x"] or 0, n["movement_range_y"] or 0
            if "WANDER" in (n["movement_type"] or "") and (rx or ry):
                y0, y1 = max(0, n["y"] - ry), min(m.height, n["y"] + ry + 1)
                x0, x1 = max(0, n["x"] - rx), min(m.width, n["x"] + rx + 1)
                c[y0:y1, x0:x1] += self.costs.npc_wander
        if not self.opts.ignore_trainers:
            vec = {"up": (0, -1), "down": (0, 1), "left": (-1, 0), "right": (1, 0)}
            gs = self.opts.game_state
            for t in m.trainers:
                if (mid, t["npc_index"]) in self.opts.defeated_trainers or not t["sight_range"]:
                    continue
                o = objs.get((t["x"], t["y"]))
                if o is None:
                    continue
                if gs is not None and o.get("trainer_ids") and set(o["trainer_ids"]) <= gs.defeated_trainers:
                    continue
                for dname in ([t["facing"]] if t["facing"] in vec else list(vec)):
                    dx, dy = vec[dname]
                    for i in range(1, t["sight_range"] + 1):
                        x, y = t["x"] + dx * i, t["y"] + dy * i
                        if not m.inside(x, y) or m.collision[y, x] != 0:
                            break
                        c[y, x] += self.costs.trainer_sight
        self._extra[mid] = c
        return c

    def coord_trigger_state(self, mid, x, y):
        """座標イベントが起動するか: True / False / None(VAR不明)"""
        res = False
        gs = self.opts.game_state
        for ev in self.w.coord_events.get((mid, x, y), []):
            var, val = ev["var"], ev["var_value"]
            cur = self.opts.vars.get(var) if var in self.opts.vars else (gs.var(var) if gs is not None and var else None)
            if cur is None:
                res = None if res is False else res
                continue
            try:
                if int(cur) == int(val, 0):
                    return True
            except (TypeError, ValueError):
                res = None if res is False else res
        return res

    def _coord_triggers(self, mid, x, y):
        return self.coord_trigger_state(mid, x, y) is True

    # ---------- 1マス単位の判定 ----------
    def _target(self, m, x, y, d):
        dx, dy = DIRS[d]
        tx, ty = x + dx, y + dy
        if m.inside(tx, ty):
            return m, tx, ty, False
        if not self.opts.use_connections:
            return None
        for dest, off in m.connections.get(d, []):
            dm = self.w.maps.get(dest)
            if dm is None:
                continue
            if d == DIR_NORTH:
                nx, ny = tx - off, dm.height - 1
            elif d == DIR_SOUTH:
                nx, ny = tx - off, 0
            elif d == DIR_WEST:
                nx, ny = dm.width - 1, ty - off
            else:
                nx, ny = 0, ty - off
            if dm.inside(nx, ny):
                return dm, nx, ny, True
        return None   # 境界ブロック（CONNECTION_INVALID）→ 通行不可

    def _step_cost(self, m, x, y, surf):
        c = self.costs
        if surf:
            base = c.surf
        elif self.caps.run and m.header.get("allow_running") and not self.w.is_("IsRunningDisallowed", int(m.behavior[y, x])):
            base = c.walk * c.run_factor
        else:
            base = c.walk
        return base

    def _enter_cost(self, m, x, y, surf):
        extra = float(self.extra_cost(m.map_id)[y, x])
        et = int(m.encounter_type[y, x])
        if (et == 1 and not surf and "land" in m.encounter_methods) or (et == 2 and surf and "water" in m.encounter_methods):
            extra += self.costs.encounter
        return extra

    def _arrive(self, w):
        """ワープ到着後の状態と、自動歩行があればその note"""
        if w["dest_map"] == "MAP_DYNAMIC":
            if not self.opts.dynamic_warp:
                return None
            dmid, x, y = self.opts.dynamic_warp
            dm = self.w.maps.get(dmid)
            if dm is None:
                return None
        else:
            dm = self.w.maps.get(w["dest_map"])
            if dm is None or not w["resolved"] or w["dest_x"] is None:
                return None
            x, y = w["dest_x"], w["dest_y"]
        if not dm.inside(x, y):
            return None
        b = int(dm.behavior[y, x])
        surf = self.w.is_("IsSurfable", b) and dm.map_id not in SEAFOAM_ON_FOOT_MAPS
        elev = 0
        note = ""
        if self.w.is_("IsWarpDoor_2", b) or self.w.is_("IsNonAnimDoor", b):
            # 到着時の向きは南（GetAdjustedInitialDirection）、Task_ExitDoor / Task_ExitNonAnimDoor で1歩歩く
            if dm.inside(x, y + 1):
                elev = update_elevation(elev, int(dm.elevation[y, x]), int(dm.elevation[y + 1, x]))
                y += 1
                note = "扉から自動で1歩南へ"
        return State(dm.map_id, x, y, elev, surf), note

    def spin_dir(self, b):
        for f, d in SPIN.items():
            if self.w.is_(f, b):
                return d
        return None

    def slide(self, m, x, y, elev, d):
        """回転床 (x, y) に乗った後に止まるマス (x, y, 高さ, 滑ったマス数)。止まらない（輪になる）なら None。
        滑る間はマップの接続をまたがない・ワープも踏まない（アジトの回転床の範囲で十分）"""
        objs = self.objects(m.map_id)
        seen = set()
        n = 0
        while True:
            b = int(m.behavior[y, x])
            if n > 0 and self.w.is_("IsStopSpinning", b):
                return x, y, elev, n
            nd = self.spin_dir(b)
            if nd is not None:
                d = nd
            if (x, y, d) in seen:
                return None
            seen.add((x, y, d))
            dx, dy = DIRS[d]
            tx, ty = x + dx, y + dy
            if not m.inside(tx, ty):
                return x, y, elev, n
            tb = int(m.behavior[ty, tx])
            te = int(m.elevation[ty, tx])
            opened = (m.map_id, tx, ty) in self.opts.open_tiles
            if ((m.collision[ty, tx] != 0 and not opened) or self.w.is_(OPPOSITE_BLOCK[d], b)
                    or (self.w.is_(TARGET_BLOCK[d], tb) and not opened) or elevation_mismatch(elev, te)
                    or (tx, ty) in objs or (m.map_id, tx, ty) in self.opts.blocked_tiles):
                return x, y, elev, n
            elev = update_elevation(elev, int(m.elevation[y, x]), te)
            x, y = tx, ty
            n += 1

    def ice_slide(self, m, x, y, elev, d):
        """氷の床（MB_ICE）(x, y) に乗った後に止まるマス (x, y, 高さ, 滑ったマス数)。
        氷の上にいる間は同じ向きに進み続け、次のマスに進めなければそこで止まる。氷でないマスに乗ったら止まる
        （field_player_avatar.c ForcedMovement_Slide。いてだきの洞窟 B1F）"""
        objs = self.objects(m.map_id)
        n = 0
        while True:
            b = int(m.behavior[y, x])
            if not self.w.is_("IsIce", b):
                return x, y, elev, n
            dx, dy = DIRS[d]
            tx, ty = x + dx, y + dy
            if not m.inside(tx, ty):
                return x, y, elev, n
            tb = int(m.behavior[ty, tx])
            te = int(m.elevation[ty, tx])
            opened = (m.map_id, tx, ty) in self.opts.open_tiles
            if ((m.collision[ty, tx] != 0 and not opened) or self.w.is_(OPPOSITE_BLOCK[d], b)
                    or (self.w.is_(TARGET_BLOCK[d], tb) and not opened) or elevation_mismatch(elev, te)
                    or (tx, ty) in objs or (m.map_id, tx, ty) in self.opts.blocked_tiles
                    or (self.w.unsupported[tb] and not self.w.is_("IsIce", tb))):
                return x, y, elev, n
            elev = update_elevation(elev, int(m.elevation[y, x]), te)
            x, y = tx, ty
            n += 1
            if n > 200:
                return None

    def neighbors(self, s: State):
        w, c = self.w, self.costs
        m = w.maps[s.map_id]
        cb = int(m.behavior[s.y, s.x])
        ce = int(m.elevation[s.y, s.x])
        objs = self.objects(s.map_id)
        for d in DIRS:
            dn = DIR_NAME[d]
            # 矢印ワープ・階段ワープ（今いるマスで方向を押す）
            if self.opts.use_warps:
                wp = w.warp_at(m, s.x, s.y, s.elev)
                if wp:
                    kind = None
                    if w.is_(ARROW[d], cb):
                        kind = "warp_arrow"
                    elif d in STAIR and any(w.is_(f, cb) for f in STAIR[d]):
                        kind = "warp_stair"
                    if kind:
                        arr = self._arrive(wp)
                        if arr:
                            yield arr[0], Step(arr[0], kind, dn, c.warp + c.turn, f"{wp['dest_map']} warp{wp['dest_warp_id']} {arr[1]}")
                        continue
            tgt = self._target(m, s.x, s.y, d)
            if tgt is None:
                continue
            tm, tx, ty, crossed = tgt
            tb = int(tm.behavior[ty, tx])
            te = int(tm.elevation[ty, tx])
            tobjs = self.objects(tm.map_id)
            # 扉ワープ（北向きで正面が MB_WARP_DOOR）
            # 台本の setmetatile で開いたマスにワープがあれば扉とみなす（四天王の部屋の出口: 勝つと
            # PokemonLeague_EventScript_SetDoorOpen が (6,2) を MB_CAVE_DOOR の絵に替える。地図の元の動作は MB_NORMAL）
            opened_door = (tm.map_id, tx, ty) in self.opts.open_tiles and bool(tm.warps.get((tx, ty)))
            if self.opts.use_warps and d == DIR_NORTH and (w.is_("IsWarpDoor", tb) or opened_door):
                # GetInFrontOfPlayerPosition: 今いるマスの高さが0なら0、それ以外はプレイヤーの高さ
                wp = w.warp_at(tm, tx, ty, s.elev if ce != 0 else 0)
                if wp:
                    arr = self._arrive(wp)
                    if arr:
                        yield arr[0], Step(arr[0], "warp_door", dn, c.walk + c.warp, f"{wp['dest_map']} warp{wp['dest_warp_id']} {arr[1]}")
                    continue
            if self._coord_triggers(tm.map_id, tx, ty) and (tm.map_id, tx, ty) not in self.opts.allow_coord:
                if self.opts.diagnose and not (tm.collision[ty, tx] != 0):
                    ns = State(tm.map_id, tx, ty, update_elevation(s.elev, ce, te), s.surf)
                    yield ns, Step(ns, "coord_blocked", dn, self.opts.npc_penalty, "座標イベントが起動")
                continue
            sd = None if s.surf else self.spin_dir(tb)
            if sd is not None and not crossed and tm.collision[ty, tx] == 0 and (tx, ty) not in tobjs                     and not elevation_mismatch(s.elev, te) and not w.is_(OPPOSITE_BLOCK[d], cb) and not w.is_(TARGET_BLOCK[d], tb):
                r_ = self.slide(tm, tx, ty, update_elevation(s.elev, ce, te), sd)
                if r_ is not None:
                    fx, fy, fe, n_ = r_
                    ns = State(tm.map_id, fx, fy, fe, False)
                    yield ns, Step(ns, "spin", dn, c.walk * (1 + 0.5 * n_) + self._enter_cost(tm, fx, fy, False),
                                   f"回転床 ({tx},{ty}) から {n_} マス滑る")
                continue
            if not s.surf and not crossed and w.is_("IsIce", tb) and tm.collision[ty, tx] == 0 \
                    and (tx, ty) not in tobjs and not elevation_mismatch(s.elev, te) \
                    and not w.is_(OPPOSITE_BLOCK[d], cb) and not w.is_(TARGET_BLOCK[d], tb) \
                    and (tm.map_id, tx, ty) not in self.opts.blocked_tiles \
                    and not (self._coord_triggers(tm.map_id, tx, ty) and (tm.map_id, tx, ty) not in self.opts.allow_coord):
                r_ = self.ice_slide(tm, tx, ty, update_elevation(s.elev, ce, te), d)
                if r_ is not None:
                    fx, fy, fe, n_ = r_
                    ns = State(tm.map_id, fx, fy, fe, False)
                    yield ns, Step(ns, "ice", dn, c.walk * (1 + 0.5 * n_) + self._enter_cost(tm, fx, fy, False),
                                   f"氷 ({tx},{ty}) から {n_} マス滑る")
                continue
            if s.surf and d == DIR_NORTH and not crossed and w.is_("IsWaterfall", tb):
                # たきのぼり: 滝のマスを北へ上り続け、滝でないマスで止まる（FLAG_BADGE07_GET と技。上りだけ扱う）
                if self.caps.waterfall:
                    fx, fy, n_ = tx, ty, 0
                    while tm.inside(fx, fy - 1) and w.is_("IsWaterfall", int(tm.behavior[fy, fx])):
                        fy -= 1
                        n_ += 1
                    if not w.is_("IsWaterfall", int(tm.behavior[fy, fx])) and int(tm.terrain[fy, fx]) == TILE_TERRAIN_WATER:
                        ns = State(tm.map_id, fx, fy, update_elevation(s.elev, ce, int(tm.elevation[fy, fx])), True)
                        yield ns, Step(ns, "waterfall", dn, c.surf_start + c.walk * (n_ + 1), f"たきのぼり {n_ + 1} マス")
                continue
            if w.unsupported[tb] and (tm.map_id, tx, ty) not in self.opts.open_tiles:
                self.unsupported_hits.add((tm.map_id, tx, ty, w.bname.get(tb, tb)))
                continue
            opened = (tm.map_id, tx, ty) in self.opts.open_tiles
            impass = (tm.collision[ty, tx] != 0 and not opened) or w.is_(OPPOSITE_BLOCK[d], cb) \
                or (w.is_(TARGET_BLOCK[d], tb) and not opened) or (tm.map_id, tx, ty) in self.opts.blocked_tiles
            mism = (not impass) and elevation_mismatch(s.elev, te)
            obj = tobjs.get((tx, ty))
            obj_hit = (not impass and not mism and obj is not None
                       and elevations_compatible(s.elev, obj["elevation"] or 0))
            conn_c = c.connection if crossed else 0.0
            # 波乗り終了
            if mism and s.surf and te == 3 and obj is None:
                ns = State(tm.map_id, tx, ty, update_elevation(s.elev, ce, te), False)
                yield ns, Step(ns, "surf_stop", dn, c.surf_stop + conn_c + self._enter_cost(tm, tx, ty, False))
                continue
            # 段差ジャンプ（衝突結果より先に判定される）
            if w.is_(JUMP[d], tb):
                dx, dy = DIRS[d]
                lx, ly = tx + dx, ty + dy
                if tm.inside(lx, ly) and (lx, ly) not in tobjs:
                    ns = State(tm.map_id, lx, ly, update_elevation(s.elev, te, int(tm.elevation[ly, lx])), s.surf)
                    yield ns, Step(ns, "ledge", dn, c.ledge + conn_c + self._enter_cost(tm, lx, ly, s.surf))
                continue
            if obj_hit:
                g = obj["graphics_id"]
                act = "cut" if (g == OBSTACLE_GFX_CUT and self.caps.cut) else \
                      "smash" if (g == OBSTACLE_GFX_SMASH and self.caps.rock_smash) else None
                if act is None and self.opts.diagnose and not impass:
                    ns = State(tm.map_id, tx, ty, update_elevation(s.elev, ce, te), s.surf)
                    yield ns, Step(ns, "npc_blocked", dn, self.opts.npc_penalty + self._step_cost(tm, tx, ty, s.surf), g)
                    continue
                if act is None:
                    continue    # 怪力岩・一般NPC・アイテムボール等は通行不可
                ns = State(tm.map_id, tx, ty, update_elevation(s.elev, ce, te), s.surf)
                yield ns, Step(ns, act, dn, c.field_move + self._step_cost(tm, tx, ty, s.surf) + conn_c
                               + self._enter_cost(tm, tx, ty, s.surf), g)
                continue
            if impass:
                continue
            if mism:
                # 波乗り開始
                if (not s.surf and self.caps.surf and s.elev == 3 and int(tm.terrain[ty, tx]) == TILE_TERRAIN_WATER
                        and obj is None):
                    ns = State(tm.map_id, tx, ty, update_elevation(s.elev, ce, te), True)
                    yield ns, Step(ns, "surf_start", dn, c.surf_start + conn_c + self._enter_cost(tm, tx, ty, True))
                continue
            ne = update_elevation(s.elev, ce, te)
            ns = State(tm.map_id, tx, ty, ne, s.surf)
            cost = self._step_cost(tm, tx, ty, s.surf) + conn_c + self._enter_cost(tm, tx, ty, s.surf)
            act = "connection" if crossed else ("surf" if s.surf else "walk")
            # 踏む型ワープ
            if self.opts.use_warps and w.warp_metatile[tb]:
                wp = w.warp_at(tm, tx, ty, ne)
                if wp:
                    arr = self._arrive(wp)
                    if arr:
                        yield arr[0], Step(arr[0], "warp_step", dn, cost + c.warp,
                                           f"{wp['dest_map']} warp{wp['dest_warp_id']} {arr[1]}")
                    continue
            yield ns, Step(ns, act, dn, cost)

    # ---------- 探索本体 ----------
    def search(self, start: State, goal_fn, allowed_maps=None, heuristic=None, max_expand=3_000_000):
        tie = itertools.count()
        h0 = heuristic(start) if heuristic else 0.0
        openq = [(h0, next(tie), 0.0, start)]
        best = {start: 0.0}
        parent = {start: None}
        expanded = 0
        while openq:
            f, _, g, s = heapq.heappop(openq)
            if g > best.get(s, float("inf")):
                continue
            if goal_fn(s):
                return self._reconstruct(parent, s, g), expanded
            expanded += 1
            if expanded > max_expand:
                break
            for ns, step in self.neighbors(s):
                if allowed_maps is not None and ns.map_id not in allowed_maps:
                    continue
                ng = g + step.cost
                if ng < best.get(ns, float("inf")):
                    best[ns] = ng
                    parent[ns] = (s, step)
                    heapq.heappush(openq, (ng + (heuristic(ns) if heuristic else 0.0), next(tie), ng, ns))
        return None, expanded

    @staticmethod
    def _reconstruct(parent, s, g):
        steps = []
        while parent[s] is not None:
            ps, st = parent[s]
            steps.append(st)
            s = ps
        steps.reverse()
        return {"start": s, "steps": steps, "cost": g}


# ---------- 公開API ----------

def find_path_in_map(world, map_id, start_xy, goal_xy, elev=3, surf=False, costs=None, caps=None, opts=None):
    """同一マップ内の A*（ワープ・接続を使わない）。ヒューリスティックは マンハッタン距離×最小1歩コスト"""
    opts = opts or Options()
    opts.use_warps = False
    opts.use_connections = False
    p = Planner(world, costs, caps, opts)
    minc = min(p.costs.walk * (p.costs.run_factor if p.caps.run else 1), p.costs.surf)
    gx, gy = goal_xy
    start = State(map_id, start_xy[0], start_xy[1], elev, surf)
    res, n = p.search(start, lambda s: (s.x, s.y) == (gx, gy), {map_id},
                      heuristic=lambda s: (abs(s.x - gx) + abs(s.y - gy)) * minc)
    return _finish(res, n, p)


def map_graph(world):
    """マップ単位の有向グラフ（解決済みワープ＋接続）"""
    g = {mid: set() for mid in world.maps}
    for mid, m in world.maps.items():
        for ws in m.warps.values():
            for w in ws:
                if w["resolved"] and w["dest_map"] in world.maps:
                    g[mid].add(w["dest_map"])
        for lst in m.connections.values():
            for dest, _ in lst:
                if dest in world.maps:
                    g[mid].add(dest)
    return g


def _bfs(g, src):
    dist = {src: 0}
    q = deque([src])
    while q:
        u = q.popleft()
        for v in g[u]:
            if v not in dist:
                dist[v] = dist[u] + 1
                q.append(v)
    return dist


def find_route(world, start: State, goal_map: str, goal_xy=None, costs=None, caps=None, opts=None, slacks=(1, 3, None)):
    """マップ間の階層探索: まずマップグラフで候補マップを絞り、その中でタイル単位の Dijkstra を行う。
    見つからなければ候補を広げて再探索（最後は全マップ）"""
    g = map_graph(world)
    dyn = getattr(opts, "dynamic_warp", None) if opts is not None else None
    if dyn and dyn[0] in g:
        # エレベーターの出口（MAP_DYNAMIC）は選んだ階へつながる
        g = {k: set(v) for k, v in g.items()}
        for mid, m in world.maps.items():
            if any(w["dest_map"] == "MAP_DYNAMIC" for ws in m.warps.values() for w in ws):
                g[mid].add(dyn[0])
    rg = {k: set() for k in g}
    for u, vs in g.items():
        for v in vs:
            rg[v].add(u)
    ds, dg = _bfs(g, start.map_id), _bfs(rg, goal_map)
    if goal_map not in ds:
        return {"found": False, "reason": "マップグラフ上で到達不能", "map_hops": None}
    best = ds[goal_map]
    if goal_xy is None:
        goal_fn = lambda s: s.map_id == goal_map
    else:
        goal_fn = lambda s: s.map_id == goal_map and (s.x, s.y) == tuple(goal_xy)
    tried = []
    for k in slacks:
        allowed = None if k is None else {m for m in ds if m in dg and ds[m] + dg[m] <= best + k}
        p = Planner(world, costs, caps, opts)
        res, n = p.search(start, goal_fn, allowed)
        tried.append({"slack": k, "allowed_maps": None if allowed is None else len(allowed), "expanded": n})
        if res:
            out = _finish(res, n, p)
            out["map_hops_min"] = best
            out["search_rounds"] = tried
            return out
    out = {"found": False, "reason": "タイル単位で経路なし", "search_rounds": tried,
           "unsupported_tiles_touched": sorted(p.unsupported_hits)[:50]}
    # 診断: NPCマスを高コストで通過可能にして再探索し、ふさいでいるNPCが最少の経路上の候補を返す
    base = opts or Options()
    if not base.diagnose:
        o2 = Options(**{**base.__dict__, "diagnose": True})
        p2 = Planner(world, costs, caps, o2)
        res2, _ = p2.search(start, goal_fn, None)
        if res2:
            blockers, coord_blockers = [], []
            for st in res2["steps"]:
                if st.action == "coord_blocked":
                    for ev in world.coord_events.get((st.state.map_id, st.state.x, st.state.y), []):
                        coord_blockers.append({"map": st.state.map_id, "x": st.state.x, "y": st.state.y,
                                               "script": ev["script"], "var": ev["var"], "var_value": ev["var_value"]})
                if st.action == "npc_blocked":
                    n = p2.objects(st.state.map_id).get((st.state.x, st.state.y))
                    blockers.append({"map": st.state.map_id, "npc_index": n["npc_index"], "x": n["x"], "y": n["y"],
                                     "graphics_id": n["graphics_id"], "flag": n["flag"], "script": n["script"],
                                     "trainer_type": n["trainer_type"]})
            out["blocking_npc_candidates"] = blockers
            out["blocking_coord_events"] = coord_blockers
            out["note"] = ("NPC・起動する座標イベントを通過可とすると経路あり（ふさぐ数が最少の経路）。"
                           "該当イベントを進めた状態（GameState のフラグ・VAR）や Options.hidden_npcs を与えると再探索できる")
    return out


def _finish(res, expanded, planner):
    if res is None:
        return {"found": False, "expanded": expanded, "unsupported_tiles_touched": sorted(planner.unsupported_hits)[:50]}
    steps = res["steps"]
    maps = [res["start"].map_id]
    for st in steps:
        if st.state.map_id != maps[-1]:
            maps.append(st.state.map_id)
    warnings = []
    for i, st in enumerate(steps):
        for ev in planner.w.coord_events.get((st.state.map_id, st.state.x, st.state.y), []):
            warnings.append({"step": i, "map": st.state.map_id, "x": st.state.x, "y": st.state.y,
                             "script": ev["script"], "var": ev["var"], "var_value": ev["var_value"],
                             "triggers": {True: "起動する", False: "起動しない", None: "UNKNOWN"}[
                                 planner.coord_trigger_state(st.state.map_id, st.state.x, st.state.y)],
                             "note": "座標イベント。VAR==var_value のときスクリプトが起動し移動が中断される"})
    return {"found": True, "cost": round(res["cost"], 3), "num_steps": len(steps), "expanded": expanded,
            "coord_event_warnings": warnings,
            "start": asdict(res["start"]), "maps": maps,
            "steps": [{**asdict(st.state), "action": st.action, "dir": st.direction, "cost": round(st.cost, 3),
                       "note": st.note} for st in steps],
            "instructions": compress(steps)}


def compress(steps):
    """コントローラ向け指示列: 同方向の連続移動をまとめる。ワープ・波乗り等は独立した指示にする"""
    out = []
    for st in steps:
        simple = st.action in ("walk", "run", "surf", "connection")
        if simple and out and out[-1]["type"] == "move" and out[-1]["dir"] == st.direction:
            out[-1]["tiles"] += 1
            out[-1]["to"] = [st.state.map_id, st.state.x, st.state.y]
        elif simple:
            out.append({"type": "move", "dir": st.direction, "tiles": 1, "to": [st.state.map_id, st.state.x, st.state.y]})
        else:
            out.append({"type": st.action, "dir": st.direction, "to": [st.state.map_id, st.state.x, st.state.y],
                        "note": st.note})
    return out
