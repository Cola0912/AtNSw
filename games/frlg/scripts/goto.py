"""指定の位置まで自動で歩き、必要なら向きを変えて A を押す（買い物など、手動操作の前の移動に使う）。

  python scripts/goto.py --to MAP_VIRIDIAN_CITY_MART,4,3 --face LEFT --state story4:3 --where MAP_VIRIDIAN_CITY --real --allow-real
  python scripts/goto.py --to MAP_SILPH_CO_7F,1,7 --face LEFT --proc procedure_own.json --state own19_silph:14 --cam 4 --real --allow-real
"""
import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from common.paths import DATA  # noqa: E402
from controller.pad import RealPad  # noqa: E402
from controller.runner import Ctx, Runner, Stop  # noqa: E402
from collect_items import state_at  # noqa: E402
from navigation.world import World  # noqa: E402
from recognition.localize import Localizer  # noqa: E402
from recognition.screen import ScreenClassifier  # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--to", required=True)
    ap.add_argument("--face")
    ap.add_argument("--press-a", action="store_true")
    ap.add_argument("--state", required=True)
    ap.add_argument("--proc", default="procedure.json", help="--state を探す手順のファイル（data/story_replay の中。自前の段階は procedure_own.json）")
    ap.add_argument("--where")
    ap.add_argument("--start", help="最後に分かっている位置 MAP,x,y（森の中など一致度が低い場所で、近くの候補を採るため）")
    ap.add_argument("--no-fly", action="store_true", help="そらをとぶ を使わない")
    ap.add_argument("--flags", default="", help="段階の状態に足すフラグ（カンマ区切り。段階を作っていない所を歩くとき）")
    ap.add_argument("--vars", default="", help="段階の状態に足す変数 NAME=値（カンマ区切り）")
    ap.add_argument("--real", action="store_true")
    ap.add_argument("--allow-real", action="store_true")
    ap.add_argument("--cam", type=int, default=int(os.environ.get("AUTONSW_CAM", 3)))
    a = ap.parse_args(argv)
    if not (a.real and a.allow_real):
        sys.exit("実機専用（--real --allow-real）")
    m, x, y = a.to.split(",")
    goal = (m, int(x), int(y))
    proc = json.loads((DATA / "story_replay" / a.proc).read_text(encoding="utf-8"))
    gs = state_at(proc, a.state)
    from controller.runner import load_flags_extra
    gs.flags |= load_flags_extra()
    gs.flags |= {f for f in a.flags.split(",") if f}
    for kv in filter(None, a.vars.split(",")):
        k_, _, v_ = kv.partition("=")
        gs.vars[k_] = int(v_, 0)
    from autoplay import RealSource
    src = RealSource(a.cam)
    pad = RealPad("COM4", allow_real=True)
    r = Runner(World(), pad, src, Localizer(), ScreenClassifier(), log=lambda s: print(s, flush=True), dry_run=False)
    if not a.no_fly:
        def fly_hook(moves, land):
            """そらをとぶ（autoplay と同じ。覚えているポケモンの先頭で、地図のカーソルを moves の通りに動かす）"""
            from battle.brain import load_party
            from party_tool import PartyTool, Stop as PartyStop
            party = load_party()
            slots = [i for i, p_ in enumerate(party) if "MOVE_FLY" in (p_.get("moves") or [])]
            if not slots:
                raise Stop("そらをとぶ を覚えているポケモンが記録に無い")
            try:
                PartyTool(r.src, r.pad, log=lambda s: print(s, flush=True)).fly(slots[0], moves)
            except PartyStop as e:
                raise Stop(f"そらをとぶ を使えない: {e}")
            print(f"  {party[slots[0]].get('species')} の そらをとぶ で {land[0]} へ", flush=True)
        r.fly_hook = fly_hook
    try:
        if a.start:
            sm, sx, sy = a.start.split(",")[:3]
            r.pos = (sm, int(sx), int(sy))
        r.wait_field(Ctx(), prior=[a.where or m])
        r.goto(goal, gs, Ctx())
        if a.face:
            r.face(a.face)
        if a.press_a:
            r.press("A")
        print("着いた", r.pos)
    except Stop as e:
        print("停止:", e)
        if r.text.history:
            print("最近の画面の文: " + " / ".join(r.text.recent(8)))
    finally:
        pad.close()
        src.close()


if __name__ == "__main__":
    main()
