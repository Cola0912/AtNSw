"""トレーナーの手持ち（種類・レベル・個体値・技）を pokefirered のソースから読む。

- src/data/trainer_parties.h: sParty_X[] = { {.iv, .lvl, .species, (.moves)} ... }
- src/data/trainers.h: [TRAINER_X] = { ... .party = NO_ITEM_DEFAULT_MOVES(sParty_X) ... }
- data/maps/*/scripts.inc: スクリプトのラベルの中の trainerbattle_* TRAINER_X
個体値 .iv は 0〜255 で、実際の個体値は iv*31/255（src/battle_main.c CreateNPCTrainerParty）。
技が書かれていないトレーナーは、そのレベルで覚える技の最後の4つ。
"""
import re
from functools import lru_cache

from battle import data
from common.paths import PFR


@lru_cache(None)
def parties():
    text = (PFR / "src" / "data" / "trainer_parties.h").read_text(encoding="utf-8")
    out = {}
    for m in re.finditer(r"static const struct \w+ (sParty_\w+)\[\]\s*=\s*\{(.*?)\n\};", text, re.S):
        mons = []
        for b in re.findall(r"\{(.*?)\n\s*\}", m.group(2), re.S):
            iv = re.search(r"\.iv\s*=\s*(\d+)", b)
            lv = re.search(r"\.lvl\s*=\s*(\d+)", b)
            sp = re.search(r"\.species\s*=\s*(SPECIES_\w+)", b)
            mv = re.search(r"\.moves\s*=\s*\{([^}]*)\}", b)
            if not (lv and sp):
                continue
            moves = [x.strip() for x in mv.group(1).split(",") if x.strip() and x.strip() != "MOVE_NONE"] if mv else None
            lvl = int(lv.group(1))
            mons.append({"species": sp.group(1), "level": lvl, "iv": int(iv.group(1)) * 31 // 255 if iv else 0,
                         "moves": moves or data.wild_moves(sp.group(1), lvl)})
        out[m.group(1)] = mons
    return out


@lru_cache(None)
def trainer_party_names():
    text = (PFR / "src" / "data" / "trainers.h").read_text(encoding="utf-8")
    out = {}
    for m in re.finditer(r"\[(TRAINER_\w+)\]\s*=\s*\{(.*?)\n\s*\},", text, re.S):
        p = re.search(r"\.party\s*=\s*\w+\((sParty_\w+)\)", m.group(2))
        if p:
            out[m.group(1)] = p.group(1)
    return out


@lru_cache(None)
def script_trainers():
    """{スクリプトのラベル: TRAINER_X}"""
    out = {}
    for f in (PFR / "data" / "maps").glob("*/scripts.inc"):
        label = None
        for line in f.read_text(encoding="utf-8").splitlines():
            m = re.match(r"^(\w+)::", line)
            if m:
                label = m.group(1)
                continue
            t = re.search(r"trainerbattle\w*\s+(TRAINER_\w+)", line)
            if t and label and label not in out:
                out[label] = t.group(1)
    return out


def party_of(trainer_or_script):
    t = trainer_or_script
    if not t.startswith("TRAINER_"):
        t = script_trainers().get(t)
    if not t:
        return None
    return parties().get(trainer_party_names().get(t, ""), None)
