"""安全監視（通常の行動判断とは別に、危ない行動を拒否する）。

runner の判断（技・捕獲・移動）の前に、ここへ「この行動をしてよいか」を問い合わせる。
拒否されたら、runner は代わりの行動（逃げる）をとるか、予約入力を取り消して止まる。
分からない状態は安全側（拒否）に倒す。ここでは画面の読み取りもコントローラの操作もしない（判断だけ）。

いま見ているもの（第1版）:
- 映像の鮮度: 入力を送っているのに、撮影画像が画素単位で同じまま一定時間たった → 映像が止まっている
- 野生戦に居続けてよいか（捕獲・弱らせる）: 相手の急所の最大ダメージが、自分の残りHPの少なめの見積もりに届くなら拒否 → 逃げる
- 攻撃してよいか: 相手が色違いでないと確かめられていなければ拒否（色違いを倒さない）
- 位置の信頼度: 位置推定の一致が低い状態が続いたら拒否
- コントローラの例外: 拒否（止まる）
これから足すもの（仕様書 11章）: 手持ち全員のHP・瀕死、逃走失敗の確率、毒の歩行ダメージ、回復地点までの移動の危険
"""
import time
from dataclasses import dataclass, field

import numpy as np


@dataclass
class Verdict:
    ok: bool
    reason: str = ""
    alt: str | None = None          # 代わりの行動（"run" / "stop"）
    detail: dict = field(default_factory=dict)


OK = Verdict(True)


class SafetyMonitor:
    def __init__(self, clock=time.monotonic, freeze_s=4.0, freeze_presses=3, low_loc=0.72, low_loc_n=6,
                 damage_margin=1):
        self.clock = clock
        self.freeze_s = freeze_s              # 入力を送りながら画像が全く変わらない時間の上限
        self.freeze_presses = freeze_presses  # その間に送った入力の数の下限（入力が無ければ画面が止まっていて当然）
        self.low_loc, self.low_loc_n = low_loc, low_loc_n
        self.damage_margin = damage_margin
        self._sig = None
        self._sig_t = None
        self._presses_at_change = 0
        self._low_loc_count = 0
        self.refusals = []                    # 拒否の記録（Claude への引き継ぎに使う）

    def _refuse(self, reason, alt="stop", **detail):
        v = Verdict(False, reason, alt, detail)
        self.refusals.append({"t": round(self.clock(), 2), "reason": reason, "alt": alt, **detail})
        del self.refusals[:-50]
        return v

    # ---------- 映像 ----------
    @staticmethod
    def _signature(frame):
        # 平均を取らずに間引く（撮影のノイズを残す。止まった映像だけが完全に同じになる）
        return np.ascontiguousarray(frame[::37, ::53])

    def on_frame(self, frame, presses):
        """撮影するたびに呼ぶ。presses: これまでに送った入力の総数"""
        now = self.clock()
        sig = self._signature(frame)
        if self._sig is None or not np.array_equal(sig, self._sig):
            self._sig, self._sig_t, self._presses_at_change = sig, now, presses
            return OK
        sent = presses - self._presses_at_change
        if now - self._sig_t >= self.freeze_s and sent >= self.freeze_presses:
            return self._refuse(f"映像が止まっている（{now - self._sig_t:.1f} 秒、入力 {sent} 回のあいだ画像が同じ）",
                                stalled_s=round(now - self._sig_t, 1), presses=sent)
        return OK

    # ---------- 位置 ----------
    def on_localize(self, score):
        """フィールドで位置を推定するたびに呼ぶ。score: 一致度（None は推定できなかった）"""
        if score is not None and score >= self.low_loc:
            self._low_loc_count = 0
            return OK
        self._low_loc_count += 1
        if self._low_loc_count >= self.low_loc_n:
            return self._refuse(f"位置の一致が低い状態が {self._low_loc_count} 回続いた（{score}）", score=score)
        return OK

    # ---------- 戦闘 ----------
    def approve_attack(self, mon):
        """野生の相手を攻撃してよいか。色違いでないと確かめられていなければ拒否"""
        if not mon or mon.get("species") in (None, "UNKNOWN"):
            return self._refuse("相手の種類が分からないまま攻撃しようとした", alt="stop")
        if mon.get("shiny") is not False:
            return self._refuse(f"色違いでないと確かめられていない相手（色違い={mon.get('shiny')}）を攻撃しようとした", alt="stop")
        return OK

    def approve_stay(self, my_hp_frac, my_max_hp, incoming, ko_risk_max=0.01):
        """野生戦に居続けてよいか（捕獲・弱らせるのは数ターンかかる）。
        my_max_hp: 自分の最大HPの少なめの見積もり。incoming: incoming_damage() の結果
        （相手の1回の行動の (急所なしの最大, 急所の範囲 lo-hi, 命中)）。
        - 急所なしでも倒されうる → 拒否
        - 急所で倒される確率（1/16 × 乱数のうち届く割合 × 命中）が ko_risk_max を超える → 拒否"""
        if my_hp_frac is None or my_max_hp is None:
            return self._refuse("自分のHPが分からないまま戦闘に居続けようとした", alt="run")
        if incoming is None:
            return self._refuse("相手から受けるダメージを見積もれない", alt="run")
        hp = max(0, int(my_max_hp * my_hp_frac) - self.damage_margin)
        normal_max, crit_lo, crit_hi, acc = incoming
        if normal_max >= hp:
            return self._refuse(f"相手の最大ダメージ {normal_max}（急所なし）が残りHP（少なめに {hp}）に届く",
                                alt="run", hp=hp, normal_max=normal_max, crit=[crit_lo, crit_hi], acc=acc)
        risk = ko_chance(crit_lo, crit_hi, hp) * acc / 16
        if risk > ko_risk_max:
            return self._refuse(f"急所で倒される確率 {risk:.1%}（急所 {crit_lo}〜{crit_hi}、残りHP 少なめに {hp}）",
                                alt="run", hp=hp, normal_max=normal_max, crit=[crit_lo, crit_hi], risk=round(risk, 4),
                                acc=acc)
        # 認めたときも見積もりを返す（デバッグ表示で、なぜ認めたかを見られるように）
        return Verdict(True, "", None, {"hp": hp, "normal_max": normal_max, "crit": [crit_lo, crit_hi],
                                        "risk": round(risk, 4), "acc": acc, "ko_risk_max": ko_risk_max})

    # ---------- コントローラ ----------
    def on_pad_error(self, err):
        return self._refuse(f"コントローラへの送信で例外: {err!r}", alt="stop")


