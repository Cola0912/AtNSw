"""ジュナリ氏スクリプトから抽出した操作列（data/story_replay/actions.json）を再生し、ストーリー年表を作る。

出力（すべてローカル。元スクリプトのライセンスにより頒布しない）
- data/story_replay/replay.json        年表・統計・ラベル照合
- data/story_replay/npc_interactions.csv  段階ごとの話しかけ・イベント・トレーナー戦と、それで変わったフラグ/VAR
- data/story_replay/states/<段階>.json  段階終了時の GameState（route.py --state で使える）。ラベル照合が7割未満になった段階以降は出さない
- logs/story_replay_summary.txt        数値だけの要約（元スクリプトの文字列は含めない）

使い方:
  python scripts/import_junari_story.py <FRLG_Auto_Story.py のパス>   # 先に抽出
  python scripts/replay_story.py [--stages story0-story11] [--warp-blackout 秒]
"""
import argparse
import csv
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from common.paths import DATA, LOGS  # noqa: E402
from navigation.world import World  # noqa: E402
from simulation.fieldsim import Sim  # noqa: E402
from simulation.replay import Replayer  # noqa: E402


def stage_list(stories, spec):
    names = sorted([n for n in stories if n[5:].isdigit()], key=lambda n: int(n[5:]))
    if not spec:
        return names
    a, _, b = spec.partition("-")
    i = names.index(a)
    j = names.index(b) if b else i
    return names[i:j + 1]


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--stages", default="")
    ap.add_argument("--warp-blackout", type=float, default=None)
    ap.add_argument("--min-ratio", type=float, default=0.7)
    args = ap.parse_args(argv)
    d = DATA / "story_replay"
    acts = json.loads((d / "actions.json").read_text(encoding="utf-8"))
    names = stage_list(acts["stories"], args.stages)
    w = World()
    rp = Replayer(w, Sim(w, yesno_default=1), warp_blackout=args.warp_blackout)
    rp.start_new_game()
    states = d / "states"
    states.mkdir(parents=True, exist_ok=True)
    for f in states.glob("*.json"):
        f.unlink()
    per_stage = {}
    valid = True
    for name in names:
        st = acts["stories"][name]
        rp._event(name, {"line": st["line"]}, "stage_start")
        ok = rp.run_stage(name, st["actions"])
        rp._event(name, {"line": None}, "stage_end")
        chk = rp.check_labels()["per_stage"].get(name, {"ok": 0, "total": 0})
        ratio = chk["ok"] / chk["total"] if chk["total"] else 1.0
        valid = valid and ok and ratio >= args.min_ratio
        per_stage[name] = {"label_ok": chk["ok"], "label_total": chk["total"], "end": rp.pos(), "state_written": valid}
        if valid:
            s = rp.sim.state
            snap = json.loads(rp.sim.gs.to_json())
            snap["position"] = {"map": s.map_id, "x": s.x, "y": s.y, "elev": s.elev, "surf": s.surf}
            (states / f"{name}.json").write_text(json.dumps(snap, ensure_ascii=False, indent=1), encoding="utf-8")
        if not ok:
            break
    res = rp.result()
    res["per_stage"] = per_stage
    res["config"] = {"warp_blackout": args.warp_blackout, "stages": names, "min_ratio": args.min_ratio}
    (d / "replay.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    # 話しかけ・イベントの表
    with open(d / "npc_interactions.csv", "w", newline="", encoding="utf-8-sig") as f:
        wr = csv.writer(f)
        wr.writerow(["stage", "src_line", "kind", "map", "x", "y", "target", "script", "status", "changes"])
        for e in res["timeline"]:
            if not (e["kind"].startswith("talk:") or e["kind"] in ("event", "trainer", "sign")):
                continue
            info = e.get("info") or {}
            tgt = info.get("npc") or info.get("bg") or info.get("item") or info.get("behavior") or ""
            wr.writerow([e["stage"], e["line"], e["kind"], *e["pos"], json.dumps(tgt, ensure_ascii=False),
                         info.get("script", ""), info.get("status", ""), " ".join(info.get("changes", []))])
    # 数値だけの要約
    lines = ["ストーリー再生の要約（数値のみ）", f"段階: {names[0]}〜{names[-1]}  warp_blackout={args.warp_blackout}",
             "統計: " + json.dumps(res["stats"], ensure_ascii=False),
             f"見失い: {res['lost']['stage'] + ' 行' + str(res['lost']['line']) if res['lost'] else 'なし'}",
             "仮定: " + " / ".join(res["assumptions"]),
             f"不確定: {len(res['uncertain'])} 件", "段階ごとのラベル一致:"]
    for k, v in per_stage.items():
        lines.append(f"  {k}: {v['label_ok']}/{v['label_total']}  終了位置 {v['end']}  状態出力 {'あり' if v['state_written'] else 'なし'}")
    LOGS.mkdir(exist_ok=True)
    (LOGS / "story_replay_summary.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    return res


if __name__ == "__main__":
    main()
