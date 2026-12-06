"""pokefirered の src/data/pokemon/species_info.h から、種類ごとの努力値（evYield_*）を読む"""
import re

from common.paths import PFR

STATS = ("HP", "Attack", "Defense", "Speed", "SpAttack", "SpDefense")


def load_ev_yields(path=None):
    """{SPECIES_X: {"HP": 0, "Attack": 0, ..., "SpAttack": 1, ...}}"""
    text = (path or PFR / "src" / "data" / "pokemon" / "species_info.h").read_text(encoding="utf-8")
    out = {}
    for m in re.finditer(r"\[(SPECIES_\w+)\]\s*=\s*\{(.*?)\n\s*\},", text, re.S):
        body = m.group(2)
        ev = {}
        for st in STATS:
            mm = re.search(rf"\.evYield_{st}\s*=\s*(\d+)", body)
            if mm:
                ev[st] = int(mm.group(1))
        if ev:
            out[m.group(1)] = ev
    return out


def wanted_only(ev, wanted):
    """努力値が wanted（例 {"Speed", "SpAttack"}）にだけ入る相手か"""
    return any(ev.get(s, 0) for s in wanted) and not any(v for s, v in ev.items() if s not in wanted)
