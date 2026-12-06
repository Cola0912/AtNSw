"""第3世代のダメージ計算と技の選択（pokefirered の src/pokemon.c CalculateBaseDamage と src/battle_script_commands.c に沿う）。

ダメージ = ((2*Lv/5+2) * 威力 * 攻撃/防御 / 50) [やけどで物理半減] + 2
          × 急所 2 × タイプ一致 1.5 × 相性 × 乱数 85〜100/100
物理・特殊は技のタイプで決まる（data.PHYSICAL_TYPES）。
個体値が分からないときは 15、性格は補正なしとして見積もる（UNKNOWN を中央値で置く）。

能力の段階（2026-12-06 追加）:
- 攻撃・防御などの段階は gStatStageRatios（pokemon.c）: -6 は 10/40 … 0 は 10/10 … +6 は 40/10
- 急所のときは、攻撃側の段階は上がっているときだけ、防御側の段階は下がっているときだけ使う（pokemon.c CalculateBaseDamage）
- 命中は sAccuracyStageRatios（battle_script_commands.c）で、段階 = 攻撃側の命中 − 防御側の回避
- 急所の率は sCriticalHitChance = {16, 8, 4, 3, 2}。急所に当たりやすい技（EFFECT_HIGH_CRITICAL など）は1段上（Cmd_critcalc）
"""
from dataclasses import dataclass, field

from battle import data

NO_DAMAGE_EFFECTS = {"EFFECT_DRAGON_RAGE", "EFFECT_SONICBOOM", "EFFECT_LEVEL_DAMAGE", "EFFECT_SUPER_FANG",
                     "EFFECT_OHKO", "EFFECT_PSYWAVE", "EFFECT_COUNTER", "EFFECT_MIRROR_COAT", "EFFECT_BIDE",
                     "EFFECT_ENDEAVOR", "EFFECT_FLAIL", "EFFECT_RETURN", "EFFECT_FRUSTRATION", "EFFECT_MAGNITUDE",
                     "EFFECT_PRESENT", "EFFECT_HIDDEN_POWER", "EFFECT_LOW_KICK"}
# 決まった量のダメージ（battle_script_commands.c: ソニックブーム 20、りゅうのいかり 40、ちきゅうなげ・ナイトヘッドは自分のレベル）
FIXED_DAMAGE = {"EFFECT_SONICBOOM": 20, "EFFECT_DRAGON_RAGE": 40}
HIGH_CRIT_EFFECTS = {"EFFECT_HIGH_CRITICAL", "EFFECT_SKY_ATTACK", "EFFECT_BLAZE_KICK", "EFFECT_POISON_TAIL"}
CRIT_CHANCE = (16, 8, 4, 3, 2)
# 1回出すのに2ターンかかる技（ためる・反動で動けない・空を飛ぶ など）
TWO_TURN_EFFECTS = {"EFFECT_RAZOR_WIND", "EFFECT_SKY_ATTACK", "EFFECT_SOLAR_BEAM", "EFFECT_SKULL_BASH",
                    "EFFECT_SEMI_INVULNERABLE", "EFFECT_RECHARGE"}
STAT_STAGE_RATIOS = {s: (max(2, 2 + s), max(2, 2 - s)) for s in range(-6, 7)}   # 10/40 … 40/10 と同じ比
ACC_STAGE_RATIOS = {-6: (33, 100), -5: (36, 100), -4: (43, 100), -3: (50, 100), -2: (60, 100), -1: (75, 100),
                    0: (1, 1), 1: (133, 100), 2: (166, 100), 3: (2, 1), 4: (233, 100), 5: (133, 50), 6: (3, 1)}
STAGE_KEYS = ("Attack", "Defense", "Speed", "SpAttack", "SpDefense", "Accuracy", "Evasion")


