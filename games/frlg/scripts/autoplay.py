"""ストーリーの自動進行。既定は DRY_RUN（仮想ゲームで動かす。実機には触れない）。

  python scripts/autoplay.py --stages story1-story3 --allow-gift      # 仮想ゲームで通しの検証
  python scripts/autoplay.py --real --allow-real --stages story2 --start-op 0   # 実機（ユーザーの確認を取ってから）

実機モード:
- カメラは OBS 仮想カメラ（AUTONSW_CAM、既定 3）、コントローラは COM4 の PABotBase2
- レポートは書かない。ポケモンをもらう手順・固定シンボル・野生戦では止まる
- 入力は logs/autoplay_*.jsonl に記録する
"""
import argparse
import datetime
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from common.paths import DATA, LOGS  # noqa: E402
from controller.pad import DryRunPad, RealPad, AUTONSW  # noqa: E402
from controller.runner import Runner, Stop, _dumps  # noqa: E402
from navigation.gamestate import GameState  # noqa: E402
from navigation.world import World  # noqa: E402
from recognition.localize import Localizer  # noqa: E402
from recognition.screen import ScreenClassifier  # noqa: E402


def pick(stages, spec):
    names = [s["stage"] for s in stages]
    a, _, b = spec.partition("-")
    i = names.index(a)
    j = names.index(b) if b else i
    return stages[i:j + 1]


class RealSource:
    def __init__(self, index):
        if str(AUTONSW) not in sys.path:
            sys.path.insert(0, str(AUTONSW))
        from capture import Capture
        self.cap = Capture(index)

    def frame(self):
        return self.cap.frame(max_age=0.15)

    def close(self):
        self.cap.close()


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--stages", default="story1-story3")
    ap.add_argument("--start-op", type=int, default=0)
    ap.add_argument("--last-op", type=int, default=None, help="最後の段階はこの手順番号で終える")
    ap.add_argument("--allow-gift", action="store_true", help="ポケモンをもらう手順も実行する（DRY_RUN の検証用）")
    ap.add_argument("--collect", action="store_true", help="手順の合間に、いるマップの道具を集める")
    ap.add_argument("--real", action="store_true")
    ap.add_argument("--allow-real", action="store_true")
    ap.add_argument("--cam", type=int, default=int(os.environ.get("AUTONSW_CAM", 3)))
    ap.add_argument("--port", default="COM4")
    ap.add_argument("--where", help="いまいるマップ（最初の位置推定で先に調べる）")
    a = ap.parse_args(argv)
    proc = json.loads((DATA / "story_replay" / "procedure.json").read_text(encoding="utf-8"))
    stages = pick(proc["stages"], a.stages)
    snaps = proc["snapshots"]
    w = World()
    loc = Localizer()
    cls = ScreenClassifier()
    LOGS.mkdir(exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    mode = "real" if a.real else "dry"
    logf = LOGS / f"autoplay_{mode}_{stamp}.jsonl"
    lines = []

    def log(msg):
        print(msg)
        lines.append(msg)

    game = None
    if not a.real:      # 仮想ゲームの道具回収は、実機の記録と混ぜない
        import navigation.items as items
        items.COLLECTED = LOGS / "collected_dry.json"
        items.COLLECTED.unlink(missing_ok=True)
    if a.real:
        if not a.allow_real:
            sys.exit("実機は --allow-real を付けたときだけ動かす")
        src = RealSource(a.cam)
        pad = RealPad(a.port, allow_real=True)
        runner = Runner(w, pad, src, loc, cls, log=log, dry_run=False)
    else:
        from controller.virtual import VirtualGame
        s0 = stages[0]
        op0 = s0["ops"][a.start_op] if a.start_op else None
        gs = GameState.from_json(_dumps(snaps[op0["state_before"] if op0 else s0["state_start"]]))
        start = s0["start"] if not op0 else None
        if op0:   # 途中の手順から始めるときは、その直前の手順の終了位置から
            prev = s0["ops"][a.start_op - 1]["expect_after"]
            start = prev
        game = VirtualGame(w, gs, start, localizer=loc)
        pad = DryRunPad(game, log_path=logf)
        src = game
        runner = Runner(w, pad, src, loc, cls, log=log, sleep=lambda t: None, settle=0.0, dry_run=True)
    t0 = time.monotonic()
    summary = {"mode": mode, "stages": [], "stopped": None, "battles": [], "ev_mon_battles": []}
    # 努力値を数えているポケモン（リザード）が戦闘に出たかを記録する。autoplay は努力値を数えないので、
    # 出たときは記録に残して、あとで努力値の記録（ev_tally.json）を手で直せるようにする
    from battle.brain import species_of
    try:
        ev_mon = json.loads((DATA / "story_replay" / "ev_tally.json").read_text(encoding="utf-8")).get("mon")
    except (OSError, ValueError):
        ev_mon = None
    ev_line = set()             # 進化前の名前も含める（文で読んだ名前が進化前のことがある）
    if ev_mon:
        from battle.data import evolutions
        evo = evolutions()
        ev_line, grew = {ev_mon}, True
        while grew:
            n0 = len(ev_line)
            ev_line |= {s_ for s_, lst in evo.items() for _, _, to in lst if to in ev_line}
            ev_line |= {to for s_ in list(ev_line) for _, _, to in evo.get(s_, [])}
            grew = len(ev_line) > n0

    def on_battle_end(kind, seen, opp):
        b = {"kind": kind, "seen": seen, "opp": opp, "pos": list(runner.pos) if runner.pos else None,
             "t": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")}
        summary["battles"].append(b)
        if ev_line & {species_of(x) for x in seen}:
            summary["ev_mon_battles"].append(b)
            log(f"  注意: {ev_mon} が戦闘に出た（相手 {opp}）。autoplay は努力値を数えないので、あとで記録を直す")
    runner.on_battle_end = on_battle_end
    try:
        if a.where:
            from controller.runner import Ctx
            runner.wait_field(Ctx(), prior=[a.where])
        for k, st in enumerate(stages):
            n0 = len(runner.trace)
            last = a.last_op if k == len(stages) - 1 else None
            res = runner.run_stage(st, snaps, start_op=a.start_op if k == 0 else 0, allow_gift=a.allow_gift,
                                   stop_after=last, collect=a.collect)
            end_ok = None
            if game is not None:
                exp = st["ops"][-1]["expect_after"][:3] if st["ops"] else None
                end_ok = exp is not None and game.pos[:3] == exp
            summary["stages"].append({"stage": st["stage"], "ops": len(res), "presses": len(runner.trace) - n0,
                                      "end": list(runner.pos) if runner.pos else None, "end_matches_replay": end_ok})
            log(f"== {st['stage']} 完了: 手順 {len(res)} 入力 {len(runner.trace) - n0} 終了位置 {runner.pos}"
                + ("" if end_ok is None else f" 再生と一致 {end_ok}"))
    except Stop as e:
        summary["stopped"] = str(e)
        log(f"停止: {e}")
        if runner.text.history:
            log("最近の画面の文: " + " / ".join(runner.text.recent(8)))
    finally:
        pad.close()
        if a.real:
            src.close()
    summary["seconds"] = round(time.monotonic() - t0, 1)
    summary["presses"] = len(runner.trace)
    summary["wild"] = runner.wild_log
    if game is not None:
        summary["virtual_errors"] = game.errors
        summary["virtual_events"] = len(game.events)
    out = LOGS / f"autoplay_{mode}_{stamp}_summary.json"
    out.write_text(json.dumps({**summary, "log": lines}, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
