"""努力値回収（草むらを行き来して、目的の努力値をくれる野生ポケモンだけ倒す）。既定は DRY_RUN。

  python scripts/ev_train.py --map MAP_ROUTE1 --state story3:2 --start MAP_ROUTE1,11,30,UP     # 仮想ゲーム
  python scripts/ev_train.py --map MAP_ROUTE1 --state story3:2 --real --allow-real               # 実機

- 倒すのは、努力値が --wanted（既定 すばやさ・とくこう）にだけ入る種類。それ以外は逃げる
- --catch を付けると、その種類は捕まえる（捕獲と努力値上げを並行する。両方そろうまで続ける）
- 先頭に育てる途中のポケモン（キャタピーなど）を置くと、努力値の相手では最初のターンに --main（ヒトカゲ）へ入れ替える
  （入れ替えは相手の行動より先なので攻撃を受けない。両方が場に出るので経験値を分ける）。--train-on の相手とは自分で戦う
  （トランセル・コクーンは かたくなる しか持たず、ダメージを受けない）。努力値は --main が場に出た戦闘だけ数える
- --catch-many の種類は出るたびに捕まえる（あとで個体値などで選ぶ）。SPECIES_PIKACHU:M のように性別を付けると、その性別だけ捕まえる。ボールは --ball-reserve 個（色違い用）残す。
  ボールの残りは --balls で与え、投げるたびに減らして ev_tally.json の balls に記録する。捕まえた性別は caught_log に記録する
- 倒した数から努力値を数え、data/story_replay/ev_tally.json に記録する（--target に届いたら終える）
- 色違い・種類が判定できない相手・戦闘中の判断が要る はい/いいえ（技を覚えるなど）では止まる
- 進化の画面は B でキャンセルする（ユーザーの方針）
- HPが減ったら、または先頭のポケモンの主力の攻撃技のPPが 2 以下になったら、近くのポケモンセンターで回復する。レポートは書かない
- 設定は data/run_settings.json（仮想ゲームは logs/run_settings_dry.json）でも変えられる。戦闘の合間に読み直すので、止めずに
  目標・逃げる相手・捕獲・覚えない技などを変えられる（キーは src/controller/run_settings.py）。ファイルがあれば起動の指定の上に重ねる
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
from common.paths import DATA, LOGS  # noqa: E402
from controller.pad import DryRunPad, RealPad  # noqa: E402
from controller.runner import Runner, Stop  # noqa: E402
from battle.brain import load_party, species_of, uid_of  # noqa: E402
from collect_items import state_at  # noqa: E402
from navigation.gamestate import GameState  # noqa: E402
from navigation.world import World  # noqa: E402
from parsers.species import STATS, load_ev_yields, wanted_only  # noqa: E402
from recognition.localize import Localizer  # noqa: E402
from recognition.screen import ScreenClassifier  # noqa: E402

TALLY = DATA / "story_replay" / "ev_tally.json"
EV_MAX_STAT, EV_MAX_TOTAL = 255, 510


def load_tally(path):
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return {"mon": "SPECIES_CHARMANDER", "ev": {s: 0 for s in STATS}, "defeated": [], "note": ""}


def add_ev(tally, yields):
    ev = tally["ev"]
    for s, v in yields.items():
        room = min(EV_MAX_STAT - ev[s], EV_MAX_TOTAL - sum(ev.values()))
        ev[s] += max(0, min(v, room))


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--map", default="MAP_ROUTE1")
    ap.add_argument("--state", default="story3:2")
    ap.add_argument("--target", default="Speed=252", help="例 Speed=252,SpAttack=252")
    ap.add_argument("--wanted", default="Speed,SpAttack")
    ap.add_argument("--max-battles", type=int, default=400)
    ap.add_argument("--mode", choices=("ev", "level", "catch"), default="ev",
                    help="ev: 努力値の目標まで / level: 全部と戦う（先頭のポケモンを育てる、--battles 回）/ catch: --catch の相手を待つ")
    ap.add_argument("--catch", default="", help="出たら止まる（捕まえる）種類。例 SPECIES_PIKACHU,SPECIES_CATERPIE")
    ap.add_argument("--no-catch-new", action="store_true",
                    help="図鑑に登録されていない（捕まえたことのない）種類も捕まえない。既定は捕まえる（ユーザーの方針 2026-12-06）")
    ap.add_argument("--catch-many", default="", help="出るたびに捕まえる種類（あとで個体を選ぶ）。:M / :F を付けるとその性別だけ。例 SPECIES_PIKACHU:M")
    ap.add_argument("--recatch", default="",
                    help="捕まえたことがあっても、この実行でもう1匹ずつ捕まえる種類（育て直し）。例 SPECIES_CATERPIE")
    ap.add_argument("--nature-ok", default="",
                    help="捕まえたらその場で性格を読む種類と、残す性格。例 SPECIES_PIKACHU=ひかえめ/おくびょう/がんばりや")
    ap.add_argument("--lead-after-catch", default="",
                    help="捕まえたら手持ちの先頭に並べ替える種類（経験値を分けて育てる）。例 SPECIES_CATERPIE")
    ap.add_argument("--balls", type=int, help="いまのモンスターボールの数（記録を上書き）。無ければ記録の値")
    ap.add_argument("--ball-reserve", type=int, default=5, help="--catch-many で投げずに残すボールの数（色違い用）")
    ap.add_argument("--main", default="SPECIES_CHARMANDER", help="努力値を入れる・主に戦うポケモン")
    ap.add_argument("--train-on", default="", help="先頭の育てるポケモン（キャタピーなど）が自分で戦う相手。例 SPECIES_KAKUNA,SPECIES_METAPOD")
    ap.add_argument("--flee", default="", help="必ず逃げる種類（例 毒を受けたくない SPECIES_WEEDLE）")
    ap.add_argument("--battles", type=int, default=10, help="level モードの戦闘回数")
    ap.add_argument("--heal-first", action="store_true", help="始める前にポケモンセンターで回復する")
    ap.add_argument("--read-party", action="store_true",
                    help="始める前に手持ち画面を読み、順番・レベル・HP を確かめる（実機のみ。party.json も画面に合わせる）")
    ap.add_argument("--allow-evolve", action="store_true", help="戦闘後の進化を許す（A で送る）。既定は B でキャンセル")
    ap.add_argument("--no-pc", action="store_true", help="手持ちが満杯になっても PC へあずけに行かず、止まる")
    ap.add_argument("--until-move", action="append", default=[],
                    help="SPECIES_X:MOVE_Y。手持ちの X が技 Y を覚えたら（記録で確かめる）終える。何度でも指定できる"
                         "（2026-12-06 ユーザーの指示: バタフリーが ねむりごな を覚えたら、レベル上げ・努力値集めを止める）")
    ap.add_argument("--decline-move", action="append", default=[],
                    help="MOVE_Y（または SPECIES_X:MOVE_Y）。技が4つのときに覚えようとしたら、覚えずに終える（文で確かめて答える）")
    ap.add_argument("--pc-first", action="store_true",
                    help="始める前に、手持ちの「PC にあずける候補」（記録の note）を PC にあずけに行く（実機）")
    ap.add_argument("--pc-at", default="MAP_PEWTER_CITY_POKEMON_CENTER_1F,11,2",
                    help="あずけに使う PC の前のマス（上を向いて A で PC）。既定はニビのポケモンセンター")
    ap.add_argument("--start", help="仮想ゲームの開始位置 MAP,x,y,向き")
    ap.add_argument("--where", help="いまいるマップ（最初の位置推定で先に調べる。ポケモンセンターは見た目が同じなので必要）")
    ap.add_argument("--wild-rate", type=float, default=0.15, help="仮想ゲームの遭遇率")
    ap.add_argument("--real", action="store_true")
    ap.add_argument("--no-telemetry", action="store_true", help="デバッグ表示（scripts/debug_server.py）へ送らない")
    ap.add_argument("--no-dataset", action="store_true", help="未知・低一致の画面を data/dataset に集めない")
    ap.add_argument("--allow-real", action="store_true")
    ap.add_argument("--cam", type=int, default=int(os.environ.get("AUTONSW_CAM", 3)))
    ap.add_argument("--port", default="COM4")
    a = ap.parse_args(argv)
    target = {k: int(v) for k, v in (t.split("=") for t in a.target.split(","))}
    wanted = set(a.wanted.split(","))
    proc = json.loads((DATA / "story_replay" / "procedure.json").read_text(encoding="utf-8"))
    gs = state_at(proc, a.state)
    yields = load_ev_yields()
    w, loc, cls = World(), Localizer(), ScreenClassifier()
    LOGS.mkdir(exist_ok=True)
    mode = "real" if a.real else "dry"
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    tally_path = TALLY if a.real else LOGS / "ev_tally_dry.json"
    if not a.real:
        tally_path.unlink(missing_ok=True)
    tally = load_tally(tally_path)
    lines = []

    def log(msg):
        print(msg, flush=True)
        lines.append(msg)

    catch = [c for c in a.catch.split(",") if c]
    # 種類 -> 捕まえる性別（None は問わない）。例 SPECIES_PIKACHU:M → {"SPECIES_PIKACHU": "M"}
    catch_many = {c.split(":")[0]: (c.split(":")[1] if ":" in c else None) for c in a.catch_many.split(",") if c}
    if a.balls is not None:
        tally["balls"] = a.balls
    balls = tally.get("balls")
    flee = {c for c in a.flee.split(",") if c}
    train_on = {c for c in a.train_on.split(",") if c}
    caught = set(tally.get("caught", []))
    n_start = {"n": None}
    recatch = {c for c in a.recatch.split(",") if c}
    recaught = set()                   # この実行で捕まえた --recatch の種類
    nature_ok = {}
    for part in [x for x in a.nature_ok.split(";") if x]:
        sp_, ns_ = part.split("=")
        nature_ok[sp_] = set(ns_.split("/"))
    lead_after = {c for c in a.lead_after_catch.split(",") if c}
    pending = []                       # 戦闘のあと、フィールドでする作業 [("nature"|"lead", 種類)]
    need_pc = []                       # 手持ちが満杯で PC が要る（フィールドに戻ってから PC へ行く）
    main_line = {a.main}               # 努力値を入れるポケモンの、この実行での名前（進化前も含む）
    catch_why = {}                     # 種類 -> 捕まえた理由（"dex": 図鑑に登録するためだけ → あとで PC にあずける候補）

    def field_tasks():
        """捕まえた直後の作業（性格を読む・先頭に並べ替える）。フィールドに戻ってから done() の中で行う"""
        if not pending or not a.real:
            pending.clear()
            return
        from party_tool import PartyTool, reconcile, save_screen
        from battle.brain import load_party, save_party
        from recognition.nature import effect
        tool = PartyTool(src, pad, log=log)
        try:
            while pending:
                kind, sp_ = pending.pop(0)
                screen = tool.read()
                save_screen(screen)
                party, _ = reconcile(load_party(), screen)
                save_party(party)
                slots = [i for i, s_ in enumerate(screen["slots"]) if s_.get("present") and s_.get("species") == sp_]
                if not slots:
                    log(f"  手持ちに {sp_} が見当たらない（ボックスへ送られたかもしれない）。{kind} はしない")
                    continue
                slot = slots[-1]               # 捕まえたばかりのものは、同じ種類の中でいちばん後ろ
                if kind == "nature":
                    n_, memo = tool.nature(slot)
                    up, down = effect(n_)
                    keep = n_ in nature_ok.get(sp_, set())
                    party = load_party()
                    if slot < len(party) and party[slot]["species"] == sp_:
                        party[slot]["nature"] = n_
                        if not keep:
                            party[slot]["note"] = (party[slot].get("note", "") + " / 性格が条件外。PC にあずける候補").strip(" /")
                        save_party(party)
                    log(f"  性格: {sp_}（{slot + 1}番目）は {n_}（{up or '補正なし'}↑ {down or ''}↓）→ "
                        + ("条件に合う。残す" if keep else "条件外。PC にあずける候補"))
                    if keep:
                        tally.setdefault("kept", []).append({"species": sp_, "nature": n_, "t": time.strftime("%Y-%m-%d %H:%M:%S")})
                        save_tally()
                elif kind == "lead" and slot != 0:
                    tool.swap(0, slot)
                    party = load_party()
                    party[0], party[slot] = party[slot], party[0]
                    save_party(party)
                    log(f"  {sp_} を手持ちの先頭にした（経験値を分けて育てる）")
        finally:
            tool.close_party()
            from controller.runner import Ctx
            runner.wait_field(Ctx(), prior=[a.map], expect=runner.pos)

    def pc_visit():
        """手持ちの「PC にあずける候補」を PC であずけ、回復してから稼ぎに戻る（実機のみ）"""
        reason = need_pc[0] if need_pc else "開始時の指示（--pc-first）"
        if not a.real or a.no_pc:
            raise Stop(reason)
        from party_tool import PartyTool, reconcile, save_screen
        from battle.brain import load_party, save_party
        from pc_tool import PCTool
        from controller.runner import Ctx
        # 並びを画面で確かめてから（PC の画面でも名前を確かめるが、同じ種類が並ぶと名前では区別できない）
        tool = PartyTool(src, pad, log=log)
        try:
            screen = tool.read()
            save_screen(screen)
            party, _ = reconcile(load_party(), screen)
            save_party(party)
        finally:
            tool.close_party()
            runner.wait_field(Ctx(), prior=[runner.pos[0] if runner.pos else a.map], expect=runner.pos)
        targets = [(i, m_["species"]) for i, m_ in enumerate(load_party())
                   if i > 0 and "PC にあずける候補" in (m_.get("note") or "")]
        if not targets:
            raise Stop(reason + "（あずける候補が手持ちに無い）")
        pm, px, py = a.pc_at.split(",")
        goal = (pm, int(px), int(py))
        log(f"  PC へ行く: {reason}。あずける: " + ", ".join(f"{i + 1}番目 {s_}" for i, s_ in targets))
        if runner.tm:
            runner.tm.set(next_action="PC であずける")
        runner.goto(goal, gs, Ctx())
        runner.face("UP")
        pc = PCTool(src, pad, log=log)
        try:
            pc.deposit(targets)
        finally:
            if pc.deposited:
                party = load_party()
                box_path = DATA / "story_replay" / "box.json"
                try:
                    box = json.loads(box_path.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    box = []
                for slot, sp_ in sorted(pc.deposited, reverse=True):
                    if slot < len(party) and party[slot]["species"] == sp_:
                        m_ = party.pop(slot)
                        box.append({**m_, "box": 1, "deposited_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                                    "note": (m_.get("note", "") + " / PC（ボックス1）にあずけた").strip(" /")})
                        runner.member_hp.pop(uid_of(m_), None)
                save_party(party)
                box_path.write_text(json.dumps(box, ensure_ascii=False, indent=1), encoding="utf-8")
            runner.wait_field(Ctx(), prior=[goal[0]], expect=goal)
        need_pc.clear()
        log(f"  PC: あずけ終えた（手持ち {len(load_party())} 匹）。回復してから稼ぎに戻る")
        runner.heal(gs)

    def done():
        reload_settings()
        field_tasks()
        if need_pc:
            pc_visit()
        for um in a.until_move:
            sp_, mv_ = um.split(":")
            if any(p_["species"] == sp_ and mv_ in p_.get("moves", []) for p_ in load_party()):
                log(f"{sp_} が {mv_} を覚えた（--until-move）。レベル上げ・努力値集めを終える")
                return True
        if a.mode == "catch":
            return all(c in caught for c in catch)
        if a.mode == "level":
            return n_start["n"] is not None and len(runner.wild_log) - n_start["n"] >= a.battles
        # ev モードで --catch があれば、捕獲と努力値上げを並行して行い、両方そろったら終える
        return all(tally["ev"].get(k, 0) >= v for k, v in target.items()) and all(c in caught for c in catch)

    from state import dex

    def party_full():
        from battle.brain import load_party
        return len(load_party()) >= 6

    def policy(species, mon=None):
        if species in catch and species not in caught:
            return "catch"
        if species in recatch and species not in recaught:
            if party_full():
                need_pc.append(f"{species} を捕まえたいが手持ちが 6 匹（ボックスへ送られてしまう）。PC であずけてから続ける")
                return "run"
            log(f"  {species} を育て直しのために捕まえる")
            return "catch"
        if (species in nature_ok and species in catch_many and party_full()
                and runner.balls is not None and runner.balls > a.ball_reserve):
            # 性格は手持ちに入れないと読めない。この戦闘は逃げ、フィールドに戻ってから止まる
            need_pc.append(f"{species} は性格を確かめて選ぶが、手持ちが 6 匹。PC であずけてから続ける")
            return "run"
        mark = (mon or {}).get("caught_mark")
        if mark is True and not dex.has(species) and a.real:
            dex.add(species, "戦闘中の図鑑の印で確認")
            log(f"  図鑑: {species} は登録済み（戦闘中の印）。記録に足した（{dex.count()} 匹）")
        elif mark is False and dex.has(species):
            log(f"  図鑑: {species} は記録では登録済みだが、戦闘中の印が無い → ゲームの印に従って捕まえる")
        if not a.no_catch_new and (mark is False or (mark is None and not dex.has(species))):
            # 図鑑に未登録の種類は捕まえる（捕まえた数で博士の助手から道具がもらえる）
            left = runner.balls
            if left is not None and left > a.ball_reserve:
                log(f"  {species} は図鑑に未登録 → 捕まえる（いま {dex.count()} 匹）")
                catch_why.setdefault(species, "dex")
                return "catch"
            log(f"  {species} は図鑑に未登録だが、ボールの残り {left}（予備 {a.ball_reserve} 個は残す）。捕まえない")
        if species in catch_many:
            want_g, g = catch_many[species], (mon or {}).get("gender")
            left = runner.balls
            if want_g and g != want_g:
                # 性別が違う・読めないときは捕まえない（ボールを使わない）。下の努力値の判断で戦うか逃げるかを決める
                log(f"  {species} の性別 {g or '不明'}。捕まえるのは {want_g} だけ")
            elif left is not None and left > a.ball_reserve:
                return "catch"
            else:
                log(f"  {species} は捕まえる種類だが、ボールの残り {left}（予備 {a.ball_reserve} 個は残す）。捕まえない")
        if species in flee:
            return "run"
        if species in train_on:
            return "train"
        if a.mode in ("level", "catch"):
            return "fight" if a.mode == "level" else "run"
        ev = yields.get(species, {})
        if not wanted_only(ev, wanted):
            return "run"
        # 目的の努力値が既に満ちている能力にしか入らない相手からも逃げる
        if not any(ev.get(s, 0) and tally["ev"][s] < target.get(s, 252) for s in wanted):
            return "run"
        return "fight"

    def save_tally():
        tally_path.write_text(json.dumps(tally, ensure_ascii=False, indent=1), encoding="utf-8")

    def on_throw(left):
        tally["balls"] = left
        save_tally()

    def on_result(species, res, mon=None):
        if res == "caught":
            caught.add(species)
            tally.setdefault("caught", []).append(species)
            g = (mon or {}).get("gender")
            tally.setdefault("caught_log", []).append({"species": species, "gender": g, "map": runner.pos[0] if runner.pos else where,
                                                       "t": time.strftime("%Y-%m-%d %H:%M:%S")})
            save_tally()
            if species in recatch:
                recaught.add(species)
            if species in nature_ok:
                pending.append(("nature", species))
            if species in lead_after:
                pending.append(("lead", species))
            if a.real and dex.add(species, f"捕獲（{runner.pos[0] if runner.pos else where}）"):
                log(f"  図鑑: {species} を登録（捕まえた数 {dex.count()}）")
            add_to_party(species, g)
            log(f"  捕まえた: {species} {({'M': '♂', 'F': '♀'}).get(g, '性別?')}（ボール残り {runner.balls}）")
            return
        if res != "defeated" or a.mode != "ev":
            return              # 努力値は、ヒトカゲが戦ったとき（ev モード）だけ数える
        seen = (mon or {}).get("seen")
        main = runner.main_species or a.main          # 進化したら種類が変わる（ヒトカゲ → リザード）
        # 戦闘中に進化すると、場に出た記録は進化前の名前のまま（2026-12-06 ヒトカゲがリザードになった戦闘で取りこぼした）
        if seen and not (main_line | {main}) & {species_of(x) for x in seen}:
            log(f"  倒した: {species}（{main} は場に出ていないので努力値は入らない。場に出たのは {seen}）")
            return
        add_ev(tally, yields.get(species, {}))
        tally["defeated"].append({"species": species, "t": time.strftime("%Y-%m-%d %H:%M:%S")})
        tally_path.write_text(json.dumps(tally, ensure_ascii=False, indent=1), encoding="utf-8")
        log(f"  倒した: {species}  努力値 " + " ".join(f"{k}={v}" for k, v in tally["ev"].items() if v))

    def add_to_party(species, gender):
        """捕まえたポケモンを手持ちの記録に足す（6匹までは手持ち、それより後はパソコンへ送られる）。DRY_RUN では書かない"""
        if not a.real:
            return
        from battle.brain import load_party, save_party, wild_level
        from battle import data as bdata
        party = load_party()
        if len(party) >= 6:
            # 手持ちが 6 匹なら、捕まえたポケモンはパソコンのボックスへ送られる
            box_path = DATA / "story_replay" / "box.json"
            try:
                box = json.loads(box_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                box = []
            box.append({"species": species, "gender": gender, "map": runner.pos[0] if runner.pos else where,
                        "t": time.strftime("%Y-%m-%d %H:%M:%S"), "note": "手持ちが満杯でボックスへ送られた（見込み）"})
            box_path.write_text(json.dumps(box, ensure_ascii=False, indent=1), encoding="utf-8")
            log(f"  {species} はボックスへ送られた（手持ちが 6 匹）")
            return
        lv = wild_level(species, runner.pos[0] if runner.pos else where) or 1
        note = f"{time.strftime('%Y-%m-%d')} 自動で捕獲。レベルは出現表の中央の見込み（未確認）"
        keep = recatch | lead_after | set(nature_ok) | set(catch_many) | set(catch)
        if catch_why.pop(species, None) == "dex" and species not in keep:
            note += " / 図鑑に登録するために捕まえた。PC にあずける候補"
        party.append({"species": species, "level": lv, "gender": gender, "moves": bdata.wild_moves(species, lv),
                      "note": note})
        save_party(party)

    game = None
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
        game = VirtualGame(w, GameState.from_json(gs.to_json()), [m, int(x), int(y)], facing=face, localizer=loc,
                           wild_rate=a.wild_rate)
        pad = DryRunPad(game, log_path=LOGS / f"ev_{mode}_{stamp}.jsonl")
        src = game
        runner = Runner(w, pad, src, loc, cls, log=log, sleep=lambda t: None, settle=0.0, dry_run=True)
    if not a.no_telemetry:
        # デバッグ表示へ送る（受け手がいなくても動きは変わらない）
        from telemetry.client import Telemetry
        runner.tm = Telemetry(mode="REAL" if a.real else "DRY_RUN")
        runner.tm.set(cancel_evolution=sorted(runner.cancel_evolution))
        runner.tm.set(goal=f"{mode} {a.mode} {a.map}", target=a.target, main=a.main, train_on=sorted(train_on),
                      catch=catch + sorted(catch_many), next_action="稼ぎ（草むらで旋回して野生を待つ）",
                      script="ev_train", camera=a.cam if hasattr(a, "cam") else None, port="COM4" if a.real else None)
        if a.real:
            # デバッグ表示の映像は、認識とは別のスレッドで毎秒15枚送る（認識のついでだと戦闘中などに間が空く）
            from recognition.localize import to_gba
            runner.tm.start_image_pump(lambda: to_gba(src.frame()))
    if a.real:
        # ブラウザーの再開ボタン（scripts/run_control.py）が同じ指定で始められるよう、起動の指定を残す
        try:
            (LOGS / "last_run.json").write_text(json.dumps({"argv": sys.argv[1:], "t": stamp}, ensure_ascii=False),
                                                encoding="utf-8")
        except OSError:
            pass
        runner.start_text_thread(15.0)       # 文の見張りを毎秒15回（主の処理の合間だけだと文が途中で切れる）
    if a.real and not a.no_dataset:
        from telemetry.dump import Collector
        runner.dataset = Collector()
    runner.wild_policy = policy
    runner.main_species = a.main

    def on_evolve(before, after):
        # 努力値の記録・訓練の相手の一覧などで使う種類を、進化後に合わせる
        if before in main_line:
            main_line.add(after)
        if tally.get("mon") == before:
            tally["mon"] = after
            save_tally()
        log(f"  進化: {before} → {after}（努力値の記録などを引き継ぐ）")
    runner.on_evolve = on_evolve
    runner.balls = balls
    runner.ball_floor = a.ball_reserve
    runner.on_throw = on_throw
    runner.evolve_ok = a.allow_evolve
    n_start["n"] = 0
    runner.on_wild_result = on_result
    if catch_many:
        log(f"出るたびに捕まえる: {catch_many}（ボール {balls} 個、予備 {a.ball_reserve} 個は残す）")
    log(f"{a.mode} {a.map} 目標 {target if a.mode == 'ev' else (catch or a.battles)} 進化{('キャンセル ' + ','.join(sorted(runner.cancel_evolution))) if runner.cancel_evolution and not a.allow_evolve else '可'} 努力値 "
        + json.dumps(tally["ev"]))
    t0, stopped, n = time.monotonic(), None, 0
    where = a.where or (a.start.split(",")[0] if a.start else None)
    runner.home_map = where
    runner.decline_moves = {x.split(":")[-1] for x in a.decline_move}

    # ---- 設定のファイル（止めずに設定を変える。src/controller/run_settings.py） ----
    from controller.run_settings import LiveSettings, diff as settings_diff
    live = LiveSettings(log=log) if a.real else LiveSettings(path=LOGS / "run_settings_dry.json", log=log)
    recatch_cli = set(recatch)
    cur = {"target": dict(target), "wanted": sorted(wanted), "decline_moves": list(a.decline_move),
           "until_move": list(a.until_move), "catch": True, "catch_new": not a.no_catch_new,
           "catch_many": dict(catch_many), "catch_species": list(catch), "ball_reserve": a.ball_reserve,
           "flee": sorted(flee), "train_on": sorted(train_on)}

    def apply_settings(new):
        """new のキーだけ cur を変え、育成が使う値（target・wanted・捕獲・逃げる相手など）を入れ替える"""
        cur.update(new)
        target.clear()
        target.update(cur["target"])
        wanted.clear()
        wanted.update(cur["wanted"])
        a.decline_move = list(cur["decline_moves"])
        runner.decline_moves = {x.split(":")[-1] for x in a.decline_move}
        a.until_move = list(cur["until_move"])
        on = cur["catch"]
        a.no_catch_new = not (on and cur["catch_new"])
        catch_many.clear()
        catch_many.update(cur["catch_many"] if on else {})
        catch[:] = list(cur["catch_species"]) if on else []
        recatch.clear()
        recatch.update(recatch_cli if on else set())
        a.ball_reserve = cur["ball_reserve"]
        runner.ball_floor = a.ball_reserve
        flee.clear()
        flee.update(cur["flee"])
        train_on.clear()
        train_on.update(cur["train_on"])

    def reload_settings():
        new = live.poll()
        if new is None:
            return
        ch = settings_diff(cur, new)
        apply_settings(new)
        if ch:
            log("設定を読み直した（次の戦闘から使う）: " + " / ".join(ch))

    s0, err0 = live.read()
    if err0:
        log(f"設定のファイル {live.path} が正しくないので、起動の指定のまま始める: " + " / ".join(err0))
    elif s0 is None:
        live.write(cur)
        log(f"設定のファイルを起動の指定から作った: {live.path}（書き換えると、戦闘の合間に読み直す）")
    else:
        ch = settings_diff(cur, s0)
        apply_settings(s0)
        log(f"設定のファイル {live.path} を起動の指定に重ねた" + (": " + " / ".join(ch) if ch else "（違いなし）"))
    live.poll()          # いまのファイルの更新時刻を覚える（起動直後に同じ内容を読み直さない）
    try:
        if where:
            from controller.runner import Ctx
            exp = None
            if a.start and len(a.start.split(",")) >= 3:
                sm, sx, sy = a.start.split(",")[:3]
                exp = (sm, int(sx), int(sy))      # 実機でも座標が分かっていれば、その近くの一致を優先する
            runner.wait_field(Ctx(), prior=[where], expect=exp)
        if a.read_party and a.real:
            # 手持ちのHPが分からないと、入れ替え（安全監視）ができない。画面で全員のHPを確かめてから始める
            from party_tool import PartyTool, reconcile, save_screen
            from battle.brain import load_party, save_party
            tool = PartyTool(src, pad, log=log)
            try:
                screen = tool.read()
            except Exception as e_:
                raise Stop(f"party: {e_}")
            save_screen(screen)
            party, notes = reconcile(load_party(), screen)
            save_party(party)
            for n_ in notes:
                log(f"  手持ちの記録: {n_}")
            # reconcile の結果は画面の並び（いる枠だけ）と同じ順
            for s_, p_ in zip([s_ for s_ in screen["slots"] if s_.get("present")], party):
                if s_.get("hp_frac") is not None:
                    runner.member_hp.setdefault(uid_of(p_), s_["hp_frac"])
            log("手持ち（画面）: " + ", ".join(f"{s_['name']} Lv{s_['level']} HP {s_['hp_frac']:.0%}"
                                               for s_ in screen["slots"] if s_.get("present")))
            tool.close_party()
            runner.wait_field(Ctx(), prior=[where], expect=runner.pos)
        if a.pc_first and a.real and not a.no_pc:
            log("最初に PC へ「あずける候補」をあずけに行く（--pc-first）")
            pc_visit()
        if a.heal_first:
            log("最初に回復する（HPが分からないため）")
            runner.heal(gs)
        n = runner.grind(a.map, gs, done, max_battles=a.max_battles)
    except Stop as e:
        stopped = str(e)
        log(f"停止: {e}")
        if runner.text.history:
            log("最近の画面の文: " + " / ".join(runner.text.recent(8)))
        _dump_stop(runner, stopped, log)
    except Exception as e:
        # 想定外の例外でも、ボタンを離してから止まり、調べるための情報を残す
        stopped = f"例外: {e!r}"
        log(f"停止（想定外の例外）: {e!r}")
        try:
            pad.cancel()
        except Exception:
            pass
        _dump_stop(runner, stopped, log)
        raise
    finally:
        pad.close()
        if a.real:
            src.close()
    summary = {"mode": mode, "battles": len(runner.wild_log), "ev": tally["ev"], "done": done(), "stopped": stopped,
               "seconds": round(time.monotonic() - t0, 1), "presses": len(runner.trace),
               "wild": [{k: r.get(k) for k in ("species", "shiny", "result")} for r in runner.wild_log],
               "texts": runner.text.recent(12)}
    if game is not None:
        summary["virtual_errors"] = game.errors
        summary["virtual_wild_events"] = [e for e in game.events if e["kind"].startswith("wild")][-20:]
    (LOGS / f"ev_{mode}_{stamp}_summary.json").write_text(
        json.dumps({**summary, "log": lines}, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k not in ("wild", "virtual_wild_events")},
                     ensure_ascii=False, indent=1, default=str))


def _dump_stop(runner, reason, log):
    """停止時の画像・候補・入力・内部状態を logs/stops/ に残し、デバッグ表示にも停止理由を送る"""
    try:
        from telemetry.dump import save_stop_dump
        tm = runner.tm
        last = tm.recent[-1] if tm.recent else None
        d = save_stop_dump(reason, frame=tm.last_frame, gba=runner.last_gba, last_msg=last, telemetry=tm, runner=runner)
        log(f"停止時の情報: {d}")
        tm.stopped(reason, d)
    except Exception as e:
        log(f"停止時の情報の保存で例外: {e!r}")


if __name__ == "__main__":
    main()
