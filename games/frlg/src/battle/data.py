"""戦闘の計算に使うデータを pokefirered のソースから読む（ゲームの資産そのものは持ち出さない。数値だけを読む）。

- 種族値・タイプ・経験値の型: src/data/pokemon/species_info.h
- 技（威力・タイプ・命中・PP・効果・優先度）: src/data/battle_moves.h
- タイプ相性: src/battle_main.c の gTypeEffectiveness
- レベルで覚える技: src/data/pokemon/level_up_learnsets.h と level_up_learnset_pointers.h
"""
import re
from functools import lru_cache

from common.paths import PFR

# 第3世代はタイプで物理・特殊が決まる（include/pokemon.h の IS_TYPE_PHYSICAL: TYPE_MYSTERY より前が物理）
PHYSICAL_TYPES = {"TYPE_NORMAL", "TYPE_FIGHTING", "TYPE_FLYING", "TYPE_POISON", "TYPE_GROUND", "TYPE_ROCK",
                  "TYPE_BUG", "TYPE_GHOST", "TYPE_STEEL"}


def _read(rel):
    return (PFR / rel).read_text(encoding="utf-8")


@lru_cache(None)
def species():
    """{SPECIES_X: {"base": {HP,Attack,Defense,Speed,SpAttack,SpDefense}, "types": (t1,t2), "growth": ..., "catch": n,
    "exp": n}}"""
    text = _read("src/data/pokemon/species_info.h")
    out = {}
    for m in re.finditer(r"\[(SPECIES_\w+)\]\s*=\s*\{(.*?)\n\s*\},", text, re.S):
        b = m.group(2)

        def num(k):
            mm = re.search(rf"\.{k}\s*=\s*(\d+)", b)
            return int(mm.group(1)) if mm else None
        t = re.search(r"\.types\s*=\s*\{\s*(TYPE_\w+)\s*,\s*(TYPE_\w+)\s*\}", b)
        g = re.search(r"\.growthRate\s*=\s*(GROWTH_\w+)", b)
        if num("baseHP") is None:
            continue
        out[m.group(1)] = {
            "base": {"HP": num("baseHP"), "Attack": num("baseAttack"), "Defense": num("baseDefense"),
                     "Speed": num("baseSpeed"), "SpAttack": num("baseSpAttack"), "SpDefense": num("baseSpDefense")},
            "types": (t.group(1), t.group(2)) if t else ("TYPE_NORMAL", "TYPE_NORMAL"),
            "growth": g.group(1) if g else None, "catch": num("catchRate"), "exp": num("expYield"),
        }
    return out


@lru_cache(None)
def weights():
    """{SPECIES_X: 重さ（0.1kg 単位）}（src/data/pokemon/pokedex_entries.h。図鑑番号の名前と種類の名前は同じ）。
    けたぐり の威力に使う（battle_script_commands.c Cmd_weightdamagecalculation）"""
    text = _read("src/data/pokemon/pokedex_entries.h")
    out = {}
    for m in re.finditer(r"\[NATIONAL_DEX_(\w+)\]\s*=\s*\{(.*?)\}", text, re.S):
        w = re.search(r"\.weight\s*=\s*(\d+)", m.group(2))
        if w:
            out["SPECIES_" + m.group(1)] = int(w.group(1))
    return out


WEIGHT_TO_POWER = ((100, 20), (250, 40), (500, 60), (1000, 80), (2000, 100))   # sWeightToDamageTable。それ以上は 120


def low_kick_power(species_id):
    w = weights().get(species_id)
    if w is None:
        return None
    for lim, pw in WEIGHT_TO_POWER:
        if lim > w:
            return pw
    return 120


