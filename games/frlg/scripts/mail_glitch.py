"""メールバグ（？？？のメール）を起こす（実機）。8 ばんどうろの ふたご エリとアン の 2 マス下に立ち、手持ちを並べてから使う。

  python scripts/mail_glitch.py --state own19_silph:15 --proc procedure_own.json --real --allow-real

手順（data/research/ace_plan.md、controller/mail_glitch.py）:
  1. 手持ちの記録（party.json）で、1 番目 オボンのみを持ったバタフリー・2 番目 カモネギ（はたきおとす）・
     3 番目 レトロメールを持ったバリヤード（リサイクル）になっているか確かめる（違えば止まる）
  2. レポートを書く（2026-12-09 ユーザー「任意コード実行をする際には安全のために直前にセーブをして」。メールバグも同じ）
  3. 上へ 1 歩（双子の視線 1 マスに入る）→ ダブルバトル。controller/mail_glitch.py の手順で戦う
  4. 結果を data/research/mail_glitch.json に足す。成功の確かめ（バリヤードがメールを持っていない）は手持ち画面で別に行う
--no-save でレポートを書かない（同じ所からやり直すとき）。
"""
import argparse
import datetime
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from battle.brain import load_party  # noqa: E402
from common.paths import DATA  # noqa: E402
from controller.pad import RealPad  # noqa: E402
from controller.runner import Ctx, Runner, Stop, add_defeated_extra  # noqa: E402
from controller.mail_glitch import MailGlitchBattle  # noqa: E402
from collect_items import state_at  # noqa: E402
from navigation.world import World  # noqa: E402
from recognition.localize import Localizer, to_gba  # noqa: E402
from recognition.screen import ScreenClassifier  # noqa: E402

SPOT = ("MAP_ROUTE8", 40, 5)          # ふたご（40,3・41,3、下向き・視線 1）の 2 マス下。上へ 1 歩で視線に入る
TRAINER = "TRAINER_TWINS_ELI_ANNE"
LOG = DATA / "research" / "mail_glitch.json"
NEED = [("SPECIES_BUTTERFREE", "ITEM_SITRUS_BERRY"), ("SPECIES_FARFETCHD", None), ("SPECIES_MR_MIME", "ITEM_RETRO_MAIL")]


class _Done(Exception):
    pass


def check_party():
    p = load_party()
    bad = []
    for i, (sp, item) in enumerate(NEED):
        if i >= len(p) or p[i].get("species") != sp:
            bad.append(f"{i + 1} 番目が {sp} でない（記録 {p[i].get('species') if i < len(p) else None}）")
        elif item and p[i].get("item") != item:
            bad.append(f"{i + 1} 番目の {sp} が {item} を持っていない（記録 {p[i].get('item')}）")
    return bad


