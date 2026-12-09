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
from navigation.items import load_collected  # noqa: E402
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


# 秘伝技要員（2026-12-08 ユーザー「秘伝技要因を選定し、捕獲してパーティに加えて」）。
# 戦う手持ちの技を秘伝技で埋めないため、秘伝技だけを受け持つポケモンを捕まえて手持ちに入れる。
# 覚えられる秘伝技は tmhm_learnsets.h（pokefirered の逆アセンブル。非公式）で確かめた:
#   ニドラン♂ / ニドリーノ: いあいぎり・かいりき・いわくだき。ニドキング（つきのいし）は なみのり も
#   オニスズメ / オニドリル: そらをとぶ（2026-12-08 ユーザー「そらをとぶを入手後は移動に活用して」）
# どちらも 3ばんどうろの草むらに出る（ニドラン♂ 14%、オニスズメ 35%）。フラッシュはバタフリーのまま
HM_SLAVES = [
    {"want": "SPECIES_NIDORAN_M", "line": ["SPECIES_NIDORAN_M", "SPECIES_NIDORINO", "SPECIES_NIDOKING"],
     "role": "いあいぎり・かいりき・いわくだき（ニドキングで なみのり）"},
    {"want": "SPECIES_SPEAROW", "line": ["SPECIES_SPEAROW", "SPECIES_FEAROW"], "role": "そらをとぶ"},
]

# メールバグに使うダブルバトルの相手（8・12・14 ばんどうろ）。済むまで道中で戦わない（mail_doubles_kept）
MAIL_DOUBLES = ("TRAINER_TWINS_ELI_ANNE", "TRAINER_YOUNG_COUPLE_GIA_JES", "TRAINER_TWINS_KIRI_JAN")

# 品ぞろえの 1 番目がモンスターボールの店（各店の scripts.inc の *_Items）。どれも LAYOUT_MART で、
# 店員は (2,3)、カウンター越しに (2,5) で上を向いて話す（route_build が 12_ssanne で解決した位置と同じ）
MART_FIRST_ITEM = {m_: "ITEM_POKE_BALL" for m_ in (
    "MAP_VIRIDIAN_CITY_MART", "MAP_PEWTER_CITY_MART", "MAP_CERULEAN_CITY_MART", "MAP_VERMILION_CITY_MART")}


