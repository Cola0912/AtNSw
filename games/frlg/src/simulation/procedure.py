"""再生年表から、実機で自動進行するための手順（段階ごとの目標の列）を作る。

元の操作列は「時間指定で方向キーを押す」開ループなので、そのままは使わない。
年表から「どこに立って、どちらを向いて、何をしたか」だけを取り出し、移動は経路探索と位置推定で行う。

手順の種類（op）
- talk     : (map,x,y) に立ち face を向いて A。会話・はい/いいえは answers の順に答える
- step_on  : 座標イベントのマス (map,x,y) へ歩く（踏むと起動する）
- trainer  : トレーナーに見つかった位置。そこまで歩けば（途中で見つかっても）戦闘になる
- enter    : マップに入るだけで状態が変わるワープ（マップスクリプト）。到着位置 (map,x,y) まで行く
- goto     : 段階の終わりの位置へ歩く

- gift_mon / static_encounter が付いた手順は、色違いの乱数調整の対象。自動進行はそこで止まる

各手順には、その時点の GameState（state_before: snapshots の番号）と、終わった直後の位置（expect_after）を付ける。
経路探索は state_before で NPC の出現と座標イベントを判定する。
"""
import json

from simulation.fieldsim import Sim
from simulation.replay import Replayer

TALK_KINDS = {"talk:npc": "npc", "talk:bg": "bg", "talk:hidden_item": "hidden_item"}


def _answers(info):
    out = []
    for c in (info or {}).get("changes", []):
        if isinstance(c, str) and c.startswith("answer="):
            v, _, text = c[7:].partition("@")
            out.append({"yes": v == "1", "text": text})
    return out


def _reaches(sim, script, cmds, depth=3):
    """スクリプトから cmds のどれかの命令に届くか。届いた命令名の集合を返す（分岐は評価しない）"""
    found, seen, todo = set(), set(), [(script, 0)]
    while todo:
        lab, d = todo.pop()
        if lab in seen or lab not in sim.labels or d > depth:
            continue
        seen.add(lab)
        for c, a in sim.labels[lab]["cmds"]:
            if c in cmds:
                found.add(c)
            for x in a:
                if isinstance(x, str) and x in sim.labels:
                    todo.append((x, d + 1))
    return found


def build(world, actions, stages):
    """actions: data/story_replay/actions.json の内容。stages: 段階名のリスト（順に再生する）"""
    rp = Replayer(world, Sim(world, yesno_default=1))
    rp.snapshots = []
    rp.start_new_game()
    snap_ids, snaps = {}, []

    def sid(i):
        js, _ = rp.snapshots[i]
        if js not in snap_ids:
            snap_ids[js] = len(snaps)
            snaps.append(json.loads(js))
        return snap_ids[js]

    out = []
    for name in stages:
        st = actions["stories"][name]
        i0 = len(rp.timeline)
        rp._event(name, {"line": st["line"]}, "stage_start")
        ok = rp.run_stage(name, st["actions"])
        rp._event(name, {"line": None}, "stage_end")
        ops, note = [], None
        for i in range(i0, len(rp.timeline)):
            e = rp.timeline[i]
            k, info = e["kind"], e.get("info")
            after = rp.snapshots[i][1]
            if k == "label":
                note = info
                continue
            op = None
            if k in TALK_KINDS:
                at = (info or {}).get("start_at") if isinstance(info, dict) else None
                at = at or e["pos"] + [e["facing"]]
                op = {"op": "talk", "target": TALK_KINDS[k], "map": at[0], "x": at[1], "y": at[2], "face": at[3],
                      "script": (info or {}).get("script"), "answers": _answers(info)}
                if op["script"] and _reaches(rp.sim, op["script"], {"pokemart"}):
                    op["menu"] = "pokemart"
            elif k in ("event", "trainer") and isinstance(info, dict) and info.get("start_at"):
                at = info["start_at"]
                op = {"op": "step_on" if k == "event" else "trainer", "map": at[0], "x": at[1], "y": at[2],
                      "script": info.get("script"), "answers": _answers(info)}
                if k == "trainer":
                    op["trainers"] = info.get("trainer")
            elif k == "warp" and i > 0 and rp.snapshots[i][0] != rp.snapshots[i - 1][0]:
                # マップに入っただけで状態が変わった（ON_FRAME などのマップスクリプト。例: トキワのショップでおとどけもの）
                op = {"op": "enter", "map": e["pos"][0], "x": e["pos"][1], "y": e["pos"][2]}
            elif k == "stage_end":
                op = {"op": "goto", "map": e["pos"][0], "x": e["pos"][1], "y": e["pos"][2]}
            if op is None:
                continue
            mons = [c[4:] for c in ((info or {}).get("changes", []) if isinstance(info, dict) else [])
                    if isinstance(c, str) and c.startswith("mon:")]
            if not mons and op.get("script") and _reaches(rp.sim, op["script"], {"givemon"}):
                mons = ["UNKNOWN"]         # 分岐が不確定でも、ポケモンを渡す命令に届くなら印を付ける
            if mons:
                op["gift_mon"] = mons      # 色違い乱数の対象（自動進行はここで止める）
            battles = [c[7:] for c in ((info or {}).get("changes", []) if isinstance(info, dict) else [])
                       if isinstance(c, str) and c.startswith("battle:")]
            if battles:
                op["battle"] = battles     # この手順でトレーナー戦になる（戦闘コマンドで戦う）
            if op.get("script") and _reaches(rp.sim, op["script"], {"setwildbattle", "dowildbattle"}):
                op["static_encounter"] = True
            op["state_before"] = sid(i - 1)
            op["expect_after"] = after
            op["src_line"] = e.get("line")
            if note:
                op["note"] = note
                note = None
            ops.append(op)
        start = rp.snapshots[i0][1]
        out.append({"stage": name, "start": start, "state_start": sid(i0), "ops": ops, "replay_ok": ok})
        if not ok:
            break
    return {"stages": out, "snapshots": snaps,
            "note": "ジュナリ氏スクリプト由来の派生データ。個人使用のみ・頒布しない"}