def ko_chance(lo, hi, hp):
    """ダメージが lo〜hi に一様に散るとして、hp 以上になる割合"""
    if hi < hp:
        return 0.0
    if lo >= hp:
        return 1.0
    return (hi - hp + 1) / (hi - lo + 1)


def incoming_damage(opp_species, map_id, my_species, my_level, my_evs=None, wild_choice=True, opp_level=None):
    """相手の1回の行動で受けるダメージの見積もり (急所なしの最大, 急所の最小, 急所の最大, 命中)。
    相手は出現表の最高レベル・個体値31、自分は個体値0（防御が最小）。相手の技は野生の決め方（そのレベルまでに覚える最後の4つ）。
    技ごとに、急所の最大が最も大きい技を代表にとる（命中はその技のもの）。見積もれなければ None"""
    from battle import data
    from battle.brain import wild_level_range
    from battle.calc import Mon
    if opp_species not in data.species() or my_species not in data.species():
        return None
    rng = wild_level_range(opp_species, map_id) if map_id else None
    if not rng and not opp_level:
        return None
    # 出現表の最高レベル。マップが分からない（戦闘の途中から始めた）ときは画面で読んだレベル
    lv = max(rng[1], opp_level or 0) if rng else opp_level
    stats = ("HP", "Attack", "Defense", "Speed", "SpAttack", "SpDefense")
    opp = Mon(opp_species, lv, moves=data.wild_moves(opp_species, lv), ivs={k: 31 for k in stats})
    me = Mon(my_species, my_level, ivs={k: 0 for k in stats}, evs=my_evs or {})
    my_hp = me.stats()["HP"]
    best = (0, 0, 0, 1.0)
    rows = []
    for mv in opp.moves:
        eff = (data.moves().get(mv) or {}).get("effect")
        n_hi = move_max_damage(opp, me, mv, my_hp, crit=False)
        c_lo, c_hi = move_damage_range(opp, me, mv, my_hp, crit=True)
        acc = (data.moves().get(mv, {}).get("accuracy") or 100) / 100
        if eff == "EFFECT_MAGNITUDE":
            # マグニチュードの威力は 10/30/50/70/90/110/150 を 5/10/20/30/20/10/5%（battle_script_commands.c Cmd_magnitudedamagecalculation）。
            # 急所なしの最大は威力 110 まで（150 は 5%）、急所で届くのは 110・150 の 15% だけとして命中に掛ける
            # （2026-12-09 実機: ディグダを毎回 150 とみなし、捕まえずに逃げようとした）
            n_hi = _with_power(opp, me, mv, 110, crit=False)[1]
            acc *= 0.15
        rows.append((mv, n_hi, c_lo, c_hi, acc))
        if (c_hi, n_hi) > (best[2], best[0]):
            best = (n_hi, c_lo, c_hi, acc)
    if wild_choice and rows:
        # 野生のポケモンは覚えている技から 1 つを同じ確率で選ぶ（AI なし。battle_ai は トレーナーだけ）。
        # 急所で倒されうる技（急所の最大が代表の最小以上）を使う確率を、代表の命中に掛けて重みにする
        w = sum(r[4] for r in rows if r[3] >= best[1]) / len(rows)
        best = (best[0], best[1], best[2], round(w, 4))
    return best


