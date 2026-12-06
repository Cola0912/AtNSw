"""再生年表から自動進行の手順を作る（data/story_replay/procedure.json）。
元スクリプト由来の派生データなので、ローカルにだけ置き、頒布しない。
使い方: python scripts/build_procedure.py [--stages story0-story11]"""
import argparse, json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from common.paths import DATA  # noqa: E402
from navigation.world import World  # noqa: E402
from simulation.procedure import build  # noqa: E402
sys.path.insert(0, str(Path(__file__).resolve().parent))
from replay_story import stage_list  # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--stages", default="story0-story11", help="ラベル照合が合っている範囲だけにする")
    a = ap.parse_args(argv)
    d = DATA / "story_replay"
    acts = json.loads((d / "actions.json").read_text(encoding="utf-8"))
    names = stage_list(acts["stories"], a.stages)
    first = stage_list(acts["stories"], "")[0]
    if names[0] != first:   # 途中の段階からでも、状態をそろえるため最初から再生する
        names = stage_list(acts["stories"], f"{first}-{names[-1]}")
    res = build(World(), acts, names)
    (d / "procedure.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    for s in res["stages"]:
        kinds = {}
        for o in s["ops"]:
            kinds[o["op"]] = kinds.get(o["op"], 0) + 1
        menu = sum(1 for o in s["ops"] if o.get("menu"))
        print(f"{s['stage']}: {len(s['ops'])} 手順 {kinds} 買い物 {menu} 再生 {'OK' if s['replay_ok'] else 'NG'}")
    print(f"GameState スナップショット {len(res['snapshots'])} 件")


if __name__ == "__main__":
    main()