def setup_catching(runner, a, log):
    """道中の野生: 図鑑に無い種類は捕まえる（ボールは予備を残す）。それ以外は逃げる。
    2026-12-08 ユーザーの指示「道中ちゃんとポケモン捕まえてね」。実機だけ記録（図鑑・手持ち・ボールの数）を書く"""
    from battle.brain import load_party, save_party, uid_of, wild_level, wild_level_range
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

    def slave_wanted():
        """秘伝技要員（HM_SLAVES）のうち、手持ちに同じ系統がまだいない種類（捕まえに行く種類）"""
        if not getattr(a, "hm_slaves", False):
            return set()
        have = {p_.get("species") for p_ in load_party()}
        return {sl["want"] for sl in HM_SLAVES if not (set(sl["line"]) & have)}

    runner.slave_wanted = slave_wanted

    def policy(species, mon=None):
        if runner.force_fight:
            log(f"  {species}: この手順の野生は戦って倒す（捕まえられない・逃げると先へ進めない）")
            return "fight"
        mark = (mon or {}).get("caught_mark")
        want_ = (getattr(runner, "ace_want", None) or {})
        if want_:
            # 任意コード実行の準備（scripts/ace_prep.py）: 捕まえに来た種類だけ捕まえ、ほかは逃げる（早く出会い直す）
            w_ = want_.get(species)
            lv_ = (mon or {}).get("level")
            if w_ is not None and (lv_ is None or lv_ >= w_.get("min_level", 0)):
                if runner.balls is not None and runner.balls > 1:
                    log(f"  {species} Lv{lv_ or '?'} は任意コード実行の準備で要る → 捕まえる（ボール {runner.balls} 個）")
                    return "catch"
                log(f"  {species} は任意コード実行の準備で要るが、ボールが {runner.balls} 個。逃げる")
            return "run"
        if species in slave_wanted() and not a.no_catch:
            if runner.balls is not None and runner.balls > runner.ball_floor:
                log(f"  {species} は秘伝技要員として手持ちに加える → 捕まえる（ボール {runner.balls} 個）")
                return "catch"
            log(f"  {species} は秘伝技要員の候補だが、ボールの残り {runner.balls}（予備 {runner.ball_floor} 個は残す）。捕まえない")
        if mark is True and not dex.has(species) and a.real:
            dex.add(species, "戦闘中の図鑑の印で確認")
        new = mark is False or (mark is None and not dex.has(species))
        if new and not a.no_catch:
            if runner.balls is not None and runner.balls > runner.ball_floor:
                log(f"  {species} は図鑑に未登録 → 捕まえる（ボール {runner.balls} 個、予備 {runner.ball_floor} 個は残す）")
                return "catch"
            log(f"  {species} は図鑑に未登録だが、ボールの残り {runner.balls}（予備 {runner.ball_floor} 個は残す）。捕まえない")
        bal = getattr(runner, "balancing", None)
        if bal:
            # 均等なレベル上げ（balance）: 先頭の育てるポケモンが相手より 2 以上高ければ自分で戦う（経験値をまるごと）。
            # そうでなければ戦う → 先頭から主に戦うポケモンへ入れ替える（入れ替えは相手の行動より先。経験値は分け合う）
            p0 = (load_party() or [{}])[0]
            lv0 = p0.get("level") or 0
            from battle.brain import uid_of as _uid
            h0 = runner.member_hp.get(_uid(p0)) if p0 else None
            if h0 is not None and h0 < runner.heal_hp:
                return "fight"      # 先頭の HP が少ない: 回復しに戻らず、主に戦うポケモンへ入れ替えて経験値を分け合う
            wl = (mon or {}).get("level")
            if wl is None:
                rng_ = wild_level_range(species, runner.pos[0]) if runner.pos else None
                wl = rng_[1] if rng_ else 99
            # 任意コード実行の準備で育てるとき（ace_train）は、場所を「野生の最高レベル ≤ いまのレベル + 2」で選んでいるので、
            # 相手が同じレベルまでなら自分で戦う（2 以上高くないと入れ替える決まりだと、16 ばんどうろでほとんど毎回リザードンと
            # 経験値を分け合い、育つのが半分の速さになった。2026-12-10）。HP が少なければ上で入れ替える
            margin = 0 if getattr(runner, "ace_train", False) else 2
            return "train" if lv0 >= wl + margin else "fight"
        return "fight" if runner.leveling else "run"

    def catch_role(species, party):
        """捕まえたポケモンの役割（手持ちの記録の role）。均等なレベル上げは role が "dex" のポケモンを育てない。
        2026-12-09 ユーザー「ズバットは育成しなくて良い / 図鑑埋めのためだけに捕まえたポケモンはレベル上げしなくて良い」。
        hm: 秘伝技要員（手持ちにまだ同じ系統がいない HM_SLAVES の種類）/ static: 固定シンボル（カビゴンなど）/ dex: それ以外"""
        if runner.static_catch:
            return "static"
        have = {p_["species"] for p_ in party}
        if any(species == sl["want"] and not (set(sl["line"]) & have) for sl in HM_SLAVES):
            return "hm"
        return "dex"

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
        # 戦闘の画面で読めたレベル（出現表の範囲に入るときだけ入っている）を先に使う
        lv = (runner.static_catch or {}).get("level") or (mon or {}).get("level") or wild_level(species, where) or 1
        mon_ = {"species": species, "level": lv, "gender": g, "moves": bdata.wild_moves(species, lv),
                "note": f"{time.strftime('%Y-%m-%d')} 道中で捕獲（autoplay）。レベルは出現表の中央の見込み（未確認）",
                "role": catch_role(species, party)}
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
        ready_check(boss, party_, gs)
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

    READY_WIN = 0.9          # 相手のどのポケモンにも、手持ちのだれかがこの確率以上で勝てれば挑む

    def best_answers(party_, boss_party, lv_over=None):
        """相手のポケモンごとに、手持ち（図鑑のためだけのポケモンは除く）でいちばん勝ちやすい (勝つ確率, 種類)。
        lv_over={uid: レベル} でレベルを置き換えて見積もる（HP は満タン、技の PP は満タンとみなす）"""
        from battle.brain import matchup
        out = []
        for o in boss_party:
            ivs_ = {k: o.get("iv", 0) for k in ("HP", "Attack", "Defense", "Speed", "SpAttack", "SpDefense")}
            best_ = (0.0, None)
            for p_ in party_:
                if p_.get("role") == "dex":
                    continue
                q = dict(p_)
                if lv_over and uid_of(p_) in lv_over:
                    q["level"] = lv_over[uid_of(p_)]
                try:
                    m = matchup(q, o["species"], runner.pos[0] if runner.pos else None, opp_level=o["level"],
                                opp_moves=o.get("moves"), opp_ivs=ivs_)
                except Exception:
                    continue
                if m and m["p_win"] > best_[0]:
                    best_ = (m["p_win"], p_["species"])
            out.append((o["species"], o["level"]) + best_)
        return out

    def ready_check(boss, boss_party, gs):
        """2026-12-09 カスミのスターミー Lv21 に、リザード Lv29 は 0.59（最高レベルの目安 Lv24 は越えていた）。
        撃ち合いの見込み（battle.brain.matchup）で、相手のどのポケモンにもだれかが READY_WIN 以上で勝てるかを見る。
        足りなければ、いちばん少ないレベル上げで足りるようになるポケモンを先頭にして育てる"""
        party_ = load_party()
        now = best_answers(party_, boss_party)
        weak_ = [r for r in now if r[2] < READY_WIN]
        log(f"  {boss[0]} への見込み: " + "、".join(f"{s[8:]} Lv{l} → {b[8:] if b else 'なし'} {p:.2f}" for s, l, p, b in now))
        if not weak_:
            return
        plan_ = None
        for k, p_ in enumerate(party_):
            if p_.get("role") == "dex":
                continue
            for add in range(1, 9):
                lv_ = (p_.get("level") or 1) + add
                if all(r[2] >= READY_WIN for r in best_answers(party_, boss_party, {uid_of(p_): lv_})):
                    if plan_ is None or add < plan_[0]:
                        plan_ = (add, k, lv_)
                    break
        if plan_ is None:
            raise Stop(f"{boss[0]} に勝てる見込みが足りない（{weak_}）。Lv+8 まで育てても足りる手持ちがいない")
        add, k, lv_ = plan_
        add, lv_ = add + 1, lv_ + 1      # 個体値・能力の見積もりの誤差の分（実機のリザードの攻撃は見積もりより低かった）
        sp_ = party_[k]["species"]
        gmap = grind_map(boss[0], runner.pos[0] if runner.pos else None)
        log(f"  {boss[0]} の前に {sp_} を Lv{lv_} まで育てる（あと {add}。{gmap}）")
        if not a.real or gmap is None:
            return
        train_member(k, lv_, gmap, gs)

    def train_member(k, goal, gmap, gs):
        """手持ちの k 番目を先頭にして、gmap の草むらで goal まで育てる。終わったらメインを先頭に戻して回復する"""
        from party_tool import PartyTool, Stop as PartyStop
        from controller.runner import Ctx

        def to_front(i):
            if i == 0:
                return
            tool = PartyTool(runner.src, runner.pad, log=log)
            try:
                tool.swap(0, i)
            except PartyStop as e:
                raise Stop(f"手持ちの並べ替えができない: {e}")
            finally:
                tool.close_party()
                runner.wait_field(Ctx(), prior=[runner.pos[0]] if runner.pos else [], expect=runner.pos)
            pl = load_party()
            pl[0], pl[i] = pl[i], pl[0]
            save_party(pl)
        pl = load_party()
        uid_t = uid_of(pl[k])
        others = [j for j, p_ in enumerate(pl) if j != k and p_.get("role") != "dex"] or [j for j in range(len(pl)) if j != k]
        strong = pl[max(others, key=lambda j: pl[j].get("level") or 0)]["species"]
        old_main, old_trainees = runner.main_species, set(runner.trainees)
        to_front(k)
        runner.main_species, runner.trainees, runner.balancing = strong, {load_party()[0]["species"]}, load_party()[0]["species"]
        runner.leveling = True
        try:
            runner.grind(gmap, gs, lambda: next((p_.get("level") or 0 for p_ in load_party() if uid_of(p_) == uid_t), 0) >= goal,
                         max_battles=300)
        finally:
            runner.leveling = False
            runner.balancing = None
            runner.main_species, runner.trainees = old_main, old_trainees
            pl = load_party()
            mi = next((j for j, p_ in enumerate(pl) if p_.get("role") == "main"), None)
            if mi not in (None, 0):
                to_front(mi)
        log(f"  育て終わり: {[(p_['species'], p_.get('level')) for p_ in load_party() if uid_of(p_) == uid_t]}。回復する")
        runner.heal(gs)
    # 覚えない技（ユーザーの指示。data/run_settings.json の decline_moves、例 ちょうおんぱ）
    try:
        rs_ = json.loads((DATA / "run_settings.json").read_text(encoding="utf-8"))
        runner.decline_moves = {x.split(":")[-1] for x in rs_.get("decline_moves", [])}
    except (OSError, ValueError):
        pass


    runner.train_member = train_member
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
        if n and op.get("item") != "ITEM_POKE_BALL":
            from battle import items as IT_
            b_ = IT_.load_bag()
            IT_.add(b_, op["item"], n)
            IT_.save_bag(b_)
        if n and op.get("item") == "ITEM_POKE_BALL":
            runner.balls = (runner.balls or 0) + n
            tally["balls"] = runner.balls
            save_tally()
        runner.pos = list(pos)

    runner.mart_hook = mart_hook

    # ---------- 回復の道具（2026-12-09 ユーザー「傷薬とかの回復アイテムを適宜買ったり使ったりして」） ----------
    from battle import items as IT

    def item_hook():
        """フィールドで回復の道具を使って、HP の減った手持ちと、だれのか分かっている状態異常を直す。
        手持ち画面で HP を読み、バッグの記録（bag.json）で足りるかを先に確かめる。足りなければ使わずに False
        （ポケモンセンターへ）。全部直せたら True"""
        from party_tool import PartyTool, Stop as PartyStop
        from bag_tool import BagTool, Stop as BagStop
        from battle.brain import my_mon
        bag = IT.load_bag()
        if not bag:
            return False
        try:
            pt = PartyTool(runner.src, runner.pad, log=log)
            ps = pt.open_party()
            pt.close_party()
        except PartyStop as e:
            raise Stop(f"手持ち画面を読めない: {e}")
        party = load_party()
        plan, left = [], dict(bag)
        for k, p_ in enumerate(party):
            u = uid_of(p_)
            sl = ps["slots"][k] if k < len(ps["slots"]) else {}
            h = sl.get("hp_frac")
            if h is None:
                return False
            runner.member_hp[u] = h
            if h <= 0:
                return False                       # 倒れている: センターで
            st = _status_code_of(runner.conds.get(u, []))
            if st:
                it = IT.cure_item(left, st)
                if not it:
                    return False
                plan.append((it, k, u))
                IT.add(left, it, -1)
            if h < runner.trainer_hp:
                mx = my_mon(p_).stats()["HP"]
                miss = round((1 - h) * mx)
                while miss > mx * (1 - runner.trainer_hp):
                    it = IT.best_hp_item(left, miss)
                    if not it:
                        return False
                    plan.append((it, k, u))
                    IT.add(left, it, -1)
                    miss -= mx if IT.HEAL_HP[it] is None else IT.HEAL_HP[it]
        if not plan:
            return False
        log("  回復の道具を使う: " + "、".join(f"{IT.NAME_JA.get(it, it)}→{u}" for it, _, u in plan))
        bt = BagTool(runner.src, runner.pad, log=log)
        try:
            bt.open_from_field()
            for it, k, u in plan:
                r = bt.use_on(it, k)
                if r["used"]:
                    IT.add(bag, it, -1)
                    est = None
                    if it in IT.HEAL_HP:
                        # 回復量からの見積もり。読み直した HP はゲージが伸びきる前のことがある（2026-12-09 実機:
                        # いいキズぐすりで 0.438 → 0.5 と読んだ）ので、大きい方を使う
                        mx = my_mon(party[k]).stats()["HP"]
                        add = 1.0 if IT.HEAL_HP[it] is None else IT.HEAL_HP[it] / max(1, mx)
                        est = min(1.0, (runner.member_hp.get(u) or 0) + add)
                    got = [v for v in (r.get("hp_after"), est) if v is not None]
                    if got:
                        runner.member_hp[u] = max(got)
                    if it in IT.CURE:
                        from recognition.text_events import MAJOR_CONDS
                        runner.conds[u] = [c for c in runner.conds.get(u, []) if c not in MAJOR_CONDS]
        except BagStop as e:
            raise Stop(f"バッグで道具を使えない: {e}")
        finally:
            IT.save_bag(bag)
            try:
                bt.close_to_field()
            except BagStop:
                pass
        runner.status_bad = any(_status_code_of(c) for c in runner.conds.values())
        lead = uid_of(party[0]) if party else None
        runner.last_hp = runner.member_hp.get(lead, runner.last_hp)
        runner._save_hp()
        return (not runner.status_bad) and all(v >= runner.heal_hp for v in runner.member_hp.values())

    def _status_code_of(conds):
        from controller.runner import _status_code
        return _status_code(conds)

    runner.item_hook = item_hook

    shopped = set()
    BALL_STOCK = 10

    def shop_hook(center_map, gs_):
        """ポケモンセンターで回復したあと、同じ町のショップで回復の道具を買い足す（bag.json の数が少ない分）。
        お金が足りなければ買える分だけ。同じ町では一度の起動で1回"""
        town = center_map.replace("_POKEMON_CENTER_1F", "")
        mart = town + "_MART"
        if mart in shopped or mart not in IT.mart_lists():
            return
        bag = IT.load_bag()
        want = IT.shopping_list(mart, bag)
        items_ = IT.mart_lists().get(mart) or []
        if "ITEM_POKE_BALL" in items_ and runner.balls is not None and runner.balls < BALL_STOCK:
            # ボールが少なければ先に買う（図鑑埋め・秘伝技要員。回復の道具より先）
            want = [("ITEM_POKE_BALL", items_.index("ITEM_POKE_BALL"), IT.prices().get("ITEM_POKE_BALL", 200),
                     BALL_STOCK - runner.balls)] + want
        if not want:
            return
        shopped.add(mart)
        log(f"  回復の道具を買い足す: {mart} " + "、".join(f"{IT.NAME_JA.get(it, it)}×{n}" for it, _, _, n in want))
        for it, idx, price, n in want:
            op = {"op": "mart", "target": "npc", "map": mart, "x": 2, "y": 5, "face": "UP", "script": f"{mart}_Clerk",
                  "answers": [], "item": it, "index": idx, "price": price, "qty": [n]}
            before = (sum(IT.load_bag().values()), runner.balls)
            runner.run_op(op, gs_, allow_menu=True)
            if (sum(IT.load_bag().values()), runner.balls) == before:
                log("  買えなかった（お金が足りない）。買い足すのをやめる")
                break

    runner.shop_hook = shop_hook

    # ---------- ひでんマシンを覚えさせる・自転車を登録する ----------
    bike_path = DATA / "story_replay" / "bike.json"
    try:
        runner.bike_ok = bool(json.loads(bike_path.read_text(encoding="utf-8")).get("registered"))
    except (OSError, ValueError):
        runner.bike_ok = False

    def teach_hook(op):
        """ひでんマシンを覚えさせる。だれに・どの技を忘れるかは battle/hm_plan.py（秘伝技要員を優先。
        忘れる技は この先の強い相手への効き目がいちばん下がらない技）。わざマシンはここでは使わない（ユーザーの許可が要る）"""
        from teach_tool import TeachTool, Stop as TeachStop
        from battle.hm_plan import teach_target
        from battle import data as bdata_
        if not str(op.get("item", "")).startswith("ITEM_HM"):
            raise Stop(f"{op.get('item')} はわざマシン。1 回しか使えないので、ユーザーの許可なしに使わない")
        party_ = load_party()
        k, f = teach_target(op, party_, hm_slaves=a.hm_slaves)
        if k is None:
            raise Stop(f"ひでんマシンを覚えさせられない: {f}")
        mv = list(party_[k].get("moves") or [])
        fi = mv.index(f) if (f and len(mv) >= 4 and f in mv) else None
        log(f"  {op['move']} を {party_[k]['species']}（{k + 1} 番目）に覚えさせる"
            + (f"（{f} を忘れる）" if fi is not None else ""))
        tt = TeachTool(runner.src, runner.pad, log=log)
        try:
            tt.open_tm_case()
            ok = tt.teach(op["move"], k, fi)
        except TeachStop as e:
            raise Stop(f"ひでんマシンを覚えさせられない: {e}")
        finally:
            try:
                tt.close_case()
            except TeachStop:
                pass
            runner.wait_field(__import__("controller.runner", fromlist=["Ctx"]).Ctx(),
                              prior=[runner.pos[0]] if runner.pos else [], expect=runner.pos)
        if not ok:
            raise Stop(f"{op['move']} を覚えたと確かめられない（文が読めなかった）。画面を確かめる")
        pl = load_party()
        p_ = pl[k]
        pp = list(p_.get("pp") or [None] * len(p_.get("moves") or []))
        maxpp = (bdata_.moves().get(op["move"]) or {}).get("pp")
        if fi is not None:
            p_["moves"][fi] = op["move"]
            if fi < len(pp):
                pp[fi] = maxpp
        else:
            p_["moves"] = list(p_.get("moves") or []) + [op["move"]]
            pp.append(maxpp)
        p_["pp"] = pp
        save_party(pl)
        log(f"  {p_['species']} の技: {p_['moves']}")

    runner.teach_hook = teach_hook

    def after_op_hook(op, gs_):
        """自転車をもらったら（ハナダの自転車屋）SELECT に登録して、乗れるマップでは自転車で進む
        （2026-12-09 ユーザー「走れるフィールドでは走り以上のスピードで移動して」）"""
        if op.get("script") != "CeruleanCity_BikeShop_EventScript_Clerk" or runner.bike_ok:
            return
        from teach_tool import TeachTool, Stop as TeachStop
        try:
            TeachTool(runner.src, runner.pad, log=log).register_key("じてんしゃ")
        except TeachStop as e:
            log(f"  自転車を登録できなかった（走って進む）: {e}")
            return
        finally:
            runner.wait_field(__import__("controller.runner", fromlist=["Ctx"]).Ctx(),
                              prior=[runner.pos[0]] if runner.pos else [], expect=runner.pos)
        runner.bike_ok = True
        bike_path.write_text(json.dumps({"registered": True, "t": time.strftime("%Y-%m-%d %H:%M:%S")}), encoding="utf-8")
        log("  自転車を SELECT に登録した。乗れるマップでは自転車で進む")

    runner.after_op_hook = after_op_hook

    def battle_item_hook(item, slot):
        from bag_tool import BagTool, Stop as BagStop
        bt = BagTool(runner.src, runner.pad, log=log)
        try:
            bt.open_in_battle()
            r = bt.use_on(item, slot, in_battle=True)
        except BagStop as e:
            log(f"  戦闘中に道具を使えない: {e}。戦闘コマンドへ戻る")
            bt.back_to_battle()
            return False
        if r["used"]:
            bag = IT.load_bag()
            IT.add(bag, item, -1)
            IT.save_bag(bag)
        return r["used"]

    runner.battle_item_hook = battle_item_hook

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

    def fly_hook(moves, land):
        """そらをとぶ を覚えているポケモン（記録の順番）で、地図のカーソルを moves の通りに動かしてとぶ"""
        from party_tool import PartyTool, Stop as PartyStop
        party = load_party()
        slots = [i for i, p_ in enumerate(party) if "MOVE_FLY" in (p_.get("moves") or [])]
        if not slots:
            raise Stop("そらをとぶ を覚えているポケモンが記録に無い")
        try:
            PartyTool(runner.src, runner.pad, log=log).fly(slots[0], moves)
        except PartyStop as e:
            raise Stop(f"そらをとぶ を使えない: {e}")
        log(f"  {party[slots[0]].get('species')} の そらをとぶ で {land[0]} へ")

    runner.fly_hook = fly_hook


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
            if "state_end" in st:
                # 終わりの状態もずらす（2026-12-09 ずらしておらず、シルフの段階の終わりの状態が別の段階のものになり、
                # 扉・ライバルの変数が無いとみなして「経路なし」になった）
                st["state_end"] = st["state_end"] + off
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
        f = self.cap.frame(max_age=0.15)
        # 撮影スレッドがこの画像を読み込んでからの経過（デバッグ表示の「映像との時間差」。カメラ内部の遅れは含まない）
        try:
            self.last_age_ms = round((time.monotonic() - self.cap._t) * 1000, 1)
        except Exception:
            self.last_age_ms = None
        return f

    def close(self):
        self.cap.close()


