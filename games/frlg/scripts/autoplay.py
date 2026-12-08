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


LEVEL_MARGIN_LEADER = 3     # ジムリーダーの最高レベル＋3 まで上げてから挑む
LEVEL_MARGIN_RIVAL = 2
# ジムリーダー・ライバル → レベルを上げる場所（野生が出る近くのマップ）
GRIND_MAPS = {
    "TRAINER_RIVAL_CERULEAN": "MAP_ROUTE4",
    "TRAINER_LEADER_MISTY": "MAP_ROUTE24",
    "TRAINER_RIVAL_SS_ANNE": "MAP_ROUTE11",
    "TRAINER_LEADER_LT_SURGE": "MAP_ROUTE11",
    "TRAINER_LEADER_ERIKA": "MAP_ROUTE7",
    "TRAINER_BOSS_GIOVANNI": "MAP_ROUTE7",      # ロケット団アジト・シルフカンパニーのサカキ（中に野生はいない）
    "TRAINER_RIVAL_POKEMON_TOWER": "MAP_ROUTE8",
    "TRAINER_RIVAL_SILPH": "MAP_ROUTE8",
    "TRAINER_LEADER_SABRINA": "MAP_ROUTE8",
    "TRAINER_LEADER_KOGA": "MAP_ROUTE15",
    "TRAINER_LEADER_BLAINE": "MAP_ROUTE21_NORTH",
}


def grind_map(boss, here=None):
    for k, v in GRIND_MAPS.items():
        if boss.startswith(k):
            return v
    from recognition.battle import encounter_species
    return here if here and encounter_species(here) else None


