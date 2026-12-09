"""任意コード実行の準備（メールバグの手持ちをそろえる）。autoplay.py --ace-prep から呼ぶ。

2026-12-09 ユーザー「任意コード実行の準備を進めて」。ファイアレッドはメールバグ（？？？のメール）が任意コード実行の前提
（data/research/ace_plan.md）。ここでは、メールバグに要る手持ちをそろえる:
  1. カモネギ（はたきおとす）: 16〜18 ばんどうろでオニスズメ（Lv20 か 22）を捕まえ、クチバの家（VermilionCity_House2）で交換する。
     交換で来るカモネギは出したポケモンと同じレベル。Lv21 で はたきおとす を覚えるので、Lv20 なら 1 つ育てる
  2. バリヤード（リサイクル）: 24・25 ばんどうろでケーシィを捕まえ（1 ターン目にテレポートで逃げるので、弱らせずにボール）、
     2 ばんどうろの家（Route2_House）で交換する
  3. バリヤードを Lv33（リサイクル）まで育てる。リサイクル は必ず覚え、カモネギの はたきおとす は忘れない（battle/moveplan.py）
レトロメールを買う・メールバグを起こす（ダブルバトル）は、この次の段階（まだ作っていない）。
済んだものは手持ちの記録（party.json）から決めるので、途中で止まっても続きから始まる。
"""
import time

from battle.brain import load_party, save_party

FARFETCHD_TRADE = {"map": "MAP_VERMILION_CITY_HOUSE2", "x": 4, "y": 5, "face": "UP",
                   "script": "VermilionCity_House2_EventScript_Elyssa", "give": "SPECIES_SPEAROW",
                   "get": "SPECIES_FARFETCHD", "item": "ITEM_STICK", "flag": "FLAG_DID_CH_DING_TRADE"}
MIME_TRADE = {"map": "MAP_ROUTE2_HOUSE", "x": 7, "y": 3, "face": "UP",
              "script": "Route2_House_EventScript_Reyley", "give": "SPECIES_ABRA",
              "get": "SPECIES_MR_MIME", "item": None, "flag": "FLAG_DID_MIMIEN_TRADE"}
SPEAROW_MAPS = ["MAP_ROUTE16", "MAP_ROUTE17", "MAP_ROUTE18"]      # Lv20・22 が出る（Lv22 なら育てずに済む）
ABRA_MAPS = ["MAP_ROUTE24", "MAP_ROUTE25"]
MIME_GOAL = 33
FARF_GOAL = 21
MIME_TRAIN_MAP = "MAP_ROUTE16"
KEEP_OUT = ("SPECIES_CHARIZARD", "SPECIES_CHARMELEON", "SPECIES_FARFETCHD", "SPECIES_MR_MIME",
            "SPECIES_SPEAROW", "SPECIES_ABRA", "SPECIES_NIDORINO", "SPECIES_NIDOKING", "SPECIES_FEAROW")