def main(argv=None):
    # ログに「¥」など cp932 に無い字が入っても止まらない（2026-12-08 ニビの店で UnicodeEncodeError で落ちた）
    for f_ in (sys.stdout, sys.stderr):
        try:
            f_.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser()
    ap.add_argument("--stages", default="story1-story3")
    ap.add_argument("--start-op", type=int, default=0)
    ap.add_argument("--last-op", type=int, default=None, help="最後の段階はこの手順番号で終える")
    ap.add_argument("--allow-gift", action="store_true", help="ポケモンをもらう手順も実行する（DRY_RUN の検証用）")
    ap.add_argument("--collect-maps", default="", help="始めに道具を取りに行くマップ（カンマ区切り。前に取り残したもの）")
    ap.add_argument("--collect", action="store_true", help="手順の合間に、いるマップの道具を集める")
    ap.add_argument("--ace-prep", action="store_true",
                    help="任意コード実行の準備（メールバグに要るカモネギ・バリヤード Lv33 をそろえる。scripts/ace_prep.py）。段階は進めない")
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
    ap.add_argument("--all-trainers", action="store_true",
                    help="段階を終えるたびに、通ったマップのまだ戦っていないトレーナーと戦う（ジムリーダー・ライバル・ボスは除く）")
    ap.add_argument("--defer-rng", action="store_true",
                    help="もらう・固定シンボルのポケモンの手順で止まらず、後回しの一覧（rng_pending.json）に書いて先へ進む")
    ap.add_argument("--hm-slaves", action="store_true",
                    help="秘伝技要員（HM_SLAVES: ニドラン♂・オニスズメ）が手持ちにいなければ、通ったマップで捕まえる")
    ap.add_argument("--slave-battles", type=int, default=120, help="秘伝技要員を探して1つのマップで戦う回数の上限")
    ap.add_argument("--balance", action="store_true",
                    help="段階を終えるたびに、手持ちのいちばん高いレベル − --balance-gap に届かないポケモンを、"
                         "先頭に置いて通ったマップの草むらで育てる（2026-12-08 ユーザー「パーティをバランスよくレベル上げてね」）")
    ap.add_argument("--balance-gap", type=int, default=5, help="均等なレベル上げで許すレベルの差")
    ap.add_argument("--no-heal-first", action="store_true",
                    help="始めに回復しない（実機で手持ちの HP の記録が無いときは、既定で始めに回復する。2026-12-09 起動し直した直後に、"
                         "毒で HP の減ったリザードがトレーナー戦で倒れた）")
    ap.add_argument("--heal-first", action="store_true",
                    help="始めにポケモンセンターで回復する（起動し直したあとは手持ちの HP が分からず、倒れたままでも回復しない）")
    ap.add_argument("--balance-battles", type=int, default=60,
                    help="均等なレベル上げで 1 匹に戦う野生戦の上限。届かなければストーリーを進めてトレーナー戦でも育てる"
                         "（2026-12-09 ユーザー「トレーナー戦でレベル上げしても良い」）。次の段階のあとで続ける")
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
        # ブラウザーの再開ボタン（scripts/run_control.py）が同じ指定で始められるよう、起動の指定を残す
        try:
            (LOGS / "last_run.json").write_text(json.dumps({"script": "autoplay.py", "argv": sys.argv[1:], "t": stamp},
                                                           ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass

        def progress(stage_name, op_i):
            try:
                (LOGS / "autoplay_progress.json").write_text(json.dumps(
                    {"stage": stage_name, "op": op_i, "t": time.strftime("%Y-%m-%d %H:%M:%S")}, ensure_ascii=False),
                    encoding="utf-8")
            except OSError:
                pass
        runner.progress_hook = progress
        runner.start_text_thread(15.0)       # 文の見張りを毎秒15回（ev_train と同じ。主の処理の合間だけだと文が途中で切れる）
    runner.defer_rng = a.defer_rng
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
        gs_ = stage_gs(st)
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
                from controller.runner import StopRequested as _SR
                if isinstance(e, _SR) or not ("野生戦の上限" in str(e) or "草むら" in str(e)):
                    raise
                log(f"  図鑑埋め: {m_} は見送る（{e}）")
            left = [sp for sp in missing if not dex.has(sp)]
            log(f"  図鑑埋め: {m_} 終わり（残り {left}、捕まえた数 {dex.count()}、ボール {runner.balls}）")
            runner.heal(gs_)
        con.close()

    def stage_maps(st):
        maps = []
        for o in st["ops"]:
            for m_ in (o.get("map"), (o.get("expect_after") or [None])[0]):
                if m_ and m_ not in maps:
                    maps.append(m_)
        return maps

    def stage_gs(st):
        snap_i = st.get("state_end", st["ops"][-1].get("state_before") if st["ops"] else st.get("state_start"))
        g_ = GameState.from_json(_dumps(snaps[snap_i]))
        g_.flags |= {k for k in load_collected() if k.startswith("FLAG_HIDE_")}    # 拾って消えたボール
        from controller.runner import load_flags_extra
        g_.flags |= load_flags_extra()           # 実機で開けた扉など（段階の状態に入っていないフラグ）
        return g_

    def restock(gs_, want=20):
        """モンスターボールを近くのフレンドリィショップで買い足す（店の並びの 1 番目がモンスターボールの店だけ）"""
        here = runner.pos[0] if runner.pos else None
        near = {here} if here else set()
        for _ in range(4):
            near |= {n for m_ in list(near) for n in runner.graph.get(m_, ())}
        best = None
        for mart in sorted(m_ for m_ in near if m_ and m_.endswith("_MART")):
            first = MART_FIRST_ITEM.get(mart)
            if first != "ITEM_POKE_BALL":
                continue
            r = runner.plan((mart, 2, 5), gs_)
            if r.get("found") and (best is None or r["cost"] < best[0]):
                best = (r["cost"], mart)
        if best is None:
            raise Stop("ボールを買い足したいが、近くにモンスターボールを売る店が見つからない")
        mart = best[1]
        log(f"  ボールを買い足す: {mart}（いま {runner.balls} 個）")
        op = {"op": "mart", "target": "npc", "map": mart, "x": 2, "y": 5, "face": "UP", "script": f"{mart}_Clerk",
              "answers": [], "item": "ITEM_POKE_BALL", "index": 0, "price": 200,
              "qty": [q for q in (30, 20, 15, 10, 5) if q <= max(want, 5)]}
        runner.run_op(op, gs_, allow_menu=True)

    EXTRA_DEFEATED = DATA / "story_replay" / "defeated_extra.json"

    def extra_defeated():
        try:
            return set(json.loads(EXTRA_DEFEATED.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            return set()

    def mail_doubles_kept():
        """メールバグ（はたきおとす + リサイクル）にはダブルバトルが要る（data/research/ace_plan.md）。
        カントーのダブルバトルの相手（pokefirered trainers.h の doubleBattle）を、メールバグが済むまで道中で倒さずに残す。
        済んだら data/research/mail_glitch.json に {"done": true} を書く（2026-12-09 ユーザー「メールバグの準備も進めて」）"""
        f = DATA / "research" / "mail_glitch.json"
        try:
            if json.loads(f.read_text(encoding="utf-8")).get("done"):
                return set()
        except (OSError, ValueError):
            pass
        return set(MAIL_DOUBLES)

    def item_sweep(st, visited0):
        """段階で通っただけのマップ（手順の無い階・道路）の道具も取る。手順の合間の道具集め（run_stage の collect）は
        手順のあるマップしか回らない（2026-12-09 ユーザー「ポケモンタワーで きよめのおふだ 拾った?」: 3〜5F を通っただけで、
        きよめのおふだ・きんのたま など 8 個を取っていなかった）"""
        gs_ = stage_gs(st)
        maps = [m_ for m_ in runner.visited_maps if m_ not in visited0]
        for m_ in maps:
            if m_ not in w.maps:
                continue
            try:
                got = runner.collect_items(m_, gs_)
            except Stop as e:
                from controller.runner import StopRequested as _SR
                if isinstance(e, _SR):
                    raise
                log(f"  道具集め: {m_} は見送る（{e}）")
                continue
            if got:
                log(f"  道具集め: 通っただけの {m_} で {got} を取った")

    def trainer_sweep(st):
        """2026-12-08 ユーザー「NPC戦は不都合がなければ全て道中で終わらせて欲しい」。段階で通ったマップの、まだ戦っていない
        トレーナーに話しかけて戦う（近い順）。ジムリーダー・ライバル・ボスは手順のとおりに戦うので除く。
        行けない（段差の向こう・まだ開かない扉など）トレーナーは見送り、次にそのマップを通ったときにまた試す"""
        DIRS_ = {(0, -1): "UP", (0, 1): "DOWN", (-1, 0): "LEFT", (1, 0): "RIGHT"}
        SKIP = ("TRAINER_LEADER_", "TRAINER_RIVAL_", "TRAINER_BOSS_", "TRAINER_CHAMPION", "TRAINER_ELITE_FOUR_")
        gs_ = stage_gs(st)
        keep = mail_doubles_kept()
        done_ = extra_defeated()
        beaten = set(getattr(gs_, "defeated_trainers", set())) | done_
        gs_.defeated_trainers = set(beaten)
        flags = getattr(gs_, "flags", set())
        todo = []
        for m_ in stage_maps(st):
            m = w.maps.get(m_)
            if m is None:
                continue
            for n in m.npcs:
                tids = n.get("trainer_ids") or []
                if not tids or any(t.startswith(SKIP) for t in tids) or all(t in beaten for t in tids):
                    continue
                if set(tids) & keep:
                    log(f"  トレーナー: {n['script']}（{tids}）はメールバグに使うダブルバトルなので、済むまで戦わない")
                    continue
                if n.get("flag") not in (None, "0") and n["flag"] in flags:
                    continue                    # 旗で消えている人（ロケット団の去ったあとなど）
                todo.append((m_, n, tids))
        if not todo:
            return
        log(f"  トレーナー: まだ戦っていない {len(todo)} 人と戦う（{sorted({t[0] for t in todo})}）")
        while todo:
            best = None
            for k, (m_, n, tids) in enumerate(todo):
                m = w.maps[m_]
                for (dx, dy), face in DIRS_.items():
                    sx, sy = n["x"] - dx, n["y"] - dy          # 人から見て face と逆の側に立つ
                    if not m.inside(sx, sy) or m.collision[sy, sx]:
                        continue
                    r = runner.plan((m_, sx, sy), gs_)
                    if r.get("found") and (best is None or r["cost"] < best[0]):
                        best = (r["cost"], k, sx, sy, face)
            if best is None:
                log(f"  トレーナー: 残り {[t[1]['script'] for t in todo]} は今は行けない。次に通ったときに試す")
                return
            _, k, sx, sy, face = best
            m_, n, tids = todo.pop(k)
            op = {"op": "talk", "target": "npc", "map": m_, "x": sx, "y": sy, "face": face, "script": n["script"],
                  "answers": [], "battle": tids, "trainers": tids, "note": "道中のトレーナー（ユーザーの指示で全員と戦う）"}
            log(f"[トレーナー] {n['script']}（{tids}）{m_} ({sx},{sy}) から {face}")
            try:
                runner.tm.set(next_action=f"道中のトレーナー {n['script']}")
            except Exception:
                pass
            try:
                runner.run_op(op, gs_)
            except Stop as e:
                # 歩いている途中で人にふさがれて、ほかの道が無い（2026-12-08 仮想ゲーム: ハナダのロケット団員）。
                # 戦う前の移動だけの失敗なので、このトレーナーは後回しにして次へ
                from controller.runner import StopRequested as _SR
                if isinstance(e, _SR) or "経路なし" not in str(e):
                    raise
                log(f"  トレーナー: {n['script']} へ行けなかった（{e}）。次に通ったときに試す")
                continue
            beaten |= set(tids)
            gs_.defeated_trainers = set(beaten)
            if a.real:
                done_ |= set(tids)
                EXTRA_DEFEATED.write_text(json.dumps(sorted(done_), ensure_ascii=False, indent=1), encoding="utf-8")

    def hm_slaves(st):
        """秘伝技要員（HM_SLAVES）が手持ちにいなければ、段階で通ったマップの草むらで捕まえる。ボールが足りなければ買い足す"""
        import sqlite3
        from common.paths import DB_PATH
        wanted = runner.slave_wanted()
        if not wanted:
            return
        maps = stage_maps(st)
        gs_ = stage_gs(st)
        con = sqlite3.connect(DB_PATH)
        try:
            for sl in HM_SLAVES:
                if sl["want"] not in runner.slave_wanted():
                    continue
                where = [m_ for m_ in maps if con.execute(
                    "SELECT 1 FROM wild_encounters WHERE map_id=? AND version='FIRERED' AND method='land' AND species=?",
                    (m_, sl["want"])).fetchone()]
                if not where:
                    continue
                m_ = where[0]
                if runner.balls is None or runner.balls <= runner.ball_floor + 2:
                    restock(gs_)          # 仮想ゲームでも店まで歩く道のりは確かめる
                log(f"  秘伝技要員: {m_} で {sl['want']}（{sl['role']}）を捕まえる（ボール {runner.balls}）")
                try:
                    runner.tm.set(next_action=f"秘伝技要員 {sl['want']} を捕まえる（{m_}）")
                except Exception:
                    pass

                def done(sl=sl):
                    if sl["want"] not in runner.slave_wanted():
                        return True
                    if runner.balls is not None and runner.balls <= runner.ball_floor:
                        raise Stop(f"秘伝技要員 {sl['want']} を捕まえる前に、ボールが予備（{runner.ball_floor} 個）まで減った")
                    return False
                if not a.real:
                    log("  （仮想ゲームでは手持ちの記録が増えないので、捕まえたとみなして先へ進む）")
                    continue
                try:
                    runner.grind(m_, gs_, done, max_battles=a.slave_battles)
                except Stop as e:
                    from controller.runner import StopRequested as _SR
                    if isinstance(e, _SR) or "野生戦の上限" not in str(e):
                        raise
                    log(f"  秘伝技要員: {m_} では出なかった（{e}）。次に通るマップで試す")
                    continue
                log(f"  秘伝技要員: {sl['want']} を手持ちに加えた。回復してから進む")
                runner.heal(gs_)
        finally:
            con.close()

    def balance(st):
        """2026-12-08 ユーザー「攻略のために、パーティをバランスよくレベル上げてね」。
        手持ちのいちばん高いレベル − balance_gap に届かないポケモンを、低い順に 1 匹ずつ手持ちの先頭に置き、
        段階で通ったマップの草むらで育てる。相手より 2 以上高ければ自分で戦い、そうでなければいちばん強いポケモンへ
        入れ替えて経験値を分け合う（wild の方針は policy の balancing。入れ替え・居続けは安全監視が認めたときだけ）。
        終わったら、いちばん強いポケモンを先頭に戻す（ストーリーの戦いは先頭から出る）"""
        import sqlite3
        from common.paths import DB_PATH
        from party_tool import PartyTool, Stop as PartyStop
        from controller.runner import Ctx
        from battle.brain import load_party, save_party
        party = load_party()
        if len(party) < 2:
            return
        # 図鑑埋めのためだけに捕まえたポケモン（role "dex"）は育てない（2026-12-09 ユーザー「ズバットは育成しなくて良い /
        # 図鑑埋めのためだけに捕まえたポケモンはレベル上げしなくて良い」）
        skip = [p_["species"] for p_ in party if p_.get("role") == "dex"]
        if skip:
            log(f"  均等なレベル上げ: 図鑑のために捕まえた {skip} は育てない")
        top = max((p_.get("level") or 0 for p_ in party if p_.get("role") != "dex"), default=0)
        target = top - a.balance_gap
        # メイン（role "main"。リザード）は最優先で、ほかの育てるポケモンのいちばん高いレベルまで上げる
        # （2026-12-09 ユーザー「リザードがメインだからリザードを優先的に育成して」）。ほかは そのあとで top − gap まで
        main_sp = next((p_["species"] for p_ in party if p_.get("role") == "main"), None)
        main_target = max((p_.get("level") or 0 for p_ in party if p_.get("role") not in ("dex", "main")), default=0)

        def goal_of(p_):
            return main_target if p_.get("role") == "main" else target

        def queue(pl):
            """育てる順: メインが目標に届いていなければメインを先に、あとはレベルの低い順"""
            q = [i for i, p_ in enumerate(pl) if p_.get("role") != "dex" and (p_.get("level") or 0) < goal_of(p_)]
            return sorted(q, key=lambda i: (pl[i].get("role") != "main", pl[i].get("level") or 0))
        weak = queue(party)
        if weak and party[weak[0]].get("role") == "main":
            log(f"  均等なレベル上げ: メインの {main_sp}（Lv{party[weak[0]].get('level')}）を先に Lv{main_target} まで上げる")
        if not weak:
            log(f"  均等なレベル上げ: 全員 Lv{target} 以上（最高 Lv{top}、差 {a.balance_gap} まで）。不要")
            return
        log(f"  均等なレベル上げ: Lv{target} に届かない {[(party[i]['species'], party[i].get('level')) for i in weak]}"
            f"（最高 Lv{top}、差 {a.balance_gap} まで）")
        if not a.real:
            log("  （仮想ゲームでは手持ちのレベルが記録に反映されないので、レベル上げは飛ばす）")
            return
        # 育てる場所: 段階で通ったマップの草むらのうち、野生の最高レベルが いちばん強いポケモン − 3 以下で、いちばん高い所
        con = sqlite3.connect(DB_PATH)

        def grass_cands(maps_):
            out_ = []
            for m_ in maps_:
                r_ = con.execute("SELECT MAX(max_level) FROM wild_encounters WHERE map_id=? AND version='FIRERED' AND method='land'",
                                 (m_,)).fetchone()
                if r_ and r_[0] and r_[0] <= top - 3:
                    out_.append((r_[0], m_))
            return out_
        smaps = list(stage_maps(st))
        cands = grass_cands(smaps)
        if not cands:
            # 段階で通ったマップに草むらが無い（町・建物・アジトだけの段階）。となりのマップ（道路のつながり）で育てる
            # （2026-12-09 アジト・エリカの段階で 2 回続けて見送り、オニドリル・ニドリーノが Lv24 のまま差が 20 を超えた）
            near_ = []
            for m_ in smaps:
                mo_ = w.maps.get(m_)
                for lst_ in (getattr(mo_, "connections", {}) or {}).values():
                    for nm_, _ in lst_:
                        if nm_ not in smaps and nm_ not in near_:
                            near_.append(nm_)
            cands = grass_cands(near_)
            if cands:
                log(f"  均等なレベル上げ: 段階で通ったマップに草むらが無いので、となりのマップ {[c_[1] for c_ in cands]} で育てる")
        con.close()
        if not cands:
            log("  均等なレベル上げ: 段階で通ったマップと、そのとなりに、安全に育てられる草むらが無い。次の段階で試す")
            return
        cands.sort(reverse=True)
        gs_ = stage_gs(st)
        here = runner.pos[0] if runner.pos else None
        strong_i = max(range(len(party)), key=lambda i: party[i].get("level") or 0)
        strong = party[strong_i]["species"]

        def to_front(i):
            """手持ちの i 番目を先頭にする（手持ち画面の ならびかえ。画面で確かめる）"""
            if i == 0:
                return
            tool = PartyTool(src, pad, log=log)
            try:
                tool.swap(0, i)
            except PartyStop as e:
                raise Stop(f"手持ちの並べ替えができない: {e}")
            finally:
                tool.close_party()
                runner.wait_field(Ctx(), prior=[runner.pos[0]] if runner.pos else [], expect=runner.pos)
            pl = load_party()
            pl[0], pl[i] = pl[i], pl[0]
            save_party(pl)

        old_main, old_trainees = runner.main_species, set(runner.trainees)
        from battle.brain import uid_of
        if any(uid_of(p_) not in runner.member_hp for p_ in party):
            # 起動し直したあとは手持ちの HP が分からず、いちばん強いポケモンへ入れ替えられない（毎回逃げるだけになる）。
            # 先に回復して HP を確かめる（2026-12-09 実機: 再開後のオニスズメが入れ替えられずに逃げ続けた）
            log("  均等なレベル上げ: 手持ちの HP が分からないポケモンがいる。先に回復する")
            runner.heal(gs_)
        try:
            for _ in range(len(party)):
                pl = load_party()
                lows = queue(pl)
                if not lows:
                    break
                i = lows[0]
                sp_ = pl[i]["species"]
                goal = goal_of(pl[i])
                others = [k for k, p_ in enumerate(pl) if k != i and p_.get("role") != "dex"] or [k for k in range(len(pl)) if k != i]
                strong = pl[max(others, key=lambda k: pl[k].get("level") or 0)]["species"]
                to_front(i)
                runner.main_species = strong
                runner.trainees = {load_party()[0]["species"]}
                runner.balancing = sp_
                done_ = False
                for lvmax, gmap in cands:
                    log(f"  均等なレベル上げ: {sp_}（Lv{load_party()[0].get('level')}）を先頭にして {gmap}（野生 最高 Lv{lvmax}）で "
                        f"Lv{goal} まで。倒すのは {strong}")
                    try:
                        runner.tm.set(next_action=f"均等なレベル上げ {sp_} → Lv{goal}（{gmap}）")
                    except Exception:
                        pass
                    try:
                        runner.grind(gmap, gs_, lambda: (load_party()[0].get("level") or 0) >= goal,
                                     max_battles=a.balance_battles)
                        done_ = True
                        break
                    except Stop as e:
                        from controller.runner import StopRequested as _SR
                        if isinstance(e, _SR):
                            raise          # 停止予約は理由の文に関係なく止まる（理由の「野生戦の上限」で別のマップへ進んでしまった）
                        if "野生戦の上限" in str(e):
                            # 上限まで戦った: ほかのマップでは続けず、ストーリーを進めてトレーナー戦でも育てる
                            log(f"  均等なレベル上げ: {gmap} で上限まで戦った（{e}）。ストーリーを進めてトレーナー戦でも育てる")
                            break
                        if "草むら" in str(e):
                            log(f"  均等なレベル上げ: {gmap} では続けられない（{e}）")
                            continue
                        raise
                    finally:
                        runner.balancing = None
                log(f"  均等なレベル上げ: {load_party()[0]['species']} Lv{load_party()[0].get('level')}"
                    + ("" if done_ else "（目標に届かず。次の段階で続ける）"))
                if not done_:
                    break
        finally:
            runner.balancing = None
            runner.main_species, runner.trainees = old_main, old_trainees
            pl = load_party()
            mi = next((k for k, p_ in enumerate(pl) if p_.get("role") == "main"), None)
            si = mi if mi is not None else max(range(len(pl)), key=lambda i: pl[i].get("level") or 0)
            if si != 0:
                to_front(si)
                log(f"  {pl[si]['species']}（{'メイン' if mi is not None else 'いちばん強い'}）を先頭に戻した")
        runner.heal(gs_)
        if here and runner.pos and runner.pos[0] != here:
            log(f"  均等なレベル上げを終えた（{here} から {runner.pos[0]} へ動いた。次の手順の goto で戻る）")

    try:
        if a.where and "," in a.where:
            # --where MAP,x,y: 座標も与える（霧のポケモンタワーなど一致度の低い所で、始めの位置推定が決まらず止まった。
            # 2026-12-09 実機。近くの低い一致度の候補を採れるようにする）
            m_, x_, y_ = a.where.split(",")
            a.where = m_
            runner.pos = (m_, int(x_), int(y_))
            log(f"  始めの位置を {runner.pos} とする（--where の座標）")
            if game is not None:
                game.fly_to(*runner.pos)          # 仮想ゲームも同じ位置から始める
        if a.where:
            from controller.runner import Ctx
            runner.wait_field(Ctx(), prior=[a.where])
        if a.real and runner.observe([a.where] if a.where else [])[0] != "field":
            log("  始めの画面がフィールドでない（戦闘の途中など）。手持ちの確認はしない")
        elif a.real:
            # 始めに手持ち画面を読み、並び・レベルを記録に合わせる（2026-12-09 実機: 先頭はリザードなのに記録はオニドリルが
            # 先頭のままだった。どこで食い違ったかは分からない）
            try:
                from party_tool import PartyTool, reconcile, save_screen
                from battle.brain import load_party, save_party
                pt_ = PartyTool(runner.src, runner.pad, log=log)
                try:
                    scr_ = pt_.read()
                finally:
                    pt_.close_party()
                save_screen(scr_)
                pl_, notes_ = reconcile(load_party(), scr_)
                if notes_ or [p_["species"] for p_ in pl_] != [p_["species"] for p_ in load_party()]:
                    save_party(pl_)
                    log("  手持ちの記録を画面に合わせた: " + ("、".join(notes_) or "並び順"))
                else:
                    log("  手持ちの記録は画面と同じ")
            except Exception as e_:
                log(f"  始めの手持ちの確認に失敗（記録のまま進む）: {e_}")
        if a.real and not a.no_heal_first and (a.heal_first or not runner.member_hp):
            log("  始めに回復する（手持ちの HP・状態異常の記録が無い）")
            runner.heal(stage_gs(stages[0]))
        if a.collect_maps and stages:
            # 前に通っただけで道具を取り残したマップを、最初に回って取る（ポケモンタワー 3〜5F・7F など）
            for m_ in [x for x in a.collect_maps.split(",") if x]:
                got = runner.collect_items(m_, stage_gs(stages[0]))
                log(f"  道具集め（指定）: {m_} で {got or '取れる道具なし'}")
            runner.heal(stage_gs(stages[0])) if runner.needs_heal() else None
        if a.ace_prep:
            # 任意コード実行の準備（メールバグの手持ち: カモネギ・バリヤード Lv33）。終わったら段階は進めない
            from ace_prep import AcePrep
            try:
                AcePrep(runner, a, log, stage_gs(stages[0]), runner.train_member, restock).run()
            except RuntimeError as e_:
                raise Stop(f"任意コード実行の準備: {e_}")
            stages = []
        for k, st in enumerate(stages):
            n0 = len(runner.trace)
            visited0 = set(runner.visited_maps)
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
            if a.collect:
                item_sweep(st, visited0)
            if a.all_trainers:
                trainer_sweep(st)
            if a.hm_slaves:
                hm_slaves(st)
            if a.dex_sweep:
                dex_sweep(st)
            if a.balance:
                balance(st)
            if a.real and getattr(runner, "progress_hook", None):
                runner.progress_hook(st["stage"], len(st["ops"]))     # 段階を終えた（再開は次の段階から）
    except Stop as e:
        summary["stopped"] = str(e)
        log(f"停止: {e}")
        if runner.text.history:
            log("最近の画面の文: " + " / ".join(runner.text.recent(8)))
        if a.real:
            # 停止時の画面・認識・入力・内部状態・経路・戦闘の判断・M5Stack を logs/stops/ に残す（telemetry/dump.py）
            from telemetry.dump import dump_stop
            d_ = dump_stop(runner, str(e), log, pad=pad, src=src)
            summary["stop_dump"] = str(d_) if d_ else None
    except Exception as e:
        # 想定外の例外でも、ボタンを離してから止まり、調べるための情報を残す
        summary["stopped"] = f"例外: {e!r}"
        log(f"停止（想定外の例外）: {e!r}")
        try:
            pad.cancel()
        except Exception:
            pass
        if a.real:
            from telemetry.dump import dump_stop
            dump_stop(runner, summary["stopped"], log, pad=pad, src=src)
        raise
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
