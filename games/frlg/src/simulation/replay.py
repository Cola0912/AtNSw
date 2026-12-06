"""操作列（方向キーの長押し・1マス歩き・Aボタン等）を Sim で再生し、ストーリーの年表を作る。

入力の解釈（ジュナリ氏スクリプトの move_Field の説明に従う。数値の根拠はスクリプトの待ち時間であり、ゲーム側の保証ではない）
- move(dir, n, mode A/B/S/Z): 長押し。向きが違えば向きを変えてから n 回進もうとする。ぶつかっても回数は消費する。
  ワープしたら残りは捨てる（暗転中は動けないため）。段差ジャンプは2回分とみなす
- move(dir, n, mode C/SC, cd): cd=1 なら最初に一瞬押して向きだけ変える。その後 n 回、1マスずつ押す
  （向きが違う状態の短押しは「向き変更＋1歩」とみなし、不確定として記録）
- move_battle: 野生戦闘が無ければ move と同じ。戦闘後は同じ移動をもう一度行う（元スクリプトの while ループ）ため、
  壁で止まる設計かを「さらに n 回押しても位置が変わらないか」で調べる
- tap(dir): メニュー・会話中（ui=True）ならカーソル操作として無視。フィールドなら向き変更（同じ向きなら1歩）
- A: フィールドで正面に話しかける（ui=True にする）。会話・メニュー中はメッセージ送り
- X: メニューを開く（ui=True）。move 系の操作でフィールドに戻ったとみなす（ui=False）
"""
import json

from navigation.pathfind import State
from navigation.world import DIR_NAME
from simulation.fieldsim import Sim, DIR_BY_NAME

START = ("MAP_PALLET_TOWN_PLAYERS_HOUSE_2F", 6, 6)   # src/new_game.c WarpToPlayersRoom


def flatten(actions, branch_policy="skip"):
    """評価できない分岐・ループは中身を実行しない（記録だけ残す）"""
    for a in actions:
        if a["op"] == "loop" and any(x["op"] == "button" and x.get("name") == "A" for x in a.get("body", [])):
            # 「メッセージが出るまでAを押し続ける」ループ。少なくとも1回はAを押している
            yield {"op": "button", "name": "A", "line": a["line"], "from_loop": True}
        if a["op"] in ("branch", "loop"):
            yield {"op": "opaque", "kind": a["op"], "line": a["line"], "test": a.get("test", a.get("kind")),
                   "has_moves": _has_moves(a.get("body", [])) or _has_moves(a.get("orelse", []))}
        elif a["op"] == "return":
            yield a
            return
        else:
            yield a


def _has_moves(acts):
    for x in acts:
        if x["op"] in ("move", "move_battle"):
            return True
        if x["op"] in ("branch", "loop") and (_has_moves(x.get("body", [])) or _has_moves(x.get("orelse", []))):
            return True
    return False


