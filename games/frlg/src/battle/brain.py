"""戦闘で使う技を決める（ダメージ計算による。画面の文字は読まずに、分かっている情報から見積もる）。

- 自分: data/story_replay/party.json（手持ちの種類・レベル・技の並び。先頭が戦闘に出る）。手元の記録
- 相手（野生）: 種類は画像で判定、レベルはそのマップの出現データの範囲の中央、技は覚える技の最後の4つ
- 相手（トレーナー）: pokefirered の trainer_parties.h（後で）
技の画面のカーソル: 2x2（0 左上・1 右上・2 左下・3 右下）
"""
import json
import sqlite3

from battle.calc import Mon, choose_move, damage_range
from battle import data
from common.paths import DATA, DB_PATH

PARTY = DATA / "story_replay" / "party.json"


def uid_of(p):
    """手持ちの1匹を区別する名前。同じ種類が2匹いても混ざらないよう、HP・PP・場に出たかの記録はこれで持つ。
    種類が1匹だけなら種類名そのもの（SPECIES_X）、2匹目からは SPECIES_X#2 …（2026-12-06 バタフリーが2匹になり表示が混ざった）"""
    return p.get("uid") or p["species"]


def species_of(uid):
    """uid_of の名前 → 種類"""
    return uid.split("#")[0] if isinstance(uid, str) else uid


def ensure_uids(party):
    """uid の無い（または重なった）記録に uid を付ける。付いている uid は変えない（並べ替えても同じ1匹を指す）"""
    used = set()
    for p in party:
        u = p.get("uid")
        if u and u not in used and species_of(u) == p["species"]:
            used.add(u)
        else:
            p["uid"] = None
    for p in party:
        if p.get("uid"):
            continue
        u, n = p["species"], 1
        while u in used:
            n += 1
            u = f"{p['species']}#{n}"
        p["uid"] = u
        used.add(u)
    return party


def new_uid(species, party, exclude=None):
    """party に無い、species の uid（進化で種類が変わったとき）"""
    used = {uid_of(p) for p in party if p is not exclude}
    u, n = species, 1
    while u in used:
        n += 1
        u = f"{species}#{n}"
    return u


def load_party(path=PARTY):
    if path.exists():
        return ensure_uids(json.loads(path.read_text(encoding="utf-8")))
    return []


def save_party(party, path=PARTY):
    ensure_uids(party)
    path.write_text(json.dumps(party, ensure_ascii=False, indent=1), encoding="utf-8")


def wild_level(species, map_id, version="FIRERED", db_path=DB_PATH):
    con = sqlite3.connect(db_path)
    rows = con.execute("SELECT min_level, max_level FROM wild_encounters WHERE map_id=? AND species=? AND version=?",
                       (map_id, species, version)).fetchall()
    con.close()
    if not rows:
        return None
    lo = min(r[0] for r in rows)
    hi = max(r[1] for r in rows)
    return (lo + hi) // 2


def pick_move(party, opp_species, map_id, opp_hp_frac=1.0, lead=0, pp=None, table=None):
    """(技の番号, 技, 見積もり) を返す。分からなければ (0, None, {})。
    pp: 先頭のポケモンの技ごとの残りPP（分かっていれば）。残り 0 の技は選ばない"""
    if not party or opp_species in (None, "UNKNOWN") or opp_species not in data.species():
        return 0, None, {}
    me = party[lead]
    att = Mon(me["species"], me["level"], moves=me["moves"], ivs=me.get("ivs", {}), evs=me.get("evs", {}))
    lv = wild_level(opp_species, map_id) or me["level"]
    dfn = Mon(opp_species, lv, moves=data.wild_moves(opp_species, lv), hp_frac=opp_hp_frac)
    skip = {i for i, n in enumerate(pp or []) if n is not None and n <= 0}
    if table is not None:
        table.append({"opp_level": lv, "opp_moves": dfn.moves})
    return choose_move(att, dfn, skip=skip, table=table)


def wild_level_range(species, map_id, version="FIRERED", db_path=DB_PATH):
    con = sqlite3.connect(db_path)
    rows = con.execute("SELECT min_level, max_level FROM wild_encounters WHERE map_id=? AND species=? AND version=?",
                       (map_id, species, version)).fetchall()
    con.close()
    if not rows:
        return None
    return min(r[0] for r in rows), max(r[1] for r in rows)


def weaken_move(party, opp_species, map_id, opp_hp_frac, lead=0, pp=None):
    """捕まえる前に相手を弱らせる技。急所に当たっても倒さない技のうち、いちばん削れるもの。
    (技の番号, 技, {"max_crit": 急所の最大ダメージ, "hp": 相手の残りHPの少なめの見積もり}) を返す。無ければ None。
    倒してしまわないよう、見積もりはどれも相手に厳しく（ダメージが大きく出る側に）とる:
      自分の個体値は31（分からないため最大）、相手は出現表の最低レベル・個体値0（HPと防御が最小）、
      相手の残りHPはバーの割合から1画素（1/48）引いた量、ダメージは乱数最大で急所（2倍）"""
    if not party or opp_species not in data.species() or opp_hp_frac is None:
        return None
    me = party[lead]
    att = Mon(me["species"], me["level"], moves=me["moves"], ivs={k: 31 for k in ("HP", "Attack", "Defense", "Speed", "SpAttack", "SpDefense")},
              evs=me.get("evs", {}))
    rng = wild_level_range(opp_species, map_id)
    lv = rng[0] if rng else max(1, me["level"] - 5)
    dfn = Mon(opp_species, lv, ivs={k: 0 for k in ("HP", "Attack", "Defense", "Speed", "SpAttack", "SpDefense")})
    hp = int(dfn.stats()["HP"] * (opp_hp_frac - 1 / 48))
    best = None
    for i, mv in enumerate(me["moves"]):
        if pp and i < len(pp) and pp[i] is not None and pp[i] <= 0:
            continue
        _, hi = damage_range(att, dfn, mv, crit=True)
        if hi <= 0 or hi >= hp:
            continue
        if best is None or hi > best[2]["max_crit"]:
            best = (i, mv, {"max_crit": hi, "hp": hp})
    return best


def move_cursor_presses(idx):
    """技の画面で idx 番目へ動かす入力（カーソルは前の位置を覚えているので、まず左上へ戻す）"""
    out = ["UP", "LEFT"]
    if idx in (1, 3):
        out.append("RIGHT")
    if idx in (2, 3):
        out.append("DOWN")
    return out
