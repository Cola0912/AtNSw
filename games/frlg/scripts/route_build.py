"""自分で書いた道のり（data/routes/*.json）を仮想ゲームで通して、自動進行の手順を作る（data/story_replay/procedure_own.json）。

攻略の記録（junari 由来の procedure.json）はクチバ（story11）までしかラベルが合わない。その先は自分で道のりを書く
（2026-12-08 ユーザーの指示「ストーリー攻略までの道を記録しつつ突っ走って」）。
道のりのファイルは高い水準の目標だけを書き、立つマス・向き・状態（GameState）はここで仮想ゲームを動かして決める。

  python scripts/route_build.py                       # data/routes/ の全部を順に（ファイル名の順）
  python scripts/route_build.py --routes 12_ssanne    # 指定した道のりだけ（前の道のりの終わりから続ける）

道のりの手順（ops の各要素）:
  {"op": "talk_npc", "script": "...", ["map": ...], ["answers": [true]], ["note": ...]}
      その台本の人の隣（歩いて行けるマス）に立ち、人の方を向いて A
  {"op": "talk", "map", "x", "y", "face", ["script"], ["answers"]}   立つマスと向きを直接書く（カウンター越しなど）
  {"op": "trainer_npc", "script": "..."}    トレーナーに話しかけて戦う（視線に入っても同じ戦闘になる）
  {"op": "step_on", "script": "...", ["x", "y"]}   座標イベントのマスを踏む
  {"op": "goto" | "enter", "map", "x", "y"}
  {"op": "sail", "script": 船員の台本, "choice": 行き先メニューの番号（0 から）}    シーギャロップ号で渡る
  {"op": "boulder", "map", "targets": [[x, y], ...]}    かいりきで岩を床のスイッチ・穴に入れる（解き方はその場で探す）
出力の各手順は autoplay（Runner.run_op）がそのまま使う形（state_before / expect_after つき）
"""
import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from common.paths import DATA, LOGS  # noqa: E402
from controller.pad import DryRunPad  # noqa: E402
from controller.runner import Ctx, Runner, Stop, _dumps  # noqa: E402
from controller.virtual import VirtualGame  # noqa: E402
from navigation.gamestate import GameState  # noqa: E402
from navigation.world import World  # noqa: E402
from recognition.localize import Localizer  # noqa: E402
from recognition.screen import ScreenClassifier  # noqa: E402

ROUTES = DATA / "routes"
OUT = DATA / "story_replay" / "procedure_own.json"
DIRS = {(0, -1): "UP", (0, 1): "DOWN", (-1, 0): "LEFT", (1, 0): "RIGHT"}


def find_npc(w, script, mid=None):
    for m_id, m in w.maps.items():
        if mid and m_id != mid:
            continue
        for n in m.npcs:
            if n.get("script") == script:
                return m_id, n
    raise SystemExit(f"台本 {script} の人が見つからない")


MAPS_SRC = Path(__file__).resolve().parents[1] / "sources" / "pokefirered" / "data" / "maps"


def find_coord(w, script, x=None, y=None):
    for (mid, cx, cy), evs in w.coord_events.items():
        for e in evs:
            if e["script"] == script and (x is None or (cx, cy) == (x, y)):
                return mid, cx, cy
    raise SystemExit(f"座標イベント {script} が見つからない")