def _with_power(att, dfn, move_id, power, crit):
    from battle import data
    from battle.calc import damage_range
    mv = data.moves()[move_id]
    tmp = dict(mv)
    tmp["power"], tmp["effect"] = power, "EFFECT_HIT"
    data.moves()[move_id] = tmp
    try:
        return damage_range(att, dfn, move_id, crit=crit)
    finally:
        data.moves()[move_id] = mv


def incoming_max_crit(opp_species, map_id, my_species, my_level, my_evs=None):
    r = incoming_damage(opp_species, map_id, my_species, my_level, my_evs)
    return None if r is None else r[2]


# 1回の行動で複数回当たる技の最大の回数（battle_moves.h の effect。第3世代）
HITS = {"EFFECT_MULTI_HIT": 5, "EFFECT_DOUBLE_HIT": 2, "EFFECT_TWINEEDLE": 2, "EFFECT_TRIPLE_KICK": 3}


def move_damage_range(att, dfn, move_id, dfn_hp, crit=True):
    """1回の行動のダメージの範囲（最大の回数を当てた場合）。威力で計算しない技（固定ダメージなど）も多めに見積もる"""
    from battle import data
    from battle.calc import damage_range
    mv = data.moves().get(move_id)
    if not mv:
        return 0, 0
    eff = mv["effect"]
    fixed = {"EFFECT_SONICBOOM": 20, "EFFECT_DRAGON_RAGE": 40, "EFFECT_LEVEL_DAMAGE": att.level,
             "EFFECT_PSYWAVE": att.level * 3 // 2, "EFFECT_SUPER_FANG": (dfn_hp + 1) // 2}
    if eff in fixed:
        return fixed[eff], fixed[eff]
    if eff in ("EFFECT_OHKO", "EFFECT_COUNTER", "EFFECT_MIRROR_COAT", "EFFECT_BIDE", "EFFECT_ENDEAVOR"):
        return dfn_hp, dfn_hp      # 一撃必殺・受けたダメージを返す技など → 倒されうるとみなす
    if eff in ("EFFECT_FLAIL", "EFFECT_RETURN", "EFFECT_FRUSTRATION", "EFFECT_MAGNITUDE", "EFFECT_PRESENT",
               "EFFECT_HIDDEN_POWER", "EFFECT_LOW_KICK"):
        # 威力が状況で変わる技は、威力150として見積もる（多めに）
        tmp = dict(mv)
        tmp["power"], tmp["effect"] = 150, "EFFECT_HIT"
        orig = data.moves()[move_id]
        data.moves()[move_id] = tmp
        try:
            return damage_range(att, dfn, move_id, crit=crit)
        finally:
            data.moves()[move_id] = orig
    lo, hi = damage_range(att, dfn, move_id, crit=crit)
    n = HITS.get(eff, 1)
    return lo * (2 if n > 1 else 1), hi * n


def move_max_damage(att, dfn, move_id, dfn_hp, crit=True):
    """1回の行動の最大ダメージ"""
    return move_damage_range(att, dfn, move_id, dfn_hp, crit=crit)[1]


def my_max_hp_low(species, level, evs=None):
    """自分の最大HPの少なめの見積もり（個体値0）"""
    from battle import data
    from battle.calc import Mon
    if species not in data.species():
        return None
    return Mon(species, level, ivs={"HP": 0}, evs=evs or {}).stats()["HP"]
