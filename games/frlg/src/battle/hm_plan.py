"""ひでんマシンを、だれに覚えさせて、どの技を忘れさせるかを決める。

2026-12 ユーザーの方針: 秘伝技要員はニドラン♂（系統）とオニスズメ（系統）。いあいぎり・かいりき・いわくだきは
ニドラン♂の系統（なみのりはニドキングだけが覚える）、そらをとぶはオニスズメの系統。フラッシュなどは手順の指定どおり。
覚えられるかは pokefirered の src/data/pokemon/tmhm_learnsets.h で確かめる。
"""
import re
from functools import lru_cache

from battle.data import _read, moves

SLAVE_LINES = {
    "MOVE_CUT": ("SPECIES_NIDORAN_M", "SPECIES_NIDORINO", "SPECIES_NIDOKING"),
    "MOVE_STRENGTH": ("SPECIES_NIDORAN_M", "SPECIES_NIDORINO", "SPECIES_NIDOKING"),
    "MOVE_ROCK_SMASH": ("SPECIES_NIDORAN_M", "SPECIES_NIDORINO", "SPECIES_NIDOKING"),
    "MOVE_SURF": ("SPECIES_NIDOKING",),
    "MOVE_FLY": ("SPECIES_SPEAROW", "SPECIES_FEAROW"),
}
HM_MOVES = {"MOVE_CUT", "MOVE_FLY", "MOVE_SURF", "MOVE_STRENGTH", "MOVE_FLASH", "MOVE_ROCK_SMASH", "MOVE_WATERFALL"}


@lru_cache(None)
def tmhm():
    """{SPECIES_X: {"MOVE_CUT", ...}}（わざマシン・ひでんマシンで覚えられる技）"""
    text = _read("src/data/pokemon/tmhm_learnsets.h")
    out = {}
    for m in re.finditer(r"\[(SPECIES_\w+)\]\s*=\s*TMHM_LEARNSET\((.*?)\)\s*,\s*\n", text, re.S):
        out[m.group(1)] = {"MOVE_" + t for t in re.findall(r"TMHM\((?:TM|HM)\d+_(\w+)\)", m.group(2))}
    return out


def can_learn(species, move):
    return move in tmhm().get(species, set())


def forget_choice(mon_moves, keep=()):
    """4 つ覚えているときに忘れさせる技。秘伝技・keep は残す。威力の無い技（変化技）から、無ければ威力のいちばん低い技"""
    md = moves()
    cand = [m for m in mon_moves if m not in HM_MOVES and m not in keep]
    if not cand:
        return None
    return min(cand, key=lambda m: ((md.get(m) or {}).get("power") or 0, mon_moves.index(m)))


def forget_for_story(mon, new_move, defeated=()):
    """ひでん技を覚えさせるとき、この先の強い相手への効き目がいちばん下がらない技（battle.moveplan）。分からなければ None"""
    try:
        from battle.moveplan import score, upcoming
        tr = upcoming(defeated)
        mv = list(mon.get("moves") or [])
        best = None
        for i, m in enumerate(mv):
            if m in HM_MOVES:
                continue
            s, _ = score(mon, mv[:i] + [new_move] + mv[i + 1:], tr)
            if best is None or s > best[0]:
                best = (s, m)
        return best[1] if best else None
    except Exception:
        return None


def teach_target(op, party, hm_slaves=True):
    """(手持ちの番号, 忘れる技 or None)。覚えさせられるポケモンがいなければ (None, 理由)"""
    move = op["move"]
    names = []
    if hm_slaves and move in SLAVE_LINES:
        names = list(SLAVE_LINES[move])
    else:
        names = [op.get("mon")] + list(op.get("mon_prefer") or []) + ([op["mon_fallback"]] if op.get("mon_fallback") else [])
    for want in names:
        for k, p in enumerate(party):
            if p.get("species") != want:
                continue
            if not can_learn(want, move):
                continue
            mv = list(p.get("moves") or [])
            if move in mv:
                return k, None
            if len(mv) < 4:
                return k, None
            f = op.get("forget") if (op.get("mon") == want and op.get("forget") in mv) else None
            return k, (f or forget_for_story(p, move) or forget_choice(mv))
    return None, f"{move} を覚えさせるポケモン（{names}）が手持ちにいない"