def resolve(r, w, g, runner, gs):
    """道のりの1手順 → Runner の手順（立つマス・向きを今の仮想ゲームの状態で決める）"""
    k = r["op"]
    base = {k_: r[k_] for k_ in ("note", "answers", "battle", "gift_mon", "static_encounter", "catch_static", "wild_fight", "warp_map", "through") if k_ in r}
    base.setdefault("answers", [])
    base["answers"] = [a if isinstance(a, dict) else {"yes": bool(a), "text": ""} for a in base["answers"]]
    if k in ("talk_npc", "trainer_npc"):
        mid, n = find_npc(w, r["script"], r.get("map"))
        nx, ny = g.sim.npc_pos(mid, n)
        m = w.maps[mid]
        best = None
        for (dx, dy), face in DIRS.items():
            sx, sy = nx - dx, ny - dy          # 人から見て face と逆の側に立つ
            if not m.inside(sx, sy) or m.collision[sy, sx]:
                continue
            if runner.pos and runner.pos[0] == mid and (runner.pos[1], runner.pos[2]) == (sx, sy):
                return {"op": "talk", "target": "npc", "map": mid, "x": sx, "y": sy, "face": face, "script": r["script"], **base}
            p = runner.plan((mid, sx, sy), gs)
            if p.get("found"):
                cost = p.get("cost", len(p.get("steps", [])))
                if best is None or cost < best[0]:
                    best = (cost, sx, sy, face)
        if best is None:
            # カウンター越し（人の隣がカウンターなら、その向こうのマスから話しかけられる）
            for (dx, dy), face in DIRS.items():
                cx, cy, sx, sy = nx - dx, ny - dy, nx - 2 * dx, ny - 2 * dy
                if not (m.inside(sx, sy) and m.inside(cx, cy)) or m.collision[sy, sx]:
                    continue
                if w.bname.get(int(m.behavior[cy, cx]), "") != "MB_COUNTER":
                    continue
                p = runner.plan((mid, sx, sy), gs)
                if p.get("found"):
                    cost = p.get("cost", len(p.get("steps", [])))
                    if best is None or cost < best[0]:
                        best = (cost, sx, sy, face)
        if best is None:
            raise SystemExit(f"{r['script']} の隣に行けるマスが無い（{mid} {nx},{ny}。いまの位置 runner {runner.pos} / 仮想 {g.pos[:3]}）")
        _, sx, sy, face = best
        op = {"op": "talk", "target": "npc", "map": mid, "x": sx, "y": sy, "face": face, "script": r["script"], **base}
        if k == "trainer_npc":
            tids = n.get("trainer_ids") or []
            op["trainers"], op["battle"] = tids, tids
        return op
    if k == "mart":
        # 店員に話しかける位置（カウンター越し）を talk_npc と同じに決めて、買う手順にする
        op = resolve({**r, "op": "talk_npc"}, w, g, runner, gs)
        op["op"] = "mart"
        for k_ in ("item", "index", "price", "qty"):
            op[k_] = r[k_]
        return op
    if k == "sail":
        # 港の船員（talk_npc と同じに立つマスを決める）→ 行き先のメニューの choice 番目（0 から）
        op = resolve({**r, "op": "talk_npc"}, w, g, runner, gs)
        op["op"] = "sail"
        op["choice"] = r["choice"]
        return op
    if k == "boulder":
        # かいりきの岩押し（runner.boulder_puzzle）。解き方はその場の位置から探す
        mid, x, y = runner.pos
        if r.get("map") and r["map"] != mid:
            raise SystemExit(f"岩押し {r['map']} の前に {mid} にいる")
        op = {"op": "boulder", "map": mid, "x": x, "y": y, "targets": r.get("targets") or [], **base}
        if r.get("reach"):
            op["reach"] = r["reach"]
        # 床のスイッチの台本が立てる変数（チャンピオンロードの VAR_MAP_SCENE_*=100）を段階の状態にも入れる。
        # 入れないと、マップに入り直したとき OnLoad の call_if_ne が岩の壁を閉じた扱いに戻す
        # （2026-12-13 回復に戻って 1F に入り直し、開いたはずの (12,14) を通れず「経路なし」になった）
        vs = dict(r.get("vars_set") or {})
        if not vs:
            from parsers.scripts import parse_scripts
            labels = parse_scripts()
            for tx, ty in r.get("targets") or []:
                for ev in w.coord_events.get((mid, tx, ty), []):
                    for c, a in (labels.get(ev["script"]) or {}).get("cmds", []):
                        if c == "setvar" and len(a) >= 2 and a[0].startswith("VAR_") and not a[0].startswith("VAR_TEMP_"):
                            vs[a[0]] = int(a[1], 0)
        if vs:
            op["vars_set"] = vs
        return op
    if k == "dex_gate":
        mid, x, y = runner.pos
        return {"op": "dex_gate", "map": mid, "x": x, "y": y, "n": r["n"], "maps": r.get("maps", []), **base}
    if k == "talk_bg":
        # 調べるもの（看板・シルフの扉など。bg_events）: 隣の行けるマスに立ってそちらを向く
        mid = r["map"]
        m = w.maps[mid]
        mj = json.loads((MAPS_SRC / m.header["name_en"] / "map.json").read_text(encoding="utf-8"))
        spots = [(b["x"], b["y"]) for b in mj.get("bg_events", []) if b.get("script") == r["script"]
                 and ("at" not in r or [b["x"], b["y"]] == list(r["at"]))]     # 同じ台本が複数（屋敷の像）なら at で選ぶ
        if not spots:
            raise SystemExit(f"{mid} に調べるもの {r['script']} が無い")
        best = None
        for bx, by in spots:
            for (dx, dy), face in DIRS.items():
                sx, sy = bx - dx, by - dy
                if (sx, sy) in spots or not m.inside(sx, sy) or m.collision[sy, sx]:
                    continue
                if "stand" in r and [sx, sy] != list(r["stand"]):
                    continue        # 押したあとに閉じ込められない側に立つ（屋敷の像）
                pl = runner.plan((mid, sx, sy), gs)
                if pl.get("found"):
                    cost = pl.get("cost", len(pl.get("steps", [])))
                    if best is None or cost < best[0]:
                        best = (cost, sx, sy, face)
        if best is None:
            why = []
            for bx, by in spots[:1]:
                for (dx, dy), face in DIRS.items():
                    sx, sy = bx - dx, by - dy
                    if m.inside(sx, sy) and not m.collision[sy, sx] and (sx, sy) not in spots:
                        pl = runner.plan((mid, sx, sy), gs)
                        why.append(((sx, sy), pl.get("reason"), (pl.get("blocking_npc_candidates") or [])[:2]))
            raise SystemExit(f"{r['script']} の隣に行けるマスが無い（{mid} {spots}。いまの位置 {runner.pos}。{why}）")
        _, sx, sy, face = best
        return {"op": "talk", "target": "sign", "map": mid, "x": sx, "y": sy, "face": face, "script": r["script"], **base}
    if k == "talk":
        return {"op": "talk", "target": r.get("target", "npc"), "map": r["map"], "x": r["x"], "y": r["y"],
                "face": r["face"], "script": r.get("script"), **base}
    if k == "step_on":
        mid, x, y = find_coord(w, r["script"], r.get("x"), r.get("y"))
        return {"op": "step_on", "map": mid, "x": x, "y": y, "script": r["script"], **base}
    if k == "goto_event":
        return {"op": "goto_event", "map": r["map"], "x": r["x"], "y": r["y"], "warp_map": r["warp_map"], **base}
    if k in ("goto", "enter"):
        return {"op": k, "map": r["map"], "x": r["x"], "y": r["y"], **base}
    if k == "field_move":
        mid, x, y = (r["map"], r["x"], r["y"]) if "map" in r else runner.pos
        return {"op": "field_move", "map": mid, "x": x, "y": y, **{k_: v for k_, v in r.items() if k_ not in ("op", "map", "x", "y")}, **base}
    if k == "elevator":
        return {"op": "elevator", "map": r["map"], "x": r["x"], "y": r["y"], "face": r["face"], "dest": r["dest"],
                "from_index": r["from_index"], "to_index": r["to_index"], **base}
    if k == "ice_fall":
        return {"op": "ice_fall", "map": r["map"], "x": r["x"], "y": r["y"], "off": r["off"], "to": r["to"], **base}
    if k == "hall_of_fame":
        mid, x, y = runner.pos
        return {"op": "hall_of_fame", "map": mid, "x": x, "y": y, **{k_: v for k_, v in r.items() if k_ != "op"}, **base}
    if k in ("vermilion_trash", "teach_hm"):
        # 実機では画面を読みながら進める特別な手順（runner）。位置は書いたまま
        return {"op": k, "map": r["map"], "x": r["x"], "y": r["y"], **{k_: v for k_, v in r.items() if k_ not in ("op",)}, **base}
    raise SystemExit(f"知らない手順 {k}")


