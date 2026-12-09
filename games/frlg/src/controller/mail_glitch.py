"""メールバグ（？？？のメール）を起こすダブルバトルの手順。runner.double_script に入れて使う（controller/double.py が呼ぶ）。

出典（要約）: pomeg-letterbombers pokemon-ace-notes の mail-glitch / frlg-jpn-main-route、pokefirered（非公式の逆アセンブル）。
手持ち: 1 番目 オボンのみを持たせた「持ち役」、2 番目 はたきおとす のカモネギ、3 番目 メールを持たせた リサイクル のバリヤード。
相手は 8 ばんどうろの ふたご エリとアン（ピッピ Lv22: うたう・おうふくビンタ・このゆびとまれ・ちいさくなる、
プリン Lv22: まるくなる・はたく・かなしばり・ころがる）。12・14 ばんどうろの 2 組はカビゴンの先で、まだ行けない。
戦闘の流れ（自分の左 = 1 番目、右 = 2 番目）:
  1. オボンのみを使わせる: オボンのみはターンの終わりに HP が半分以下なら使う（pokefirered battle_util.c
     ItemBattleEffects ITEMEFFECT_NORMAL。技の直後には使わない）。
     左（持ち役）: はじめに ころがる を持つ相手を ねむりごな で眠らせる（いわ技はバタフリーに 4 倍）。
     次に このゆびとまれ を持つ相手を ねんりき で倒す（はたきおとす を自分に引き寄せられると失敗する。相手が 2 匹いるあいだだけ）。
     あとは ねむりごな。右（カモネギ）: 持ち役の HP が半分より多いあいだ、持ち役に みだれづき を当てて HP を減らす。それ以外は にらみつける
     オボンのみを使っても、このゆびとまれ の相手が残っていれば（相手が 2 匹のとき）倒すまで待つ
  2. オボンのみを使った次のターン: 左（持ち役）をバリヤードに入れ替え、右（カモネギ）は 味方（入ってきたバリヤード）に はたきおとす
     （入れ替えは技より先。はたきおとす でメールが落ちる）
  3. 次のターン: 左（バリヤード）が リサイクル（その位置で最後に使われた道具 = オボンのみ が戻る）。右は にらみつける
  4. あとは普通に戦って勝つ（controller/double.py の既定の選び方）
成功の確かめ: 戦闘のあと、メールを持たせたバリヤードがメールを持っていない（手持ち画面で確かめる）。
危ないとき（カモネギ・持ち役の HP が少ない、ターンが長引く）は止まる。セーブしてから戦うので、止まったらリセットしてやり直す。
"""
import time

from battle.brain import load_party, uid_of

PHASES = ("berry", "swap", "recycle", "fight")
MAX_BERRY_TURNS = 8
FURY_MIN_HP = 0.5          # 持ち役の HP がこれより多いときだけ、カモネギの みだれづき を当てる
KNOCKER_MIN_HP = 0.35      # カモネギの HP がこれを下回ったら止まる（はたきおとす の前に倒れると失敗）


