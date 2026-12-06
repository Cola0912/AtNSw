"""道具の回収だけを行う。既定は DRY_RUN（仮想ゲーム）。

  python scripts/collect_items.py --maps MAP_PALLET_TOWN_RIVALS_HOUSE --state story3:2 \
      --start MAP_PALLET_TOWN_PROFESSOR_OAKS_LAB,6,4,UP           # 仮想ゲームで検証
  python scripts/collect_items.py --maps MAP_PALLET_TOWN_RIVALS_HOUSE --state story3:2 --real --allow-real

--state: ゲーム状態として使う手順の位置（段階:手順番号。その手順の直前の状態）。経路探索の NPC の出現と、
         もらえる道具の条件に使う。
取った道具は data/story_replay/collected.json に記録し、2回目は取らない。
"""
import argparse
import datetime
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from common.paths import DATA, LOGS  # noqa: E402
from controller.pad import DryRunPad, RealPad  # noqa: E402
from controller.runner import Runner, Stop, _dumps  # noqa: E402
from navigation.gamestate import GameState  # noqa: E402
from navigation.world import World  # noqa: E402
from recognition.localize import Localizer  # noqa: E402
from recognition.screen import ScreenClassifier  # noqa: E402


def state_at(proc, spec):
    st, _, i = spec.partition(":")
    stage = [s for s in proc["stages"] if s["stage"] == st][0]
    i = int(i or 0)
    idx = stage["ops"][i]["state_before"] if i < len(stage["ops"]) else stage["ops"][-1]["state_before"]
    return GameState.from_json(_dumps(proc["snapshots"][idx]))


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--maps", required=True, help="回収するマップ（カンマ区切り、この順に回る）")
    ap.add_argument("--state", required=True)
    ap.add_argument("--start", help="仮想ゲームの開始位置 MAP,x,y,向き")
    ap.add_argument("--real", action="store_true")
    ap.add_argument("--allow-real", action="store_true")
    ap.add_argument("--cam", type=int, default=int(os.environ.get("AUTONSW_CAM", 3)))
    ap.add_argument("--port", default="COM4")
    a = ap.parse_args(argv)
    proc = json.loads((DATA / "story_replay" / "procedure.json").read_text(encoding="utf-8"))
    gs = state_at(proc, a.state)
    w, loc, cls = World(), Localizer(), ScreenClassifier()
    LOGS.mkdir(exist_ok=True)
    mode = "real" if a.real else "dry"
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    logf = LOGS / f"collect_{mode}_{stamp}.jsonl"
    lines = []

    def log(msg):
        print(msg, flush=True)
        lines.append(msg)

    game = None
    if not a.real:      # 仮想ゲームの回収は、実機の記録と混ぜない
        import navigation.items as items
        items.COLLECTED = LOGS / "collected_dry.json"
        items.COLLECTED.unlink(missing_ok=True)
    if a.real:
        if not a.allow_real:
            sys.exit("実機は --allow-real を付けたときだけ動かす")
        from autoplay import RealSource
        src = RealSource(a.cam)
        pad = RealPad(a.port, allow_real=True)
        runner = Runner(w, pad, src, loc, cls, log=log, dry_run=False)
    else:
        from controller.virtual import VirtualGame
        m, x, y, face = a.start.split(",")
        game = VirtualGame(w, GameState.from_json(gs.to_json()), [m, int(x), int(y)], facing=face, localizer=loc)
        pad = DryRunPad(game, log_path=logf)
        src = game
        runner = Runner(w, pad, src, loc, cls, log=log, sleep=lambda t: None, settle=0.0, dry_run=True)
    got, stopped = [], None
    try:
        for mid in a.maps.split(","):
            log(f"[道具] {mid}")
            got += runner.collect_items(mid, gs)
    except Stop as e:
        stopped = str(e)
        log(f"停止: {e}")
        if runner.text.history:
            log("最近の画面の文: " + " / ".join(runner.text.recent(8)))
    finally:
        pad.close()
        if a.real:
            src.close()
    summary = {"mode": mode, "got": got, "stopped": stopped, "end": list(runner.pos) if runner.pos else None,
               "presses": len(runner.trace)}
    if game is not None:
        summary["virtual_errors"] = game.errors
        summary["virtual_events"] = game.events[-10:]
    (LOGS / f"collect_{mode}_{stamp}_summary.json").write_text(
        json.dumps({**summary, "log": lines}, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=1, default=str))


if __name__ == "__main__":
    main()
