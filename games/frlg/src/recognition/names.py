"""日本語の名前（ポケモン・技）→ pokefirered の識別子（SPECIES_X / MOVE_X）。

日本語の名前は pokefirered に無い（英語版のソース）ので、手元にある Pokemon Automation の
リソース（external/PA/.../Resources、MIT ライセンス）をその場で読む。表はコピーしない。
- ポケモン: Pokemon/PokemonNameDisplay.json  {slug: {"jpn": "フシギダネ", ...}}
- 技:       PokemonSV/PokemonMovesOCR.json    {"jpn": {slug: ["ひっかく"]}}
slug（"double-slap" など）と識別子（MOVE_DOUBLE_SLAP / MOVE_DOUBLESLAP）は、英数字だけにして突き合わせる。
第3世代と名前が変わった技は合わないことがある（合わなければ None = UNKNOWN）。
"""
import json
import re
from functools import lru_cache
from pathlib import Path

from battle import data

from common.paths import EXTERNAL  # noqa: E402
PA_RES = EXTERNAL / "PA" / "SerialPrograms-0.71.6-Windows-x64" / "Resources"


# 第3世代の識別子と、後の世代の slug で綴りが違うもの（日本語の名前は同じ）
SLUG_ALIASES = {"vise-grip": "vice-grip", "high-jump-kick": "hi-jump-kick", "feint-attack": "faint-attack",
                "smelling-salts": "smelling-salt"}


def _key(s):
    return re.sub(r"[^A-Z0-9]", "", s.upper())


def _load(p):
    return json.loads(p.read_text(encoding="utf-8-sig")) if p.exists() else None


@lru_cache(None)
def species_by_jp():
    d = _load(PA_RES / "Pokemon" / "PokemonNameDisplay.json") or {}
    ids = {_key(k.replace("SPECIES_", "")): k for k in data.species()}
    out = {}
    for slug, names in d.items():
        sid = ids.get(_key(slug))
        if sid and names.get("jpn"):
            out[names["jpn"]] = sid
    return out


@lru_cache(None)
def moves_by_jp():
    d = (_load(PA_RES / "PokemonSV" / "PokemonMovesOCR.json") or {}).get("jpn", {})
    ids = {_key(k.replace("MOVE_", "")): k for k in data.moves()}
    out = {}
    for slug, names in d.items():
        mid = ids.get(_key(SLUG_ALIASES.get(slug, slug)))
        if mid:
            for n in names:
                out[n] = mid
    return out


@lru_cache(None)
def jp_of_species():
    return {v: k for k, v in species_by_jp().items()}


def species_id(jp):
    return species_by_jp().get((jp or "").strip())


def move_id(jp):
    return moves_by_jp().get((jp or "").strip())