def stat(base, level, iv=15, ev=0, is_hp=False, nature=1.0):
    core = (2 * base + iv + ev // 4) * level // 100
    if is_hp:
        return core + level + 10
    return int((core + 5) * nature)


def _clamp(s):
    return max(-6, min(6, int(s or 0)))


def apply_stage(value, stage):
    n, d = STAT_STAGE_RATIOS[_clamp(stage)]
    return value * n // d


@dataclass
class Mon:
    species: str
    level: int
    moves: list = field(default_factory=list)
    ivs: dict = field(default_factory=dict)       # 分からない能力は 15
    evs: dict = field(default_factory=dict)
    hp_frac: float = 1.0
    status: str = ""                               # "brn" など
    stages: dict = field(default_factory=dict)     # 能力の段階 {"Defense": 1, "Accuracy": -1, ...}（戦闘中だけ）

    def stats(self):
        b = data.species()[self.species]["base"]
        out = {}
        for k, v in b.items():
            out[k] = stat(v, self.level, self.ivs.get(k, 15), self.evs.get(k, 0), is_hp=(k == "HP"))
        return out

    @property
    def types(self):
        return data.species()[self.species]["types"]

    def speed(self):
        """段階込みの素早さ（まひは 1/4。battle_main.c GetWhoStrikesFirst）"""
        s = apply_stage(self.stats()["Speed"], self.stages.get("Speed", 0))
        return s // 4 if self.status == "par" else s


def _base_damage(att: Mon, dfn: Mon, mv, crit):
    sa, sd = att.stats(), dfn.stats()
    physical = mv["type"] in data.PHYSICAL_TYPES
    ak, dk = ("Attack", "Defense") if physical else ("SpAttack", "SpDefense")
    a, d = sa[ak], sd[dk]
    sa_, sd_ = att.stages.get(ak, 0), dfn.stages.get(dk, 0)
    a = apply_stage(a, sa_) if (not crit or sa_ > 0) else a
    d = apply_stage(d, sd_) if (not crit or sd_ < 0) else d
    base = (2 * att.level // 5 + 2) * mv["power"] * a // max(1, d) // 50
    if physical and att.status == "brn":
        base //= 2
    if crit:
        base *= 2
    base += 2
    if mv["type"] in att.types:
        base = base * 15 // 10
    return base


def fixed_damage(att: Mon, dfn: Mon, move_id):
    """決まった量のダメージの技なら、その量（効かない相手は 0）。それ以外は None"""
    mv = data.moves().get(move_id)
    if not mv:
        return None
    eff = mv["effect"]
    if eff in FIXED_DAMAGE:
        amount = FIXED_DAMAGE[eff]
    elif eff == "EFFECT_LEVEL_DAMAGE":
        amount = att.level
    else:
        return None
    return 0 if data.effectiveness(mv["type"], dfn.types) == 0 else amount


def damage_rolls(att: Mon, dfn: Mon, move_id, crit=False):
    """乱数 85〜100 の16通りのダメージ（同じ確率）。威力の無い技は []"""
    fx = fixed_damage(att, dfn, move_id)
    if fx is not None:
        return [fx] * 16 if fx else []
    mv = data.moves().get(move_id)
    if not mv or not mv["power"] or mv["effect"] in NO_DAMAGE_EFFECTS:
        return []
    eff = data.effectiveness(mv["type"], dfn.types)
    if eff == 0:
        return []
    base = int(_base_damage(att, dfn, mv, crit) * eff)
    return [max(1, base * r // 100) for r in range(85, 101)]


def damage_range(att: Mon, dfn: Mon, move_id, crit=False):
    """(最小, 最大) のダメージ。威力の無い技・効かない技は (0, 0)"""
    r = damage_rolls(att, dfn, move_id, crit)
    return (min(r), max(r)) if r else (0, 0)


def hit_chance(att: Mon, dfn: Mon, move_id):
    """命中率 0..1（命中・回避の段階込み。必ず当たる技は 1）"""
    mv = data.moves().get(move_id) or {}
    if mv.get("effect") == "EFFECT_ALWAYS_HIT" or not mv.get("accuracy"):
        return 1.0
    st = _clamp(att.stages.get("Accuracy", 0) - dfn.stages.get("Evasion", 0))
    n, d = ACC_STAGE_RATIOS[st]
    return min(1.0, mv["accuracy"] * n // d / 100)


def crit_rate(move_id):
    mv = data.moves().get(move_id) or {}
    return 1 / CRIT_CHANCE[1 if mv.get("effect") in HIGH_CRIT_EFFECTS else 0]


def ko_turns(att: Mon, dfn: Mon, move_id, hp, max_uses=8):
    """同じ技を出し続けたとき、相手（残り hp）を倒すまでの (期待ターン数, 1回目で倒す確率, 2回までに倒す確率)。
    1回ごとに: 外れ (1-命中)、急所 (命中×急所率) は急所の16通り、それ以外は通常の16通り（どれも同じ確率）。
    max_uses 回で倒しきれない分は、残りHPの平均 ÷ 1回の平均ダメージ の回数がさらにかかるとして足す。
    ダメージの無い技は (inf, 0, 0)。2ターンかかる技は1回を2ターンと数える"""
    hp = max(1, int(hp))
    normal, crit = damage_rolls(att, dfn, move_id), damage_rolls(att, dfn, move_id, crit=True)
    if not normal:
        return float("inf"), 0.0, 0.0
    acc, cr = hit_chance(att, dfn, move_id), crit_rate(move_id)
    per = {}
    for d in normal:
        per[d] = per.get(d, 0.0) + acc * (1 - cr) / 16
    for d in crit:
        per[d] = per.get(d, 0.0) + acc * cr / 16
    miss = 1.0 - acc
    mean_hit = sum(d * p for d, p in per.items())
    dist = {hp: 1.0}                  # 残りHP → 確率（まだ倒れていない分だけ）
    alive, expected, ko = [], 0.0, []
    for _ in range(max_uses):
        expected += sum(dist.values())          # このターンを使う確率 = まだ倒れていない確率
        nd = {}
        for h, p in dist.items():
            if miss > 0:
                nd[h] = nd.get(h, 0.0) + p * miss
            for d, q in per.items():
                r = h - d
                if r > 0:
                    nd[r] = nd.get(r, 0.0) + p * q
        dist = nd
        left = sum(dist.values())
        alive.append(left)
        ko.append(1.0 - left)
        if left < 1e-9:
            break
    left = sum(dist.values())
    if left > 1e-9 and mean_hit > 0:
        mean_rest = sum(h * p for h, p in dist.items()) / left
        expected += left * mean_rest / mean_hit
    mv = data.moves().get(move_id) or {}
    if mv.get("effect") in TWO_TURN_EFFECTS:
        expected *= 2
    k1 = ko[0] if ko else 0.0
    k2 = ko[1] if len(ko) > 1 else k1
    return expected, k1, k2


TURN_TIE = 0.1       # 期待ターン数の差がこれ以下なら同じとみなし、PP の残りが多い技を選ぶ（命中95の技と100の技の差 0.053 を同じに含める）


def choose_move(att: Mon, dfn: Mon, dfn_hp=None, skip=(), table=None, pp=None):
    """いちばん良い技（攻撃する側の技の並び順の番号, 技, 見積もり）を返す。
    基準（2026-12-06 改め）: 倒すまでの期待ターン数（命中・急所・乱数込み）が最小の技。
      差が TURN_TIE 以下なら PP の残りが多い技（先頭の攻撃技の PP が切れると回復に戻るため、PP を節約する）、
      それも同じなら並びの前の技。
    dfn_hp: 相手の残りHP（分からなければ最大HP×hp_frac）。skip: 選ばない技の番号（PP 切れ）
    pp: 技ごとの残りPP（分からなければ技の最大PPとみなす）
    table: リストを渡すと、全部の技の見積もり（デバッグ表示用）を入れる"""
    hp = dfn_hp if dfn_hp is not None else max(1, round(dfn.stats()["HP"] * dfn.hp_frac))
    cands = []
    for i, mv_id in enumerate(att.moves):
        mv = data.moves().get(mv_id)
        if not mv or i in skip:      # skip: PP が残っていない技
            continue
        lo, hi = damage_range(att, dfn, mv_id)
        acc = hit_chance(att, dfn, mv_id)
        turns, k1, k2 = ko_turns(att, dfn, mv_id, hp)
        left = pp[i] if pp and i < len(pp) and pp[i] is not None else (mv.get("pp") or 0)
        est = {"min": lo, "max": hi, "acc": round(acc, 3), "ko": round(k1, 4), "ko2": round(k2, 4),
               "turns": None if turns == float("inf") else round(turns, 3), "pp_left": left}
        cands.append((turns, i, mv_id, est))
        if table is not None:
            table.append({"idx": i, "move": mv_id, "min": lo, "max": hi, "acc": round(acc, 3), "ko": round(k1, 4),
                          "ko2": round(k2, 4), "turns": est["turns"], "pp_left": left,
                          "expected": round((lo + hi) / 2 * acc, 2), "power": mv.get("power"), "type": mv.get("type"),
                          "eff": _eff_safe(att, dfn, mv_id), "opp_hp": hp})
    if table is not None:
        for i, mv_id in enumerate(att.moves):
            if i in skip:
                table.append({"idx": i, "move": mv_id, "skipped": "PP 0"})
    if not cands:
        return 0, None, {}
    best_t = min(c[0] for c in cands)
    if best_t == float("inf"):
        return 0, None, {}
    near = [c for c in cands if c[0] - best_t <= TURN_TIE]
    pick = max(near, key=lambda c: (c[3]["pp_left"], -c[1]))
    return pick[1], pick[2], pick[3]


def _eff_safe(att, dfn, mv_id):
    """技のタイプ相性の倍率（表示用。分からなければ None）"""
    try:
        return data.effectiveness(data.moves()[mv_id]["type"], dfn.types)
    except Exception:
        return None
