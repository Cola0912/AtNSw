"""ボールで捕まえられる確率（pokefirered src/battle_script_commands.c Cmd_handleballthrow と同じ計算）

odds = (捕獲率 × ボール倍率 / 10) × (最大HP×3 − HP×2) / (最大HP×3)
ねむり・こおり ×2、どく・まひ・やけど ×1.5。odds > 254 なら必ず捕まる。
そうでなければ odds = 1048560 / √√(16711680 / odds) で、乱数（0〜65535）< odds を 4 回続けて満たせば捕まる。
相手の HP は HP バーの割合しか分からないので、最大HP は個体値 15・努力値 0 として求めた値を使う（推定）。
"""
from math import isqrt

BALL_MULT = {"ITEM_POKE_BALL": 10, "ITEM_GREAT_BALL": 15, "ITEM_ULTRA_BALL": 20, "ITEM_SAFARI_BALL": 15}
SLEEP_LIKE = ("ねむり", "こおり")
POISON_LIKE = ("どく", "もうどく", "まひ", "やけど")


def max_hp(base_hp, level, iv=15, ev=0):
    return (2 * base_hp + iv + ev // 4) * level // 100 + level + 10


def catch_chance(catch_rate, hp_frac, level, base_hp, conds=(), ball="ITEM_POKE_BALL"):
    """1 回投げて捕まる確率（0〜1）"""
    if not catch_rate:
        return None
    mx = max(1, max_hp(base_hp or 50, level or 5))
    hp = max(1, min(mx, round(mx * (1.0 if hp_frac is None else hp_frac))))
    odds = (catch_rate * BALL_MULT.get(ball, 10) // 10) * (mx * 3 - hp * 2) // (3 * mx)
    conds = set(conds or ())
    if conds & set(SLEEP_LIKE):
        odds *= 2
    if conds & set(POISON_LIKE):
        odds = odds * 15 // 10
    if odds > 254:
        return 1.0
    if odds <= 0:
        return 0.0
    b = 1048560 // isqrt(isqrt(16711680 // odds))
    return min(1.0, (b / 65536.0) ** 4)


def catch_table(species, hp_frac, level, conds=()):
    """デバッグ表示用: ボールごとの確率と前提"""
    from battle.data import species as sp_data
    s = sp_data().get(species) or {}
    rate, base = s.get("catch"), (s.get("base") or {}).get("HP")
    if not rate or not base or not level:
        return None
    return {"rate": rate, "hp_frac": None if hp_frac is None else round(hp_frac, 3), "level": level,
            "conds": list(conds or ()),
            "balls": {b: round(catch_chance(rate, hp_frac, level, base, conds, b), 4) for b in
                      ("ITEM_POKE_BALL", "ITEM_GREAT_BALL", "ITEM_ULTRA_BALL")},
            "note": "最大HPは個体値15・努力値0の推定。HPはバーの割合から"}