def start_from_procedure():
    """junari の手順の最後（story11 の終わり）の位置と状態"""
    proc = json.loads((DATA / "story_replay" / "procedure.json").read_text(encoding="utf-8"))
    last = proc["stages"][-1]
    op = last["ops"][-1]
    return proc["snapshots"][op["state_before"]], op["expect_after"][:3], last["stage"]


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--routes", default="", help="道のりの名前（カンマ区切り）。空なら data/routes/ の全部")
    ap.add_argument("--allow-gift", action="store_true")
    ap.add_argument("--resume", default="", help="この段階から作り直す（前の段階は procedure_own.json のものを使う。速い）")
    a = ap.parse_args(argv)
    files = sorted(ROUTES.glob("*.json"))
    if a.routes:
        want = a.routes.split(",")
        files = [f for f in files if f.stem in want]
    snap0, pos0, after = start_from_procedure()
    w, loc = World(), Localizer()
    kept, snaps_prev = [], []
    if a.resume:
        prev = json.loads(OUT.read_text(encoding="utf-8"))
        names = [s_["stage"] for s_ in prev["stages"]]
        if a.resume in names:
            k = names.index(a.resume)
            kept, snaps_prev = prev["stages"][:k], prev["snapshots"]
            rs = prev["stages"][k]
            snap0, pos0 = snaps_prev[rs["state_start"]], rs["start"][:3]
        else:
            # まだ無い段階: 最後の段階の終わりから続ける
            kept, snaps_prev = prev["stages"], prev["snapshots"]
            if "state_end" not in kept[-1]:
                raise SystemExit(f"{a.resume} は procedure_own.json に無く、最後の段階の終わりの状態も無い（{names}）")
            snap0, pos0 = snaps_prev[kept[-1]["state_end"]], kept[-1]["end"]
        if not all(s_.get("replay_ok") for s_ in kept):
            raise SystemExit("前の段階に通らなかったものがある")
        after = kept[-1]["stage"] if kept else after
        done = {s_["stage"] for s_ in kept}
        files = [f for f in files if json.loads(f.read_text(encoding="utf-8"))["stage"] not in done]
    g = VirtualGame(w, GameState.from_json(_dumps(snap0)), list(pos0), localizer=loc)
    LOGS.mkdir(exist_ok=True)
    pad = DryRunPad(g, log_path=LOGS / "route_build.jsonl")
    lines = []

    def log(msg):
        print(msg, flush=True)
        lines.append(msg)
    runner = Runner(w, pad, g, loc, ScreenClassifier(), log=log, sleep=lambda t: None, settle=0.0, dry_run=True)
    runner.wait_field(Ctx(), prior=[pos0[0]])
    snaps, ids, stages = list(snaps_prev), {}, list(kept)
    for i_, sn in enumerate(snaps):
        ids.setdefault(GameState.from_json(_dumps(sn)).to_json(), i_)
    for s_ in kept:
        for op_ in s_["ops"]:
            if op_["op"] == "teach_hm" and op_.get("move"):
                runner.assume_moves.add(op_["move"])

    def sid(js):
        if js not in ids:
            ids[js] = len(snaps)
            snaps.append(json.loads(js))
        return ids[js]
    ok = True
    for f in files:
        route = json.loads(f.read_text(encoding="utf-8"))
        name = route["stage"]
        start = list(g.pos[:3]) + [3, False]
        st0 = sid(g.sim.gs.to_json())
        ops = []
        log(f"== {name}（{f.name}）開始 {g.pos[:3]}")
        try:
            for i, r in enumerate(route["ops"]):
                js = g.sim.gs.to_json()
                gs = GameState.from_json(js)
                op = resolve(r, w, g, runner, gs)
                op["state_before"] = sid(js)
                log(f"[{name} {i}] {op['op']} {op['map']} ({op['x']},{op['y']}) {op.get('script') or ''}")
                if any(not x_["yes"] for x_ in op.get("answers", [])):
                    # いいえ と答える手順（グレンジムのクイズ）: 仮想ゲームの はい/いいえ も手順の答えに合わせる（既定は はい）
                    g.sim.yesno = [int(x_["yes"]) for x_ in op["answers"]]
                try:
                    runner.run_op(op, gs, allow_gift=a.allow_gift)
                finally:
                    g.sim.yesno = []
                if runner.pos and runner.pos[0] != g.pos[0]:
                    # 台本のワープで別のマップへ移された（フジ老人など）。実機の位置合わせで先に調べるマップを手順に書く
                    op["warp_map"] = g.pos[0]
                    log(f"  台本で {g.pos[0]} へ移った（位置合わせは {runner.pos} と読んだ）。手順に warp_map を書いて読み直す")
                    runner.pos = None
                    runner.wait_field(Ctx(), prior=[g.pos[0]], expect=tuple(g.pos[:3]))
                if op["op"] == "teach_hm" and op.get("move"):
                    runner.assume_moves.add(op["move"])
                if op["op"] in ("sail", "goto_event") and runner.pos and runner.pos[0] == g.pos[0]:
                    op["warp_map"] = g.pos[0]          # 着く港は見た目が同じ（実機の位置合わせで先に調べる）
                if op.get("script") in ("EventScript_CutTree", "EventScript_RockSmash") and r.get("op") == "talk_npc":
                    # 仮想ゲームは手持ちの技を知らない（checkpartymove が分からない）。実機では いあいぎり で消える
                    _, n_ = find_npc(w, op["script"], op["map"]) if False else (None, None)
                    for n2 in w.maps[op["map"]].npcs:
                        if n2.get("script") == op["script"] and n2.get("flag") and n2["flag"] != "0":
                            nx_, ny_ = g.sim.npc_pos(op["map"], n2)
                            if abs(nx_ - op["x"]) + abs(ny_ - op["y"]) == 1:
                                g.sim.gs.flags.add(n2["flag"])
                                log(f"  （仮想ゲーム）{op['script']} の {nx_},{ny_} を消した（{n2['flag']}）")
                for f_ in gs.flags - g.sim.gs.flags:
                    if f_.startswith("FLAG_FOUND_BOTH_VERMILION"):
                        g.sim.gs.flags.add(f_)          # 特別な手順が状態に足したもの（仮想ゲームにも反映）
                m = w.maps[g.pos[0]]
                if os.environ.get("ROUTE_DEBUG"):
                    log(f"  → {g.pos[:3]} 不確定 {g.sim.uncertain[-2:]} 変数 {[(k, v) for k, v in g.sim.gs.vars.items() if 'TOWER' in k or 'ISLAND' in k]} 旗 {sorted(f for f in g.sim.gs.flags if 'SILPH' in f)} 置き換え {dict(g.sim.metatile_coll)}")
                op["expect_after"] = list(g.pos[:3]) + [int(m.elevation[g.pos[2], g.pos[1]]), False]
                ops.append(op)
        except Stop as e:
            log(f"停止: {e}（仮想 {g.pos} 画面 {g.mode} 波乗り {g.sim.state.surf} 直近の入力 {runner.trace[-6:]}）")
            try:
                import cv2
                cv2.imwrite(str(LOGS / "route_build_stop.png"), g.frame())     # 止まったときの仮想ゲームの画面（調べる用）
            except Exception:
                pass
            ok = False
        stages.append({"stage": name, "start": start, "state_start": st0, "ops": ops, "replay_ok": ok,
                       "own": True, "after": after, "state_end": sid(g.sim.gs.to_json()), "end": list(g.pos[:3])})
        after = name
        if not ok:
            break
    out = {"stages": stages, "snapshots": snaps,
           "note": "自分で書いた道のり（data/routes）を仮想ゲームで通して作った手順。scripts/route_build.py"}
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    log(f"書いた: {OUT}（段階 {len(stages)}、状態 {len(snaps)}、すべて通った {ok}、仮想ゲームの誤り {g.errors}）")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