def save_report(r, log):
    """START → レポート →「かきこみますか?」はい →（「うわがき」はい）→「のこした」を待って B で閉じる。画面の文を読んで押す"""
    from recognition import menus, ocr

    def gba():
        return to_gba(r.src.frame())

    def dialog():
        return "".join(l["text"] for l in ocr.read_box(gba(), "dialog") if l["text"])

    r.press("PLUS")
    time.sleep(0.8)
    for _ in range(8):
        sm = menus.start_menu(gba())
        if sm is None:
            raise Stop("START メニューが開かない")
        if sm["cursor_text"] == "レポート":
            break
        r.press("DOWN")
        time.sleep(0.3)
    else:
        raise Stop("START メニューで レポート に合わせられない")
    r.press("A")
    time.sleep(1.5)
    t = dialog()
    asked = 0
    for _ in range(60):
        if ("かきこみますか" in t or "かいても" in t or "うわがき" in t) and asked < 3:
            log(f"  レポート: {t} → はい")
            r.press("A")
            time.sleep(1.5)
            asked += 1
        elif "のこした" in t:
            break
        else:
            time.sleep(0.5)
        t = dialog()
    else:
        raise Stop(f"レポートを書き終えた文が読めない（最後に読んだ文: {t!r}）")
    log(f"  レポート: {t}")
    r.press("B")
    time.sleep(1.2)
    r.press("B")
    time.sleep(1.0)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--state", required=True)
    ap.add_argument("--proc", default="procedure_own.json")
    ap.add_argument("--no-save", action="store_true")
    ap.add_argument("--resume", action="store_true", help="戦闘の途中（コマンドを選ぶ画面）から続ける。レポートは書かない")
    ap.add_argument("--slept", default="", help="--resume のとき、もう眠らせた相手の位置（L,R）")
    ap.add_argument("--real", action="store_true")
    ap.add_argument("--allow-real", action="store_true")
    ap.add_argument("--cam", type=int, default=int(os.environ.get("AUTONSW_CAM", 3)))
    a = ap.parse_args(argv)
    if not (a.real and a.allow_real):
        sys.exit("実機専用（--real --allow-real）")
    bad = [] if a.resume else check_party()
    if bad:
        sys.exit("手持ちの並び・持ち物が違う: " + " / ".join(bad))

    def log(s):
        print(s, flush=True)
    proc = json.loads((DATA / "story_replay" / a.proc).read_text(encoding="utf-8"))
    gs = state_at(proc, a.state)
    from autoplay import RealSource
    src = RealSource(a.cam)
    pad = RealPad("COM4", allow_real=True)
    r = Runner(World(), pad, src, Localizer(), ScreenClassifier(), log=log, dry_run=False)
    r.pos = SPOT
    script = MailGlitchBattle(log)
    rec = {"t": datetime.datetime.now().isoformat(timespec="seconds"), "trainer": TRAINER,
           "saved": not (a.no_save or a.resume), "resume": a.resume}
    script.slept = {x for x in a.slept.split(",") if x}
    try:
        if a.resume:
            r.double_script = script
            r.trainer_hint = TRAINER
            r.evolve_ok = False
            ctx = Ctx(battle="trainer")
            r.wait_field(ctx, prior=[SPOT[0]], settle_s=1.0)
            raise _Done()
        r.wait_field(Ctx(), prior=[SPOT[0]])
        if tuple(r.pos) != SPOT:
            log(f"  {SPOT} に立っていない（{r.pos}）。歩いて行く")
            r.goto(SPOT, gs, Ctx())
        if not a.no_save:
            save_report(r, log)
            r.wait_field(Ctx(), prior=[SPOT[0]])
        r.double_script = script
        r.trainer_hint = TRAINER
        r.evolve_ok = False
        ctx = Ctx(battle="trainer")
        r.face("UP")
        log("  上へ 1 歩（双子の視線に入る）")
        r.press("UP", ms=160)
        r.wait_field(ctx, prior=[SPOT[0]], settle_s=1.0)
        rec["result"] = script.result
        rec["phase"] = script.phase
        rec["end_pos"] = list(r.pos) if r.pos else None
        if r.pos and r.pos[0] == SPOT[0]:
            add_defeated_extra(TRAINER)
            rec["won"] = True
        log(f"メールバグの戦闘が終わった: {script.result}（段階 {script.phase}、位置 {r.pos}）")
    except _Done:
        rec["result"] = script.result
        rec["phase"] = script.phase
        rec["end_pos"] = list(r.pos) if r.pos else None
        if r.pos and r.pos[0] == SPOT[0]:
            add_defeated_extra(TRAINER)
            rec["won"] = True
        log(f"メールバグの戦闘が終わった: {script.result}（段階 {script.phase}、位置 {r.pos}）")
    except Stop as e:
        rec["stop"] = str(e)
        rec["result"] = script.result
        rec["phase"] = script.phase
        log(f"停止: {e}")
        if r.text.history:
            log("最近の画面の文: " + " / ".join(r.text.recent(10)))
    finally:
        hist = json.loads(LOG.read_text(encoding="utf-8")) if LOG.exists() else {"attempts": []}
        hist.setdefault("attempts", []).append(rec)
        LOG.parent.mkdir(parents=True, exist_ok=True)
        LOG.write_text(json.dumps(hist, ensure_ascii=False, indent=1), encoding="utf-8")
        pad.close()
        src.close()


if __name__ == "__main__":
    main()
