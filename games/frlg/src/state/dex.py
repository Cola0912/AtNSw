"""図鑑の「捕まえた」記録（data/story_replay/dex.json）。

ゲームの図鑑は、捕まえた・もらった・進化した・交換したポケモンを「捕まえた」として数える。
博士の助手は捕まえた数に応じて道具をくれる（例: 2番道路のゲートで 10 匹 → ひでん05 フラッシュ）ので、数を数える。
- 記録は自動攻略が見た出来事（捕獲・進化・手持ちの記録）から作る。ゲームの図鑑そのものは読んでいない（推定）。
- 戦闘中、捕まえたことのある野生には相手の HP 枠にボールの印が出る（pokefirered battle_interface.c
  TryAddPokeballIconToHealthbox）。印が読めたら、それで記録を確かめる。
"""
import json
import time

from common.paths import DATA

PATH = DATA / "story_replay" / "dex.json"


def load(path=PATH):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"caught": {}, "note": "捕まえた種類 -> {how, t}。自動攻略の記録からの推定"}


def save(d, path=PATH):
    path.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")


def has(species, path=PATH):
    return species in load(path)["caught"]


def add(species, how, path=PATH):
    """記録に足す。新しく足したら True"""
    if not species or not species.startswith("SPECIES_"):
        return False
    d = load(path)
    if species in d["caught"]:
        return False
    d["caught"][species] = {"how": how, "t": time.strftime("%Y-%m-%d %H:%M:%S")}
    save(d, path)
    return True


def count(path=PATH):
    return len(load(path)["caught"])