class MailGlitchBattle:
    def __init__(self, log, holder="SPECIES_BUTTERFREE", knocker="SPECIES_FARFETCHD", mime="SPECIES_MR_MIME"):
        self.log = log
        self.holder_sp, self.knocker_sp, self.mime_sp = holder, knocker, mime
        self.phase = "berry"
        self.turn_phase = None
        self.berry_turns = 0
        self.last_holder_hp = None
        self.texts0 = None
        self.result = {"berry": False, "knocked": None, "recycled": None, "turns": 0}
        self.slept = set()           # 眠らせようとした相手の位置（ころがる の相手）
        self.sleep_tries = 0

    # ------------------------------------------------------------------
    def _uids(self):
        party = load_party()
        u = {}
        for p in party:
            for k, sp in (("holder", self.holder_sp), ("knocker", self.knocker_sp), ("mime", self.mime_sp)):
                if p.get("species") == sp and k not in u:
                    u[k] = uid_of(p)
        return u, {uid_of(p): p for p in party}

    def _idx(self, p, move):
        mv = p.get("moves") or []
        if move not in mv:
            raise RuntimeError(f"{p.get('species')} が {move} を覚えていない（記録 {mv}）")
        return mv.index(move)

    def _new_texts(self, r):
        rec = r.text.recent(12)
        if self.texts0 is None:
            return rec
        return [t for t in rec if t not in self.texts0]

    def _stop(self, msg):
        from controller.runner import Stop
        raise Stop("メールバグ: " + msg)

    # ------------------------------------------------------------------
    def __call__(self, r, ctx, fld, pos, uid, order):
        if self.texts0 is None:
            self.texts0 = set(r.text.recent(12))
        if self.phase == "fight":
            return None
        u, party = self._uids()
        self._ctx = ctx
        if pos == "L":
            self._advance(r, fld, order, u)
        ph = self.turn_phase or self.phase
        holder, knocker, mime = u.get("holder"), u.get("knocker"), u.get("mime")
        opp_target = "L" if fld["opp"]["L"]["present"] else "R"
        if ph == "berry":
            from controller import double as D
            present = [p_ for p_ in ("L", "R") if fld["opp"][p_]["present"]]
            infos = {p_: (D._opp_info(r, ctx, fld, p_) or {}) for p_ in present}
            roll = [p_ for p_ in present if "MOVE_ROLLOUT" in (infos[p_].get("moves") or [])]
            follow = [p_ for p_ in present if "MOVE_FOLLOW_ME" in (infos[p_].get("moves") or [])]
            if pos == "L":
                if uid != holder:
                    self._stop(f"左にいるのが持ち役（{holder}）でない（{uid}）")
                if roll and roll[0] not in self.slept and self.sleep_tries < 3:
                    self.sleep_tries += 1
                    self.pending_sleep = roll[0]
                    return {"move_idx": self._idx(party[uid], "MOVE_SLEEP_POWDER"), "move": "MOVE_SLEEP_POWDER",
                            "target": roll[0], "why": f"メールバグ 1: ころがる を持つ相手（{infos[roll[0]].get('species')}）を眠らせる"}
                if follow and len(present) >= 2:
                    return {"move_idx": self._idx(party[uid], "MOVE_CONFUSION"), "move": "MOVE_CONFUSION",
                            "target": follow[0], "why": f"メールバグ 1: このゆびとまれ を持つ相手（{infos[follow[0]].get('species')}）を倒す"}
                tgt = roll[0] if roll else opp_target
                return {"move_idx": self._idx(party[uid], "MOVE_SLEEP_POWDER"), "move": "MOVE_SLEEP_POWDER",
                        "target": tgt, "why": "メールバグ 1: 相手を眠らせて、オボンのみを使うまで待つ"}
            if uid != knocker:
                self._stop(f"右にいるのがカモネギ（{knocker}）でない（{uid}）")
            hh = fld["me"]["L"]["hp"]
            if self.result["berry"] and follow and len(present) >= 2:
                return {"move_idx": self._idx(party[uid], "MOVE_FURY_ATTACK"), "move": "MOVE_FURY_ATTACK",
                        "target": follow[0], "why": "メールバグ 1: オボンのみは使った。このゆびとまれ の相手を一緒に倒す"}
            if not self.result["berry"] and hh is not None and hh > FURY_MIN_HP:
                return {"move_idx": self._idx(party[uid], "MOVE_FURY_ATTACK"), "move": "MOVE_FURY_ATTACK",
                        "target": "ally", "why": f"メールバグ 1: 持ち役（HP {hh:.0%}）の HP を減らしてオボンのみを使わせる"}
            return {"move_idx": self._idx(party[uid], "MOVE_LEER"), "move": "MOVE_LEER", "target": opp_target,
                    "why": f"メールバグ 1: 持ち役の HP {hh if hh is None else format(hh, '.0%')}。削りすぎないよう にらみつける"}
        if ph == "swap":
            if pos == "L":
                if mime not in order:
                    self._stop("バリヤードが戦闘の並びにいない")
                k = order.index(mime)
                if k < 2:
                    self._stop(f"バリヤードが既に場にいる（{k}）")
                return {"switch": k, "why": "メールバグ 2: オボンのみを使った持ち役をメール持ちのバリヤードに入れ替える"}
            return {"move_idx": self._idx(party[uid], "MOVE_KNOCK_OFF"), "move": "MOVE_KNOCK_OFF", "target": "ally",
                    "why": "メールバグ 2: 入ってくるバリヤードに はたきおとす（メールを落とす）"}
        if ph == "knock":
            if pos == "L":
                return {"move_idx": self._idx(party[uid], "MOVE_RECYCLE"), "move": "MOVE_RECYCLE", "target": None,
                        "why": "メールバグ 2: はたきおとす を待つ（メールを持っているあいだの リサイクル は失敗するだけ）"}
            return {"move_idx": self._idx(party[uid], "MOVE_KNOCK_OFF"), "move": "MOVE_KNOCK_OFF", "target": "ally",
                    "why": "メールバグ 2: もう一度 味方のバリヤードに はたきおとす"}
        if ph == "recycle":
            if pos == "L":
                if uid != mime:
                    self._stop(f"左にいるのがバリヤード（{mime}）でない（{uid}）")
                return {"move_idx": self._idx(party[uid], "MOVE_RECYCLE"), "move": "MOVE_RECYCLE", "target": None,
                        "why": "メールバグ 3: リサイクル（オボンのみを取り戻す）"}
            return {"move_idx": self._idx(party[uid], "MOVE_LEER"), "move": "MOVE_LEER", "target": opp_target,
                    "why": "メールバグ 3: 相手を倒さないよう にらみつける"}
        return None

    def _advance(self, r, fld, order, u):
        """左の行動を選ぶ時（ターンの始め）に、前のターンの結果から段階を進める"""
        texts = self._new_texts(r)
        joined = " ".join(texts)
        me, opp = fld["me"], fld["opp"]
        self.result["turns"] += 1
        if not any(v["present"] for v in opp.values()):
            self._stop("相手がいない")
        if self.phase == "berry":
            hh = me["L"]["hp"]
            if getattr(self, "pending_sleep", None):
                if "ねむって" in joined or "ねむり" in joined:
                    self.slept.add(self.pending_sleep)
                    self.log(f"  メールバグ: 相手（{self.pending_sleep}）を眠らせた")
                self.pending_sleep = None
            ate = self.result["berry"] or "オボン" in joined or (
                self.last_holder_hp is not None and hh is not None and hh - self.last_holder_hp >= 0.15 and self.berry_turns > 0)
            if ate and not self.result["berry"]:
                self.result["berry"] = True
                self.log(f"  メールバグ: 持ち役がオボンのみを使った（文 {'あり' if 'オボン' in joined else 'なし・HP が増えた'}、"
                         f"HP {self.last_holder_hp} → {hh}）")
            if ate:
                from controller import double as D
                present = [p_ for p_ in ("L", "R") if opp[p_]["present"]]
                follow = [p_ for p_ in present
                          if "MOVE_FOLLOW_ME" in ((D._opp_info(r, self._ctx, fld, p_) or {}).get("moves") or [])]
                if follow and len(present) >= 2:
                    self.berry_turns += 1
                    if self.berry_turns > MAX_BERRY_TURNS + 4:
                        self._stop("このゆびとまれ の相手を倒せない")
                    self.log("  メールバグ: オボンのみは使った。このゆびとまれ の相手を倒してから入れ替える")
                else:
                    self.log("  メールバグ: このターンに入れ替えと はたきおとす")
                    self.phase = "swap"
            else:
                self.berry_turns += 1
                if self.berry_turns > MAX_BERRY_TURNS:
                    self._stop(f"{MAX_BERRY_TURNS} ターンたってもオボンのみを使わない")
                kh = me["R"]["hp"]
                if not me["R"]["present"] or (kh is not None and kh < KNOCKER_MIN_HP):
                    self._stop(f"カモネギの HP が少ない（{kh}）。はたきおとす の前に倒れうる")
                if not me["L"]["present"] or (hh is not None and hh <= 0.0):
                    self._stop("持ち役が倒れた")
                if hh is not None and hh <= 0.5:
                    self.log(f"  メールバグ: 持ち役の HP {hh:.0%} なのにオボンのみの文が無い（読み落としかもしれない）。もう 1 ターン待つ")
            self.last_holder_hp = hh
        elif self.phase in ("swap", "knock"):
            # 入れ替えと はたきおとす のターンが済んだ。落とした文が読めなければ（眠っていた・外れた・読み落とし）、
            # バリヤードは リサイクル（メールを持っているあいだは失敗するだけ）、カモネギは もう一度 はたきおとす（3 回まで）。
            # 既に落としていても、2 回目の はたきおとす・リサイクル は何も起きないだけで害は無い
            knocked = "はたきおと" in joined or "おとした" in joined
            recycled = "ひろって" in joined or "リサイクル" in joined and "オボン" in joined
            self.result["knocked"] = knocked
            self.log(f"  メールバグ: はたきおとす のターンが済んだ（はたきおとした の文 {'あり' if knocked else 'なし'}"
                     + ("・リサイクル の文あり" if recycled else "") + f"、文 {texts[-6:]}）")
            if knocked and recycled:
                self.result["recycled"] = True
                self.phase = "fight"
            elif knocked:
                self.phase = "recycle"
            else:
                self.knock_tries = getattr(self, "knock_tries", 0) + 1
                if self.knock_tries > 3:
                    self._stop("はたきおとす が 3 回決まらない")
                kh = me["R"]["hp"]
                if not me["R"]["present"]:
                    self._stop("カモネギがいない")
                self.phase = "knock"
        elif self.phase == "recycle":
            self.result["recycled"] = "リサイクル" in joined or "ひろって" in joined or "オボン" in joined
            self.log(f"  メールバグ: リサイクルのターンが済んだ（文 {texts[-6:]}）。あとは普通に戦う")
            self.phase = "fight"
        self.turn_phase = self.phase
        self.texts0 = set(r.text.recent(12))