def setup_catching(runner, a, log):
    """道中の野生: 図鑑に無い種類は捕まえる（ボールは予備を残す）。それ以外は逃げる。
    2026-12-08 ユーザーの指示「道中ちゃんとポケモン捕まえてね」。実機だけ記録（図鑑・手持ち・ボールの数）を書く"""
    from battle.brain import load_party, save_party, wild_level
    from battle import data as bdata
    from state import dex
    tally_path = DATA / "story_replay" / "ev_tally.json"
    try:
        tally = json.loads(tally_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        tally = {}
    runner.balls = tally.get("balls")
    runner.ball_floor = a.ball_reserve
    runner.auto_catch = True

    def save_tally():
        if a.real:
            tally_path.write_text(json.dumps(tally, ensure_ascii=False, indent=1), encoding="utf-8")

    def on_throw(left):
        tally["balls"] = left
        save_tally()

    def policy(species, mon=None):
        if runner.force_fight:
            log(f"  {species}: この手順の野生は戦って倒す（捕まえられない・逃げると先へ進めない）")
            return "fight"
        mark = (mon or {}).get("caught_mark")
        if mark is True and not dex.has(species) and a.real:
            dex.add(species, "戦闘中の図鑑の印で確認")
        new = mark is False or (mark is None and not dex.has(species))
        if new and not a.no_catch:
            if runner.balls is not None and runner.balls > runner.ball_floor:
                log(f"  {species} は図鑑に未登録 → 捕まえる（ボール {runner.balls} 個、予備 {runner.ball_floor} 個は残す）")
                return "catch"
            log(f"  {species} は図鑑に未登録だが、ボールの残り {runner.balls}（予備 {runner.ball_floor} 個は残す）。捕まえない")
        return "fight" if runner.leveling else "run"

    def on_result(species, res, mon=None):
        if res != "caught":
            return
        g = (mon or {}).get("gender")
        where = runner.pos[0] if runner.pos else None
        tally.setdefault("caught", []).append(species)
        tally.setdefault("caught_log", []).append({"species": species, "gender": g, "map": where,
                                                   "t": time.strftime("%Y-%m-%d %H:%M:%S")})
        save_tally()
        log(f"  捕まえた: {species} {({'M': '♂', 'F': '♀'}).get(g, '性別?')}（ボール残り {runner.balls}）")
        if not a.real:
            return
        if dex.add(species, f"捕獲（{where}）"):
            log(f"  図鑑: {species} を登録（捕まえた数 {dex.count()}）")
        party = load_party()
        lv = (runner.static_catch or {}).get("level") or wild_level(species, where) or 1
        mon_ = {"species": species, "level": lv, "gender": g, "moves": bdata.wild_moves(species, lv),
                "note": f"{time.strftime('%Y-%m-%d')} 道中で捕獲（autoplay）。レベルは出現表の中央の見込み（未確認）"}
        if len(party) >= 6:
            box_path = DATA / "story_replay" / "box.json"
            try:
                box = json.loads(box_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                box = []
            box.append({**mon_, "box": 1, "deposited_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                        "note": mon_["note"] + " / 手持ちが 6 匹なのでボックスへ送られた"})
            box_path.write_text(json.dumps(box, ensure_ascii=False, indent=1), encoding="utf-8")
            log(f"  {species} はボックスへ送られた（手持ちが 6 匹）")
            return
        party.append(mon_)
        save_party(party)

    runner.on_throw = on_throw
    runner.wild_policy = policy
    runner.on_wild_result = on_result

    def level_hook(boss, gs):
        """ジムリーダー・ライバルの前: いちばん高いレベルが、相手のいちばん高いレベル＋余裕に届かなければ、
        近くの草むらで野生と戦って上げる（2026-12-08 ストーリーを突っ走る。全滅を避けるのが第一）"""
        from battle import trainers
        party_ = trainers.party_of(boss[0]) or []
        if not party_:
            return
        ace = max(m_["level"] for m_ in party_)
        need = ace + (LEVEL_MARGIN_LEADER if any(k_ in boss[0] for k_ in ("LEADER", "CHAMPION", "BOSS")) else LEVEL_MARGIN_RIVAL)
        mine = lambda: max((p_.get("level") or 0) for p_ in load_party())  # noqa: E731
        if mine() >= need:
            log(f"  {boss[0]}（最高 Lv{ace}）: こちらの最高 Lv{mine()} で足りる（目安 Lv{need}）")
            return
        gmap = grind_map(boss[0], runner.pos[0] if runner.pos else None)
        if gmap is None:
            log(f"  {boss[0]}: レベルが足りない（Lv{mine()}、目安 Lv{need}）が、上げる場所が決まっていない。このまま進む")
            return
        log(f"  {boss[0]}（最高 Lv{ace}）の前にレベル上げ: Lv{mine()} → Lv{need}（{gmap}）")
        if not a.real:
            log("  （仮想ゲームでは手持ちのレベルが記録に反映されないので、レベル上げは飛ばす）")
            return
        try:
            runner.tm.set(next_action=f"レベル上げ Lv{need}（{gmap}）")
        except Exception:
            pass
        runner.leveling = True
        try:
            runner.grind(gmap, gs, lambda: mine() >= need, max_battles=400)
        finally:
            runner.leveling = False
        log(f"  レベル上げ終わり: Lv{mine()}。回復してから {boss[0]} へ")
        runner.heal(gs)

    runner.level_hook = level_hook
    # 覚えない技（ユーザーの指示。data/run_settings.json の decline_moves、例 ちょうおんぱ）
    try:
        rs_ = json.loads((DATA / "run_settings.json").read_text(encoding="utf-8"))
        runner.decline_moves = {x.split(":")[-1] for x in rs_.get("decline_moves", [])}
    except (OSError, ValueError):
        pass

    def dex_hook(op, gs):
        """図鑑の捕まえた数が op["n"] に届くまで、op["maps"] のうち未登録の種類がいちばん多い草むらで捕まえる"""
        from recognition.battle import encounter_species
        need = op["n"]
        if dex.count() >= need:
            log(f"  図鑑の捕まえた数 {dex.count()}（必要 {need}）: 足りている")
            return
        best, best_new = None, []
        for m_ in op.get("maps") or []:
            new_ = [sp for sp in encounter_species(m_) if not dex.has(sp)]
            if len(new_) > len(best_new):
                best, best_new = m_, new_
        if best is None:
            raise Stop(f"図鑑の捕まえた数が {dex.count()}（必要 {need}）。{op.get('maps')} に未登録の種類がいない")
        log(f"  図鑑の捕まえた数 {dex.count()}（必要 {need}）→ {best} で捕まえる（未登録 {best_new}）")
        try:
            runner.tm.set(next_action=f"図鑑を {need} 匹に（{best}）")
        except Exception:
            pass

        def done():
            if dex.count() >= need:
                return True
            if runner.balls is not None and runner.balls <= runner.ball_floor:
                raise Stop(f"ボールが予備（{runner.ball_floor} 個）まで減った。図鑑は {dex.count()}/{need}")
            if not any(not dex.has(sp) for sp in encounter_species(best)):
                raise Stop(f"{best} の未登録の種類を捕まえ終えたが、図鑑は {dex.count()}/{need}")
            return False
        runner.grind(best, gs, done, max_battles=150)
        log(f"  図鑑の捕まえた数 {dex.count()}。回復してから進む")
        runner.heal(gs)

    runner.dex_hook = dex_hook

    def mart_hook(op, pos):
        """店員の前（向き済み）で買う。ボールなら記録の数を足す"""
        from mart_tool import MartTool, Stop as MartStop
        try:
            n = MartTool(runner.src, runner.pad, log=log, pos=pos, loc=runner.loc).buy(op.get("index", 0), op["price"], op["qty"])
        except MartStop as e:
            raise Stop(f"ショップ: {e}")
        log(f"  買った: {op.get('item')} × {n}")
        if n and op.get("item") == "ITEM_POKE_BALL":
            runner.balls = (runner.balls or 0) + n
            tally["balls"] = runner.balls
            save_tally()
        runner.pos = list(pos)

    runner.mart_hook = mart_hook

    def field_move_hook(op):
        """手持ちの画面から、その技を覚えているポケモン（記録の順番）の技を使う"""
        from party_tool import PartyTool, Stop as PartyStop
        party = load_party()
        slots = [i for i, p_ in enumerate(party) if op["move"] in (p_.get("moves") or [])]
        if op.get("mon"):
            slots.sort(key=lambda i: party[i].get("species") != op["mon"])
        if not slots:
            raise Stop(f"{op['move']} を覚えているポケモンが記録に無い")
        try:
            PartyTool(runner.src, runner.pad, log=log).field_move(slots[0], op.get("name") or op["move"])
        except PartyStop as e:
            raise Stop(f"{op.get('name')} を使えない: {e}")
        log(f"  {party[slots[0]].get('species')} の {op.get('name')} を使った")

    runner.field_move_hook = field_move_hook


def load_procedures():
    """攻略の記録から作った手順（procedure.json、クチバまで）に、自分で書いた道のりの手順（procedure_own.json、
    scripts/route_build.py）を続ける。状態の番号は後ろの分だけずらす"""
    proc = json.loads((DATA / "story_replay" / "procedure.json").read_text(encoding="utf-8"))
    own_p = DATA / "story_replay" / "procedure_own.json"
    if own_p.exists():
        own = json.loads(own_p.read_text(encoding="utf-8"))
        off = len(proc["snapshots"])
        proc["snapshots"] = proc["snapshots"] + own["snapshots"]
        for st in own["stages"]:
            st = dict(st, state_start=st["state_start"] + off,
                      ops=[dict(o, state_before=o["state_before"] + off) for o in st["ops"]])
            proc["stages"].append(st)
    return proc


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
    ap.add_argument("--no-telemetry", action="store_true", help="デバッグ表示（scripts/debug_server.py）へ送らない")
    ap.add_argument("--wild-rate", type=float, default=0.0, help="仮想ゲームの遭遇率（検証用）")
    ap.add_argument("--no-catch", action="store_true", help="道中の野生を捕まえない（すべて逃げる）")
    ap.add_argument("--ball-reserve", type=int, default=5, help="投げずに残すボールの数（色違い用）")
    ap.add_argument("--dex-sweep", action="store_true",
                    help="段階を終えるたびに、通ったマップの草むらで図鑑に無い種類を捕まえる（ボールに余裕があるとき）")
    ap.add_argument("--sweep-battles", type=int, default=40, help="図鑑埋めで1つのマップで戦う回数の上限")
    a = ap.parse_args(argv)
    proc = load_procedures()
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
        game = VirtualGame(w, gs, start, localizer=loc, wild_rate=a.wild_rate)
        pad = DryRunPad(game, log_path=logf)
        src = game
        runner = Runner(w, pad, src, loc, cls, log=log, sleep=lambda t: None, settle=0.0, dry_run=True)
    if not a.no_telemetry:
        # デバッグ表示（scripts/debug_server.py。スマホからも見る）へ送る。受け手がいなくても動きは変わらない
        from telemetry.client import Telemetry
        runner.tm = Telemetry(mode="REAL" if a.real else "DRY_RUN")
        runner.tm.set(goal=f"{mode} autoplay {a.stages}", script="autoplay", camera=a.cam if a.real else None,
                      port=a.port if a.real else None, next_action="ストーリーを進める")
        if a.real:
            from recognition.localize import to_gba
            runner.tm.start_image_pump(lambda: to_gba(src.frame()))
    if a.real:
        runner.start_text_thread(15.0)       # 文の見張りを毎秒15回（ev_train と同じ。主の処理の合間だけだと文が途中で切れる）
    setup_catching(runner, a, log)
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

    def dex_sweep(st):
        """2026-12-08 ユーザー「ボールの数に余裕があれば、図鑑埋めも進めてほしい。目標はポケモンリーグ踏破までの間に
        捕獲可能なポケモンをすべて捕まえること」。段階で通ったマップの草むら（land）の種類のうち、図鑑に無いものを、
        ボールに余裕があるあいだ捕まえる。1 マップ --sweep-battles 回まで（出にくい種類は後回し。次に通ったときにまた試す）"""
        import sqlite3
        from common.paths import DB_PATH
        from state import dex
        maps = []
        for o in st["ops"]:
            for m_ in (o.get("map"), (o.get("expect_after") or [None])[0]):
                if m_ and m_ not in maps:
                    maps.append(m_)
        con = sqlite3.connect(DB_PATH)
        snap_i = st.get("state_end", st["ops"][-1].get("state_before") if st["ops"] else st.get("state_start"))
        gs_ = GameState.from_json(_dumps(snaps[snap_i]))
        for m_ in maps:
            rows = con.execute("SELECT species, SUM(CAST(slot_rate_percent AS INTEGER)) FROM wild_encounters "
                               "WHERE map_id=? AND version='FIRERED' AND method='land' GROUP BY species", (m_,)).fetchall()
            missing = {sp: r for sp, r in rows if not dex.has(sp)}
            if not missing:
                continue
            if runner.balls is None or runner.balls <= runner.ball_floor + 2:
                log(f"  図鑑埋め: {m_} に未登録 {sorted(missing)} がいるが、ボールの残り {runner.balls}（予備 {runner.ball_floor}）。見送る")
                return
            log(f"  図鑑埋め: {m_} で未登録 {missing}（出る割合 %）を捕まえる（最大 {a.sweep_battles} 戦）")

            def done(m_=m_):
                if all(dex.has(sp) for sp in missing):
                    return True
                return runner.balls is not None and runner.balls <= runner.ball_floor
            try:
                runner.grind(m_, gs_, done, max_battles=a.sweep_battles)
            except Stop as e:
                # 上限まで戦った・草むらへ行けない、は図鑑埋めだけ見送って先へ進む。色違い・手持ちが倒れた などは止まる
                if not ("野生戦の上限" in str(e) or "草むら" in str(e)):
                    raise
                log(f"  図鑑埋め: {m_} は見送る（{e}）")
            left = [sp for sp in missing if not dex.has(sp)]
            log(f"  図鑑埋め: {m_} 終わり（残り {left}、捕まえた数 {dex.count()}、ボール {runner.balls}）")
            runner.heal(gs_)
        con.close()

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
            if a.dex_sweep:
                dex_sweep(st)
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