class AcePrep:
    def __init__(self, runner, a, log, gs, train_member, restock):
        self.r, self.a, self.log, self.gs = runner, a, log, gs
        self.train_member, self.restock = train_member, restock
        # 仮想ゲーム（--real なし）では手持ちの記録（party.json）を書き換えない。写しの上で進める
        self.vparty = None if a.real else [dict(p) for p in load_party()]

    def party(self):
        return load_party() if self.vparty is None else self.vparty

    def save(self, pl):
        if self.vparty is None:
            save_party(pl)
        else:
            self.vparty = pl

    def has(self, species, min_level=0):
        return any(p.get("species") == species and (p.get("level") or 0) >= min_level for p in self.party())

    def slot_of(self, species):
        return next((i for i, p in enumerate(self.party()) if p.get("species") == species), None)

    # ---------------------------------------------------------------- 全体
    def run(self):
        self.log("[任意コード実行の準備] メールバグの手持ち（カモネギ・バリヤード Lv33）をそろえる")
        if not self.has("SPECIES_FARFETCHD"):
            if not self.has("SPECIES_SPEAROW"):
                self.catch("SPECIES_SPEAROW", SPEAROW_MAPS)
            self.trade(FARFETCHD_TRADE)
        else:
            self.log("  カモネギは手持ちにいる")
        # Lv20 のオニスズメと交換したら Lv20 のカモネギ。Lv21 で はたきおとす を覚える（必ず覚える。battle/moveplan.py）
        self.train_up("SPECIES_FARFETCHD", FARF_GOAL)
        if not self.has("SPECIES_MR_MIME"):
            if not self.has("SPECIES_ABRA"):
                self.catch("SPECIES_ABRA", ABRA_MAPS, now=True)
            self.trade(MIME_TRADE)
        else:
            self.log("  バリヤードは手持ちにいる")
        self.train_up("SPECIES_MR_MIME", MIME_GOAL)
        p = next((p for p in self.party() if p.get("species") == "SPECIES_MR_MIME"), None)
        if p and "MOVE_RECYCLE" in (p.get("moves") or []):
            self.log("[任意コード実行の準備] カモネギ（はたきおとす）とバリヤード（リサイクル）がそろった。"
                     "次はレトロメールを買って、セーブしてからメールバグ")
        else:
            self.log(f"[任意コード実行の準備] バリヤードの技（記録）: {p.get('moves') if p else None}。リサイクルを画面で確かめる")

    # ---------------------------------------------------------------- 育てる
    def train_maps(self):
        """草むらのある道路 [(野生のいちばん高いレベル, マップ)]（低い順。行けないマップは除く）"""
        import sqlite3
        from common.paths import DB_PATH
        con = sqlite3.connect(DB_PATH)
        try:
            rows = con.execute("SELECT map_id, MAX(max_level) FROM wild_encounters WHERE version='FIRERED' AND method='land'"
                               " AND map_id LIKE 'MAP_ROUTE%' GROUP BY map_id").fetchall()
        finally:
            con.close()
        import numpy as np
        out = []
        for mid, top in sorted(rows, key=lambda r: r[1]):
            # 行けるかは、草むらのマスのどれか 1 つへの経路で見る（grass_pair は 1 マップ 30 秒かかる）
            m = self.r.w.maps.get(mid)
            if m is None:
                continue
            ys, xs = np.where((m.encounter_type == 1) & (m.collision == 0))
            ok = False
            for x, y in list(zip(xs.tolist(), ys.tolist()))[::max(1, len(xs) // 4)][:4]:
                try:
                    if self.r.plan((mid, x, y), self.gs).get("found"):
                        ok = True
                        break
                except Exception:
                    pass
            if ok:
                out.append((top, mid))
        self.log(f"  育てる場所の候補: {[(m_.replace('MAP_', ''), t_) for t_, m_ in out]}")
        return out

    def train_up(self, species, goal):
        """species を goal まで育てる。野生のいちばん高いレベルが「いまのレベル + 2」以下の道路のうち、いちばん高い所で育て、
        レベルが上がったら次の道路へ移る（2026-12-10 ユーザー「バリやんに対して野生がレベル高すぎる」: Lv10 のバリヤードを
        野生 Lv18〜25 の 16 ばんどうろで育てようとしていた）"""
        maps = None
        while True:
            k = self.slot_of(species)
            if k is None:
                return
            lv = self.party()[k].get("level") or 1
            if lv >= goal:
                return
            maps = maps or self.train_maps()
            fit = [(top, m) for top, m in maps if top <= lv + 2]
            if not fit:
                fit = maps[:1]
            top, m = fit[-1]
            nxt = next((t for t, _m in maps if t > top), None)
            step_goal = min(goal, max(lv + 1, (nxt - 2) if nxt else goal))
            self.log(f"  {species} Lv{lv} を Lv{step_goal} まで {m}（野生は Lv{top} まで）で育てる（目標 Lv{goal}）")
            if not self.a.real:
                pl = self.party()
                pl[k]["level"] = step_goal
                self.save(pl)
                continue
            hf = self.party()[k].get("hp_frac_seen")
            if hf is not None and hf < getattr(self.r, "heal_hp", 0.5):
                # 育てるポケモンが ひんし・HP が少ない（手持ち画面で確かめた）。先頭にしても戦えず、逃げ続ける
                # （2026-12-10 実機: ひんしのバリヤードを先頭にして 16 ばんどうろで待った）。先に回復する
                self.log(f"  {species} の HP {hf:.0%}（手持ち画面）。育てる前に回復する")
                self.r.heal(self.gs)
                from battle.brain import load_party as _lp, save_party as _sp
                pl_ = _lp()
                for p_ in pl_:
                    p_["hp_frac_seen"] = 1.0       # ポケモンセンターで全員回復した
                _sp(pl_)
            self.r.ace_train = True
            try:
                self.train_member(k, step_goal, m, self.gs)
            finally:
                self.r.ace_train = False

    # ---------------------------------------------------------------- 手持ちの空き
    def free_slot(self):
        """手持ちが 6 匹なら 1 匹あずける。先頭（主力）・ひでん技を覚えている・メールバグに使うものは残し、
        図鑑のためだけのもの → レベルの低いものの順に選ぶ"""
        from battle.learn import HM_MOVES
        party = self.party()
        if len(party) < 6:
            return
        ok = [i for i, p in enumerate(party) if i != 0 and p.get("role") not in ("main", "ace")
              and p.get("species") not in KEEP_OUT and not (set(p.get("moves") or []) & HM_MOVES)]
        if not ok:
            raise RuntimeError("あずけてよいポケモンが手持ちにいない")
        k = min(ok, key=lambda i: (party[i].get("role") != "dex", party[i].get("level") or 0))
        sp = party[k]["species"]
        self.log(f"  手持ちが 6 匹。{sp}（{k + 1} 番目）をポケモンセンターのパソコンにあずける")
        if not self.a.real:
            self.goto_pc()                       # 道のりだけ確かめる
            self.save(party[:k] + party[k + 1:])
            return
        # パソコンの画面の名前の読みは崩れやすい（2026-12-09 ラプラス → 'ラブヨ?,'）。先に手持ち画面で k 番目が sp だと
        # 確かめておき、パソコンでは名前を照らさずに並びの番号であずける（にがす は選ばない仕組みはそのまま）
        from party_tool import PartyTool
        from controller.runner import Ctx
        pt = PartyTool(self.r.src, self.r.pad, log=self.log)
        try:
            scr = pt.read()
        finally:
            pt.close_party()
            self.r.facing = None
            self.r.wait_field(Ctx(), prior=[self.r.pos[0]] if self.r.pos else [])
        got = (scr["slots"][k] or {}).get("species") if k < len(scr["slots"]) else None
        if got != sp:
            raise RuntimeError(f"手持ち画面の {k + 1} 番目は {got}（あずけるのは {sp}）。あずけない")
        self.goto_pc()
        from pc_tool import PCTool, record_deposited
        tool = PCTool(self.r.src, self.r.pad, log=self.log)
        tool.name_check = False
        tool.deposit([(k, sp)])
        record_deposited(party, [(k, sp)], note="任意コード実行の準備で手持ちを空けた（ace_prep）")
        from controller.runner import Ctx
        self.r.facing = None
        self.r.wait_field(Ctx(), prior=[self.r.pos[0]] if self.r.pos else [])

    def goto_pc(self):
        """いちばん近いポケモンセンターのパソコンの前（1 つ下のマス）へ行き、上を向く"""
        import numpy as np
        from controller.runner import Ctx
        r = self.r
        best = None
        for mid in r.nurses:
            m = r.w.maps[mid]
            ys, xs = np.where(m.behavior == 0x83)          # MB_PC
            for x, y in zip(xs.tolist(), ys.tolist()):
                goal = (mid, x, y + 1)
                res = r.plan(goal, self.gs)
                if res.get("found") and (best is None or res["cost"] < best[0]):
                    best = (res["cost"], goal)
        if best is None:
            raise RuntimeError("行けるポケモンセンターのパソコンが見つからない")
        self.log(f"  パソコン: {best[1]}")
        r.goto(best[1], self.gs, Ctx())
        r.face("UP")

    # ---------------------------------------------------------------- 捕まえる
    def catch(self, species, maps, min_level=0, now=False):
        """maps の草むらで species を捕まえる。now: 1 ターン目にボール（ケーシィはテレポートで逃げるので弱らせない）"""
        self.free_slot()
        self.r.ace_want = {species: {"min_level": min_level, "now": now}}
        swapped = self.sleeper_to_front(species, maps) if now else None
        try:
            for m in maps:
                if self.r.balls is not None and self.r.balls <= self.r.ball_floor + 3:
                    self.restock(self.gs)
                self.log(f"  {m} で {species}" + (f"（Lv{min_level} 以上）" if min_level else "") + " を捕まえる")
                if not self.a.real:
                    self.log("  （仮想ゲーム）捕まえたとみなす")
                    lv = 20 if species == "SPECIES_SPEAROW" else 10
                    self.save(self.party() + [{"species": species, "level": lv, "moves": [], "role": "ace",
                                               "note": "仮想ゲームの見込み"}])
                    return
                try:
                    self.r.grind(m, self.gs, lambda: self.has(species, min_level), max_battles=150)
                except Exception as e:
                    if "野生戦の上限" not in str(e):
                        raise
                    self.log(f"  {m} では捕まえられなかった（{e}）。次の場所で試す")
                    continue
                if self.has(species, min_level):
                    self.log(f"  {species} を捕まえた")
                    pl = self.party()
                    for p in pl:
                        if p.get("species") == species:
                            p["role"] = "ace"
                    self.save(pl)
                    self.r.heal(self.gs)
                    return
            raise RuntimeError(f"{species} を捕まえられなかった（{maps}）")
        finally:
            self.r.ace_want = {}
            if swapped:
                self.swap_front(swapped)         # 先頭を元に戻す

    def sleeper_to_front(self, species, maps):
        """すぐ逃げる相手（ケーシィ）用に、眠らせる技を持ち、かならず先に動ける手持ちを先頭にする。入れ替えた番号を返す
        （2026-12-09 ユーザー「戦闘からすぐに逃げちゃうポケモンは眠らせたら？」。先頭でないと入れ替えのあいだに逃げられる）"""
        import sqlite3
        from battle import data as bdata
        from battle.brain import surely_faster
        from common.paths import DB_PATH
        con = sqlite3.connect(DB_PATH)
        try:
            top = max((r[0] for m in maps for r in con.execute(
                "SELECT max_level FROM wild_encounters WHERE map_id=? AND version='FIRERED' AND method='land' AND species=?",
                (m, species))), default=None)
        finally:
            con.close()
        if top is None:
            return None
        party = self.party()
        for i, p in enumerate(party):
            sleepy = any((bdata.moves().get(mv) or {}).get("effect") == "EFFECT_SLEEP" for mv in p.get("moves") or [])
            if sleepy and surely_faster(p["species"], p.get("level") or 1, species, top):
                if i == 0:
                    return None
                self.log(f"  {species} は眠らせてから捕まえる: {p['species']}（{i + 1} 番目）を先頭にする")
                self.swap_front(i)
                return i
        self.log(f"  {species} を眠らせられる・先に動ける手持ちがいない。すぐボールを投げる")
        return None

    def swap_front(self, i):
        """先頭と i 番目を入れ替える（手持ち画面で確かめる）"""
        if not self.a.real:
            pl = self.party()
            pl[0], pl[i] = pl[i], pl[0]
            self.save(pl)
            return
        from party_tool import PartyTool
        from controller.runner import Ctx
        tool = PartyTool(self.r.src, self.r.pad, log=self.log)
        try:
            tool.swap(0, i)
        finally:
            tool.close_party()
            self.r.facing = None
            self.r.wait_field(Ctx(), prior=[self.r.pos[0]] if self.r.pos else [])
        pl = load_party()
        pl[0], pl[i] = pl[i], pl[0]
        save_party(pl)

    # ---------------------------------------------------------------- 交換
    def trade(self, t):
        k = self.slot_of(t["give"])
        if k is None:
            raise RuntimeError(f"交換に出す {t['give']} が手持ちにいない")
        self.log(f"  {t['map']} で {t['give']}（{k + 1} 番目）を {t['get']} と交換する")
        goal = (t["map"], t["x"], t["y"])
        from controller.runner import Ctx
        self.r.goto(goal, self.gs, Ctx())
        self.r.face(t["face"])
        if not self.a.real:
            self.log("  （仮想ゲーム）交換したとみなす")
            self._record_trade(t, k)
            return
        self._trade_real(t, k)
        self._record_trade(t, k)
        self.gs.flags.add(t["flag"])
        from controller.runner import add_flags_extra
        add_flags_extra([t["flag"]])

    def _trade_real(self, t, k):
        from party_tool import PartyTool
        from recognition import menus, ocr
        from recognition.localize import to_gba
        r = self.r
        pt = PartyTool(r.src, r.pad, log=self.log)
        r.press("A")
        t0 = time.monotonic()
        opened = None
        while time.monotonic() - t0 < 25:
            crisp = ocr.sample_gba(r.src.frame(), off=(0, 0))
            ps = menus.party_screen(crisp)
            if ps:
                opened = ps
                break
            st = r.cls.classify(to_gba(r.src.frame()))
            if st.kind == "yesno":
                self.log("  「こうかん しない?」→ はい")
            r.press("A")                    # 話を送る・はい（カーソルは はい にある）
            time.sleep(0.6)
        if not opened:
            raise RuntimeError("交換する手持ちの画面が開かない（もう交換した・話の流れが違う）")
        sp = [s.get("species") for s in opened["slots"]]
        if k >= len(sp) or sp[k] != t["give"]:
            raise RuntimeError(f"手持ちの画面の {k + 1} 番目が {sp[k] if k < len(sp) else None}（出すのは {t['give']}）。押さない")
        pt.move_cursor(k)
        r.press("A")                        # 選ぶとすぐ交換が始まる（PARTY_ACTION_CHOOSE_AND_CLOSE）
        self.log("  交換を始めた。終わるまで話を送る")
        # 交換の画面の文（「〜を かわいがって あげてね!」）は A で送る。部屋に戻ったあとの画面は小さな部屋で
        # field_or_other と判定されることが多い（2026-12-09 実機）。会話の枠が無い画面が 0.5 秒おきに 4 回続いたら終わり。
        # 押し続けると、女の子にまた話しかけてしまう（「〜は げんき?」）ので、会話の枠が無いあいだは押さない
        # 交換の演出（暗い背景）も field_or_other と判定されることがある（2026-12-09 実機 2 ばんどうろの家: 演出の途中で
        # 終わったとみなした）。「〜を かわいがって あげてね!」の文を読んでから、会話の枠の無い画面を数える
        t0 = time.monotonic()
        calm = 0
        seen_end = False
        from recognition import ocr as _ocr
        while time.monotonic() - t0 < 150:
            frame = r.src.frame()
            k = r.cls.classify(to_gba(frame)).kind
            if not seen_end and k not in ("field",):
                try:
                    txt = _ocr.read_text(frame, "dialog")[0].replace(" ", "")
                except Exception:
                    txt = ""
                if "かわいが" in txt or "あげてね" in txt:
                    seen_end = True
                    self.log(f"  交換の終わりの文を読んだ（{txt!r}）")
            if k in ("field", "field_or_other") and (seen_end or time.monotonic() - t0 > 60):
                calm += 1
                if calm >= 4:
                    break
                time.sleep(0.5)
                continue
            calm = 0
            if k == "yesno":
                raise RuntimeError("交換のあとに はい/いいえ が出た（予定にない）。押さずに止まる")
            r.press("A")
            time.sleep(1.0)
        else:
            raise RuntimeError("交換のあとフィールドに戻らない")
        from controller.runner import Ctx
        r.wait_field(Ctx(), prior=[t["map"]])
        self.log(f"  交換が終わった（{t['get']}）")

    def _record_trade(self, t, k):
        from battle import data as bdata
        pl = self.party()
        old = pl[k]
        lv = old.get("level") or 1
        mon = {"species": t["get"], "level": lv, "moves": bdata.wild_moves(t["get"], lv), "role": "ace",
               "held": t["item"], "ot": "交換（ゲームの中の人）",
               "note": f"{time.strftime('%Y-%m-%d')} {t['map']} で {t['give']} Lv{lv} と交換（ace_prep）。"
                       "技は覚える技の表からの見込み（未確認）"}
        pl[k] = mon
        self.save(pl)
        self.log(f"  記録: {k + 1} 番目を {t['get']} Lv{lv}（技 {mon['moves']}）にした")
