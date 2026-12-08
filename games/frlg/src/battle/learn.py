"""レベルアップで5つ目の技を覚えるとき、どの技を忘れるか（覚えないか）を決める。

2026-12-08 ストーリーを止めずに進めるため（以前は「判断が要る」と止まっていた）。
- ひでん技（いあいぎり・フラッシュ など）は忘れない（ゲームでも忘れられない。フィールドで使う）
- 技の値うち: 攻撃技は 威力 × 命中 × タイプ一致 × 使う能力（第3世代はタイプで物理・特殊が決まる）、
  変化技は効果ごとの目安（ねむり・まひ は高め、なきごえ などの能力を下げる技は低い）
- 新しい技の値うちが、いちばん低い技を 1.1 倍より上回るときだけ入れ替える。攻撃技が無くなる入れ替えはしない
値うちは目安で、勝率の確率ではない。
"""
from battle import data as bdata

HM_MOVES = {"MOVE_CUT", "MOVE_FLY", "MOVE_SURF", "MOVE_STRENGTH", "MOVE_FLASH", "MOVE_ROCK_SMASH",
            "MOVE_WATERFALL", "MOVE_DIVE"}
# 第3世代: タイプで物理・特殊が決まる（include/battle.h IS_TYPE_PHYSICAL: TYPE_MYSTERY より前が物理）
PHYSICAL = {"TYPE_NORMAL", "TYPE_FIGHTING", "TYPE_FLYING", "TYPE_POISON", "TYPE_GROUND", "TYPE_ROCK",
            "TYPE_BUG", "TYPE_GHOST", "TYPE_STEEL"}
# 変化技の目安（攻撃技の値うちと同じ尺度。威力 40 タイプ一致の技でおよそ 40〜60）
STATUS_VALUE = {
    "EFFECT_SLEEP": 70, "EFFECT_PARALYZE": 45, "EFFECT_TOXIC": 40, "EFFECT_POISON": 25,
    "EFFECT_CONFUSE": 25, "EFFECT_LEECH_SEED": 35, "EFFECT_ATTACK_UP_2": 40, "EFFECT_SPECIAL_ATTACK_UP_2": 40,
    "EFFECT_DRAGON_DANCE": 50, "EFFECT_CALM_MIND": 45, "EFFECT_BULK_UP": 45, "EFFECT_RESTORE_HP": 40,
    "EFFECT_SOFTBOILED": 40, "EFFECT_LIGHT_SCREEN": 15, "EFFECT_REFLECT": 15, "EFFECT_SAFEGUARD": 5,
}
# 威力では測れない攻撃技
FIXED = {"EFFECT_DRAGON_RAGE": 40, "EFFECT_SONICBOOM": 20, "EFFECT_LEVEL_DAMAGE": 45, "EFFECT_SUPER_FANG": 35}
WEAK_EFFECT = {"EFFECT_RECHARGE": 0.5, "EFFECT_EXPLOSION": 0.1, "EFFECT_RAZOR_WIND": 0.5, "EFFECT_SKY_ATTACK": 0.5,
               "EFFECT_SOLAR_BEAM": 0.6, "EFFECT_SKULL_BASH": 0.5, "EFFECT_FALSE_SWIPE": 0.5,
               "EFFECT_OHKO": 0.0, "EFFECT_RAMPAGE": 0.8, "EFFECT_RECOIL": 0.85, "EFFECT_DOUBLE_EDGE": 0.85,
               "EFFECT_SPIT_UP": 0.0, "EFFECT_FOCUS_PUNCH": 0.4, "EFFECT_DREAM_EATER": 0.3}
MULTI = {"EFFECT_MULTI_HIT": 3.0, "EFFECT_DOUBLE_HIT": 2.0, "EFFECT_TWINEEDLE": 2.0, "EFFECT_TRIPLE_KICK": 2.0}


def is_damaging(move):
    m = bdata.moves().get(move) or {}
    return (m.get("power") or 0) > 1 or m.get("effect") in FIXED


def move_value(species, move):
    """技の値うちの目安（大きいほど残したい）。ひでん技は無限大"""
    if move in HM_MOVES:
        return float("inf")
    m = bdata.moves().get(move)
    if not m:
        return 0.0
    eff = m.get("effect") or ""
    acc = (m.get("accuracy") or 100) / 100.0 if m.get("accuracy") else 1.0
    if eff in FIXED:
        return FIXED[eff] * acc
    power = m.get("power") or 0
    if power <= 1:
        return STATUS_VALUE.get(eff, 5.0) * (acc if acc else 1.0)
    sp = bdata.species().get(species) or {}
    types = sp.get("types") or ()
    base = sp.get("base") or {}
    stat = base.get("Attack" if m.get("type") in PHYSICAL else "SpAttack") or 60
    stab = 1.5 if m.get("type") in types else 1.0
    v = power * acc * stab * (stat / 80.0) * MULTI.get(eff, 1.0) * WEAK_EFFECT.get(eff, 1.0)
    return v


def choose_forget(species, moves, new_move, margin=1.1):
    """忘れる技の位置（0 始まり）を返す。覚えない方がよければ None"""
    moves = list(moves or [])
    if len(moves) < 4 or new_move in moves:
        return None
    vals = [move_value(species, mv) for mv in moves]
    k = min(range(len(moves)), key=lambda i: vals[i])
    if vals[k] == float("inf"):
        return None
    new_v = move_value(species, new_move)
    if new_v <= vals[k] * margin:
        return None
    if is_damaging(moves[k]) and not is_damaging(new_move):
        if sum(1 for mv in moves if is_damaging(mv)) <= 2:
            return None          # 攻撃技を 2 つより減らさない
    return k