@lru_cache(None)
def moves():
    """{MOVE_X: {power, type, accuracy, pp, effect, priority, chance, target}}。target はダブルバトルの対象
    （MOVE_TARGET_SELECTED: 相手を 1 匹選ぶ / MOVE_TARGET_BOTH: 相手 2 匹 / MOVE_TARGET_USER: 自分 など）"""
    text = _read("src/data/battle_moves.h")
    out = {}
    for m in re.finditer(r"\[(MOVE_\w+)\]\s*=\s*\{(.*?)\n\s*\},", text, re.S):
        b = m.group(2)

        def val(k, cast=int):
            mm = re.search(rf"\.{k}\s*=\s*(-?\w+)", b)
            if not mm:
                return None
            try:
                return cast(mm.group(1))
            except ValueError:
                return mm.group(1)
        out[m.group(1)] = {"power": val("power"), "type": val("type", str), "accuracy": val("accuracy"),
                           "pp": val("pp"), "effect": val("effect", str), "priority": val("priority"),
                           "chance": val("secondaryEffectChance"), "target": val("target", str)}
    return out


@lru_cache(None)
def type_chart():
    """{(攻撃タイプ, 防御タイプ): 倍率}。書かれていない組は 1.0。フォーサイトの区切り以降（ゴーストへの無効）も含める"""
    text = _read("src/battle_main.c")
    body = text[text.index("gTypeEffectiveness"):]
    body = body[:body.index("};")]
    mul = {"TYPE_MUL_NO_EFFECT": 0.0, "TYPE_MUL_NOT_EFFECTIVE": 0.5, "TYPE_MUL_SUPER_EFFECTIVE": 2.0,
           "TYPE_MUL_NORMAL": 1.0}
    out = {}
    for a, d, e in re.findall(r"(TYPE_\w+),\s*(TYPE_\w+),\s*(TYPE_MUL_\w+)", body):
        if a.startswith("TYPE_FORESIGHT"):
            continue
        out[(a, d)] = mul[e]
    return out


def effectiveness(move_type, def_types):
    tc = type_chart()
    m = 1.0
    for t in dict.fromkeys(def_types):      # 同じタイプ2つは1回だけ
        m *= tc.get((move_type, t), 1.0)
    return m


@lru_cache(None)
def learnsets():
    """{SPECIES_X: [(レベル, MOVE_X), ...]}"""
    ls = _read("src/data/pokemon/level_up_learnsets.h")
    tables = {}
    for m in re.finditer(r"static const u16 (s\w+LevelUpLearnset)\[\]\s*=\s*\{(.*?)\};", ls, re.S):
        tables[m.group(1)] = [(int(l), mv) for l, mv in re.findall(r"LEVEL_UP_MOVE\(\s*(\d+)\s*,\s*(MOVE_\w+)\s*\)",
                                                                   m.group(2))]
    ptr = _read("src/data/pokemon/level_up_learnset_pointers.h")
    out = {}
    for sp, tab in re.findall(r"\[(SPECIES_\w+)\]\s*=\s*(s\w+LevelUpLearnset)", ptr):
        out[sp] = tables.get(tab, [])
    return out


def wild_moves(species_id, level):
    """野生のポケモンが持つ技（覚える技のうちレベル以下の最後の4つ。第3世代の野生の決め方）"""
    got = [mv for l, mv in learnsets().get(species_id, []) if l <= level]
    out = []
    for mv in got:
        if mv in out:
            continue
        out.append(mv)
    return out[-4:]



@lru_cache(None)
def evolutions():
    """{SPECIES_X: [(方法, 値, 進化先)]}（src/data/pokemon/evolution.h）"""
    text = _read("src/data/pokemon/evolution.h")
    out = {}
    for line in text.splitlines():
        m = re.match(r"\s*\[(SPECIES_\w+)\]\s*=\s*\{(.*)\}", line)
        if not m:
            continue
        out[m.group(1)] = [(a, int(b) if b.isdigit() else b, c)
                           for a, b, c in re.findall(r"\{(EVO_\w+),\s*(\w+),\s*(SPECIES_\w+)\}", m.group(2))]
    return out
