"""第3世代のダメージ計算と技の選択（pokefirered の src/pokemon.c CalculateBaseDamage と src/battle_script_commands.c に沿う）。

ダメージ = ((2*Lv/5+2) * 威力 * 攻撃/防御 / 50) [やけどで物理半減] + 2
          × タイプ一致 1.5 × 相性 × 乱数 85〜100/100（急所は2倍）
物理・特殊は技のタイプで決まる（data.PHYSICAL_TYPES）。
個体値が分からないときは 15、性格は補正なしとして見積もる（UNKNOWN を中央値で置く）。
"""
from dataclasses import dataclass, field

from battle import data

NO_DAMAGE_EFFECTS = {"EFFECT_DRAGON_RAGE", "EFFECT_SONICBOOM", "EFFECT_LEVEL_DAMAGE", "EFFECT_SUPER_FANG",
                     "EFFECT_OHKO", "EFFECT_PSYWAVE", "EFFECT_COUNTER", "EFFECT_MIRROR_COAT", "EFFECT_BIDE",
                     "EFFECT_ENDEAVOR", "EFFECT_FLAIL", "EFFECT_RETURN", "EFFECT_FRUSTRATION", "EFFECT_MAGNITUDE",
                     "EFFECT_PRESENT", "EFFECT_HIDDEN_POWER", "EFFECT_LOW_KICK"}


def stat(base, level, iv=15, ev=0, is_hp=False, nature=1.0):
    core = (2 * base + iv + ev // 4) * level // 100
    if is_hp:
        return core + level + 10
    return int((core + 5) * nature)


@dataclass
class Mon:
    species: str
    level: int
    moves: list = field(default_factory=list)
    ivs: dict = field(default_factory=dict)       # 分からない能力は 15
    evs: dict = field(default_factory=dict)
    hp_frac: float = 1.0
    status: str = ""                               # "brn" など

    def stats(self):
        b = data.species()[self.species]["base"]
        out = {}
        for k, v in b.items():
            out[k] = stat(v, self.level, self.ivs.get(k, 15), self.evs.get(k, 0), is_hp=(k == "HP"))
        return out

    @property
    def types(self):
        return data.species()[self.species]["types"]


def damage_range(att: Mon, dfn: Mon, move_id, crit=False):
    """(最小, 最大) のダメージ。威力の無い技・固定ダメージの技は (0, 0)"""
    mv = data.moves().get(move_id)
    if not mv or not mv["power"] or mv["effect"] in NO_DAMAGE_EFFECTS:
        return 0, 0
    sa, sd = att.stats(), dfn.stats()
    physical = mv["type"] in data.PHYSICAL_TYPES
    a = sa["Attack"] if physical else sa["SpAttack"]
    d = sd["Defense"] if physical else sd["SpDefense"]
    base = (2 * att.level // 5 + 2) * mv["power"] * a // d // 50
    if physical and att.status == "brn":
        base //= 2
    if crit:
        base *= 2
    base += 2
    if mv["type"] in att.types:
        base = base * 15 // 10
    eff = data.effectiveness(mv["type"], dfn.types)
    base = int(base * eff)
    if eff == 0:
        return 0, 0
    lo, hi = max(1, base * 85 // 100), max(1, base)
    return lo, hi


def choose_move(att: Mon, dfn: Mon, dfn_hp=None, skip=(), table=None):
    """いちばん良い技（攻撃する側の技の並び順の番号, 技, 見積もり）を返す。
    基準: 1発で倒せる確率×命中 が最大のもの → 同点なら 期待ダメージ×命中 が最大のもの。
    dfn_hp: 相手の残りHP（分からなければ最大HP×hp_frac）。skip: 選ばない技の番号（PP 切れ）
    table: リストを渡すと、全部の技の見積もり（デバッグ表示用）を入れる"""
    hp = dfn_hp if dfn_hp is not None else max(1, round(dfn.stats()["HP"] * dfn.hp_frac))
    best = None
    for i, mv_id in enumerate(att.moves):
        mv = data.moves().get(mv_id)
        if not mv or i in skip:      # skip: PP が残っていない技
            continue
        lo, hi = damage_range(att, dfn, mv_id)
        acc = (mv["accuracy"] or 100) / 100
        if hi == 0:
            score = (0.0, 0.0)
        else:
            ko = 1.0 if lo >= hp else (0.0 if hi < hp else (hi - hp + 1) / (hi - lo + 1))
            score = (round(ko * acc, 4), (lo + hi) / 2 * acc)
        cand = (score, -i, i, mv_id, {"min": lo, "max": hi, "acc": acc, "ko": score[0]})
        if table is not None:
            table.append({"idx": i, "move": mv_id, "min": lo, "max": hi, "acc": acc, "ko": score[0],
                          "expected": round(score[1], 2), "power": mv.get("power"), "type": mv.get("type"),
                          "eff": _eff_safe(att, dfn, mv_id), "opp_hp": hp})
        if best is None or cand[:2] > best[:2]:
            best = cand
    if table is not None:
        for i, mv_id in enumerate(att.moves):
            if i in skip:
                table.append({"idx": i, "move": mv_id, "skipped": "PP 0"})
    if best is None:
        return 0, None, {}
    return best[2], best[3], best[4]


def _eff_safe(att, dfn, mv_id):
    """技のタイプ相性の倍率（表示用。分からなければ None）"""
    try:
        return data.effectiveness(data.moves()[mv_id]["type"], dfn.types())
    except Exception:
        return None