class Replayer:
    PER_TILE = {"A": 0.264, "B": 0.13, "S": 0.128, "Z": 0.10}   # 元スクリプトの押下時間（秒/マス）

    def __init__(self, world, sim: Sim | None = None, warp_blackout=None):
        """warp_blackout: ワープの暗転で操作できない秒数。None なら残りの長押しを捨てる。
        実機の値は不明（UNKNOWN）なので、再生結果との整合で推定する（scripts/replay_story.py --fit）"""
        self.w = world
        self.warp_blackout = warp_blackout
        self.sim = sim or Sim(world, yesno_default=1)
        self.ui = True          # ニューゲーム直後はタイトル・名前入力などのメニュー
        self.timeline = []
        self.stats = {"moves": 0, "steps_ok": 0, "bumps": 0, "warps": 0, "events": 0, "trainers": 0, "signs": 0,
                      "talks": 0, "talk_nothing": 0, "discarded_after_warp": 0, "opaque_with_moves": 0,
                      "battle_moves_unaligned": 0, "cd_same_facing": 0, "c_turn_step": 0}
        self.lost = None
        self.snapshots = None

    def start_new_game(self):
        x = self.sim.planner._arrive({"dest_map": START[0], "dest_x": START[1], "dest_y": START[2], "resolved": 1})
        self.sim.enter_map(x[0], via="warp")

    def pos(self):
        s = self.sim.state
        return [s.map_id, s.x, s.y]

    def _event(self, stage, a, kind, info=None, **kw):
        e = {"stage": stage, "line": a.get("line"), "kind": kind, "pos": self.pos(), "facing": DIR_NAME[self.sim.facing]}
        if info is not None:
            e["info"] = info
        e.update(kw)
        self.timeline.append(e)
        if self.snapshots is not None:   # 各出来事の直後の GameState と位置（手順の生成に使う）
            st = self.sim.state
            self.snapshots.append((self.sim.gs.to_json(), [st.map_id, st.x, st.y, st.elev, st.surf]))
        return e

    def _hold(self, stage, a, d, n, mode="A"):
        sim = self.sim
        left = n
        while left > 0:
            r, info = sim.walk(d)
            left -= 2 if r == "ledge" else 1
            if r in ("moved", "ledge"):
                self.stats["steps_ok"] += 1
                continue
            if r == "bump":
                self.stats["bumps"] += 1
                continue
            if r == "warp":
                self.stats["warps"] += 1
                carry = 0
                if self.warp_blackout is not None and left > 0 and mode in self.PER_TILE:
                    pt = self.PER_TILE[mode]
                    carry = max(0, int((left * pt - self.warp_blackout) / pt))
                self.stats["discarded_after_warp"] += max(0, left - carry)
                self._event(stage, a, "warp", info.note, discarded=max(0, left - carry), carried=carry)
                if carry:
                    self._hold(stage, a, d, carry, mode)
                return
            self.ui = True
            key = {"event": "events", "trainer": "trainers", "sign": "signs"}[r]
            self.stats[key] += 1
            self._event(stage, a, r, _brief(info))
            return

    def _taps(self, stage, a, d, n, cd):
        sim = self.sim
        if cd:
            if sim.facing == d:
                self.stats["cd_same_facing"] += 1
            sim.turn(d)
        for _ in range(n):
            if sim.facing != d:
                self.stats["c_turn_step"] += 1
            self._hold(stage, a, d, 1)
            if self.ui:
                return

    def run_stage(self, stage, actions):
        sim = self.sim
        for a in flatten(actions):
            op = a["op"]
            if op in ("move", "move_battle"):
                self.ui = False
                self.stats["moves"] += 1
                d = DIR_BY_NAME[a["dir"]]
                n = a["n"] or 0
                if a.get("mode") in ("C", "SC", "bc"):
                    self._taps(stage, a, d, n, a.get("cd"))
                else:
                    if sim.facing != d:
                        sim.turn(d)
                    self._hold(stage, a, d, n, a.get("mode") or "A")
                if op == "move_battle" and not self.ui:
                    probe = sim.clone()
                    before = (probe.state.map_id, probe.state.x, probe.state.y)
                    for _ in range(n):
                        r, _i = probe.walk(d)
                        if r not in ("moved", "ledge", "bump"):
                            break
                    after = (probe.state.map_id, probe.state.x, probe.state.y)
                    if after != before:
                        self.stats["battle_moves_unaligned"] += 1
                        self._event(stage, a, "battle_move_unaligned", None, if_encounter=list(after))
            elif op == "tap":
                if not self.ui:
                    d = DIR_BY_NAME[a["dir"]]
                    if sim.facing == d:
                        self._hold(stage, a, d, 1)
                    else:
                        sim.turn(d)
            elif op == "raw_dir":
                # 生のシリアル入力。0.05秒未満は向き変更だけ（move_Field の cd=1 と同じ扱い）
                if not self.ui:
                    d = DIR_BY_NAME[a["dir"]]
                    sec = a.get("sec") or 0
                    if sec < 0.05:
                        sim.turn(d)
                    else:
                        if sim.facing != d:
                            sim.turn(d)
                        self._hold(stage, a, d, max(1, round(sec / self.PER_TILE["A"])), "A")
            elif op == "button" and a["name"] == "A":
                if not self.ui:
                    kind, info = sim.press_a()
                    self.ui = True
                    if kind == "nothing":
                        self.stats["talk_nothing"] += 1
                    else:
                        self.stats["talks"] += 1
                    self._event(stage, a, "talk:" + kind, _brief(info))
            elif op == "button" and a["name"] in ("X", "PLUS"):
                self.ui = True
            elif op == "label":
                self._event(stage, a, "label", a["text"])
            elif op == "fly":
                self.lost = {"stage": stage, "line": a["line"], "reason": "空を飛ぶ（行き先はメニューのカーソル位置で決まり未対応）"}
                self._event(stage, a, "lost", self.lost["reason"])
                return False
            elif op == "opaque" and a["has_moves"]:
                self.stats["opaque_with_moves"] += 1
                self._event(stage, a, "opaque_branch_with_moves", a["test"])
            elif op == "return":
                break
        return True

    def run(self, stories, names):
        self.start_new_game()
        for name in names:
            st = stories[name]
            self._event(name, {"line": st["line"]}, "stage_start")
            if not self.run_stage(name, st["actions"]):
                break
            self._event(name, {"line": None}, "stage_end")
        return self.result()

    def check_labels(self):
        """元スクリプトのラベル（「〜と勝負」「〜を入手」「ポケモンセンターで回復」）と、再生で起きた出来事が合うかを調べる。
        ラベルの直前のラベルから直後のラベルまでの間に、該当する出来事があれば一致とする"""
        tl = self.timeline
        idx = [i for i, e in enumerate(tl) if e["kind"] == "label"]
        keys = ("勝負", "入手", "ポケモンセンターで回復")
        out = []
        used = set()
        last_check = 0
        for k, i in enumerate(idx):
            text = tl[i]["info"] or ""
            if "勝負" in text:
                want = "battle"
            elif "入手" in text:
                want = "item"
            elif "ポケモンセンターで回復" in text:
                want = "heal"
            else:
                continue
            lo = last_check
            last_check = i
            hi = idx[k + 1] if k + 1 < len(idx) else len(tl)
            win = [(j, tl[j]) for j in range(lo, hi)
                   if tl[j]["kind"] != "label" and tl[j]["stage"] == tl[i]["stage"] and j not in used]
            ok = False
            for j, e in win:
                if ok:
                    break
                info = e.get("info") or {}
                ch = " ".join(info.get("changes", [])) if isinstance(info, dict) else ""
                if want == "battle" and ("battle:" in ch or e["kind"] == "trainer"):
                    ok = True
                elif want == "item" and (e["kind"] in ("talk:hidden_item", "talk:bg") or "item:" in ch or "mon:" in ch):
                    ok = True
                elif want == "heal" and isinstance(info, dict) and "Nurse" in (info.get("script") or ""):
                    ok = True
                if ok:
                    used.add(j)
            out.append({"stage": tl[i]["stage"], "line": tl[i]["line"], "want": want, "ok": ok, "pos": tl[i]["pos"]})
        per = {}
        for r in out:
            p = per.setdefault(r["stage"], [0, 0])
            p[0] += r["ok"]
            p[1] += 1
        return {"checks": out, "per_stage": {k: {"ok": v[0], "total": v[1]} for k, v in per.items()}}

    def result(self):
        sim = self.sim
        return {"stats": self.stats, "lost": self.lost, "final": self.pos(), "assumptions": sim.assumptions,
                "label_check": self.check_labels(),
                "uncertain": sim.uncertain, "unknown_cmds": sim.unknown_cmds,
                "flags_set_now": sorted(sim.gs.flags), "defeated_trainers": sorted(sim.gs.defeated_trainers),
                "timeline": self.timeline, "sim_log": sim.log}


def _brief(info):
    if info is None:
        return None
    if isinstance(info, dict):
        keep = {k: info[k] for k in ("kind", "script", "status", "reason", "npc", "bg", "warp", "changes", "trainer",
                                     "behavior", "item", "flag", "start_at") if k in info}
        if isinstance(keep.get("start_at"), list) and isinstance(keep["start_at"][3], int):
            keep["start_at"] = keep["start_at"][:3] + [DIR_NAME[keep["start_at"][3]]]
        return keep
    return str(info)
