"""戦闘で使う技を決める（ダメージ計算による。画面の文字は読まずに、分かっている情報から見積もる）。

- 自分: data/story_replay/party.json（手持ちの種類・レベル・技の並び。先頭が戦闘に出る）。手元の記録
- 相手（野生）: 種類は画像で判定、レベルはそのマップの出現データの範囲の中央、技は覚える技の最後の4つ
- 相手（トレーナー）: pokefirered の trainer_parties.h（battle.trainers.party_of。レベル・個体値・技）
- 戦闘中の能力の段階（「〜の ぼうぎょりょくが あがった」など）を計算に入れる（2026-12-06）
技の画面のカーソル: 2x2（0 左上・1 右上・2 左下・3 右下）
"""
import json
import sqlite3

from battle.calc import Mon, choose_move, damage_range, ko_within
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


def opp_mon(opp_species, map_id, level=None, moves=None, hp_frac=1.0, ivs=None, stages=None, status=""):
    """相手の Mon。level: 画面で読めたレベル（無ければ出現表の中央）。moves: トレーナーの技（無ければ野生の決め方）"""
    lv = level or wild_level(opp_species, map_id) or 5
    return Mon(opp_species, lv, moves=moves or data.wild_moves(opp_species, lv), ivs=ivs or {}, hp_frac=hp_frac,
               stages=dict(stages or {}), status=status or "")


def my_mon(me, stages=None, status=""):
    return Mon(me["species"], me["level"], moves=me["moves"], ivs=me.get("ivs", {}), evs=me.get("evs", {}),
               stages=dict(stages or {}), status=status or "")


def pick_move(party, opp_species, map_id, opp_hp_frac=1.0, lead=0, pp=None, table=None, opp_level=None,
              opp_moves=None, opp_ivs=None, my_stages=None, opp_stages=None, my_status="", opp_status=""):
    """(技の番号, 技, 見積もり) を返す。分からなければ (0, None, {})。
    pp: 先頭のポケモンの技ごとの残りPP（分かっていれば）。残り 0 の技は選ばない。同じくらい良い技なら残りの多い方
    opp_level: 画面で読めた相手のレベル（読めなければ出現表の中央）。opp_moves・opp_ivs: トレーナーのポケモン（trainers.party_of）
    my_stages・opp_stages: 戦闘中の能力の段階（文で読んだもの。runner が持つ）"""
    if not party or opp_species in (None, "UNKNOWN") or opp_species not in data.species():
        return 0, None, {}
    att = my_mon(party[lead], my_stages, my_status)
    lv = opp_level or wild_level(opp_species, map_id) or party[lead]["level"]
    dfn = opp_mon(opp_species, map_id, level=lv, moves=opp_moves, hp_frac=opp_hp_frac, ivs=opp_ivs,
                  stages=opp_stages, status=opp_status)
    skip = {i for i, n in enumerate(pp or []) if n is not None and n <= 0}
    if table is not None:
        table.append({"opp_level": dfn.level, "opp_level_src": ("トレーナーのデータ" if opp_moves else "画面") if opp_level else "出現表の中央",
                      "opp_moves": dfn.moves, "my_stages": att.stages, "opp_stages": dfn.stages})
    return choose_move(att, dfn, skip=skip, table=table, pp=pp)


MAX_LOOK = 8         # 何ターン先まで見るか


def opp_turns_to_ko(opp: Mon, me: Mon, my_hp, p=0.5):
    """相手が自分（残り my_hp）を倒すのに要るターン数の見積もり: 相手のいちばん危ない技で、倒す確率が p 以上になる最小の回数。
    相手は自分にいちばん効く技を選ぶとして見る（トレーナーの AI は技をばらつかせるが、守る側として厳しく見る）。
    MAX_LOOK ターンで倒せなければ MAX_LOOK + 1"""
    my_hp = max(1, int(my_hp))
    best = MAX_LOOK + 1
    for mv in opp.moves or []:
        for n in range(1, best):
            if ko_within(opp, me, mv, my_hp, n) >= p:
                best = n
                break
    return best


def matchup(me_p, opp_species, map_id, my_hp_frac=1.0, opp_hp_frac=1.0, pp=None, opp_level=None, opp_moves=None,
            opp_ivs=None, my_stages=None, opp_stages=None, my_status="", opp_status="", confused=False, hit_first=0):
    """手持ちの1匹（me_p）が相手と撃ち合ったときの見積もり。
    {"idx", "move", "est", "opp_n"（相手が倒すのに要るターン）, "acts"（倒される前に自分が技を出せる回数）, "p_win"（その回数までに倒す確率）,
     "first"}。
    混乱しているときは、技を出せる回数を半分に見る（自分を攻撃する確率が半分。battle_util.c）。
    hit_first: 入れ替えで場に出るときに先に受けるダメージ（相手の行動1回分）。分からなければ見積もりで入れる"""
    if opp_species in (None, "UNKNOWN") or opp_species not in data.species():
        return None
    lv = opp_level or wild_level(opp_species, map_id) or me_p["level"]
    att = my_mon(me_p, my_stages, my_status)
    dfn = opp_mon(opp_species, map_id, level=lv, moves=opp_moves, hp_frac=opp_hp_frac, ivs=opp_ivs,
                  stages=opp_stages, status=opp_status)
    my_max = att.stats()["HP"]
    my_hp = max(0, round(my_max * my_hp_frac) - (hit_first or 0))
    if my_hp <= 0:
        return {"idx": 0, "move": None, "est": {}, "opp_n": 0, "acts": 0, "p_win": 0.0, "first": None, "my_hp": 0}
    a, b = att.speed(), dfn.speed()
    first = "me" if a > b else "opp" if b > a else "tie"
    opp_n = opp_turns_to_ko(dfn, att, my_hp)
    acts = opp_n if first == "me" else opp_n - 1
    if confused:
        acts = acts // 2
    acts = max(0, acts)
    skip = {i for i, n in enumerate(pp or []) if n is not None and n <= 0}
    idx, mv, est = choose_move(att, dfn, skip=skip, pp=pp, deadline=acts or None)
    if mv is None:
        p_win = 0.0
    else:
        p_win = ko_within(att, dfn, mv, round(dfn.stats()["HP"] * dfn.hp_frac), acts) if acts else 0.0
    return {"idx": idx, "move": mv, "est": est, "opp_n": opp_n, "acts": acts, "p_win": round(p_win, 4),
            "first": first, "my_hp": my_hp}


def switch_in_damage(opp_species, map_id, me_p, opp_level=None, opp_moves=None, opp_ivs=None, opp_stages=None):
    """入れ替えて場に出たポケモンが、その場で受けるダメージの見積もり（相手のいちばん効く技の乱数の真ん中。命中は入れない）"""
    from battle.calc import damage_range as _dr
    if opp_species not in data.species():
        return 0
    lv = opp_level or wild_level(opp_species, map_id) or me_p["level"]
    dfn_me = my_mon(me_p)
    opp = opp_mon(opp_species, map_id, level=lv, moves=opp_moves, ivs=opp_ivs, stages=opp_stages)
    best = 0
    for mv in opp.moves or []:
        lo, hi = _dr(opp, dfn_me, mv)
        best = max(best, (lo + hi) // 2)
    return best


def first_strike(party, opp_species, map_id, lead=0, opp_level=None, my_stages=None, opp_stages=None,
                 my_status="", opp_status=""):
    """どちらが先に動くかの見積もり。"me" | "opp" | "tie" | None（分からない）。
    相手は個体値31（速く見積もる）、自分は記録の個体値（無ければ15）。電光石火などの優先度は見ない"""
    if not party or opp_species not in data.species():
        return None
    me = my_mon(party[lead], my_stages, my_status)
    lv = opp_level or (wild_level_range(opp_species, map_id) or (None, None))[1] or me.level
    op = Mon(opp_species, lv, ivs={k: 31 for k in ("HP", "Attack", "Defense", "Speed", "SpAttack", "SpDefense")},
             stages=dict(opp_stages or {}), status=opp_status or "")
    a, b = me.speed(), op.speed()
    return "me" if a > b else "opp" if b > a else "tie"


def wild_level_range(species, map_id, version="FIRERED", db_path=DB_PATH):
    con = sqlite3.connect(db_path)
    rows = con.execute("SELECT min_level, max_level FROM wild_encounters WHERE map_id=? AND species=? AND version=?",
                       (map_id, species, version)).fetchall()
    con.close()
    if not rows:
        return None
    return min(r[0] for r in rows), max(r[1] for r in rows)


def weaken_move(party, opp_species, map_id, opp_hp_frac, lead=0, pp=None, my_stages=None, opp_stages=None, opp_level=None):
    """捕まえる前に相手を弱らせる技。急所に当たっても倒さない技のうち、いちばん削れるもの。
    (技の番号, 技, {"max_crit": 急所の最大ダメージ, "hp": 相手の残りHPの少なめの見積もり}) を返す。無ければ None。
    倒してしまわないよう、見積もりはどれも相手に厳しく（ダメージが大きく出る側に）とる:
      自分の個体値は31（分からないため最大）、相手は出現表の最低レベル・個体値0（HPと防御が最小）、
      相手の残りHPはバーの割合から1画素（1/48）引いた量、ダメージは乱数最大で急所（2倍）
    能力の段階（文で読んだもの）は急所の規則で入れる（自分の攻撃は上がっているときだけ、相手の防御は下がっているときだけ）"""
    if not party or opp_species not in data.species() or opp_hp_frac is None:
        return None
    me = party[lead]
    att = Mon(me["species"], me["level"], moves=me["moves"], ivs={k: 31 for k in ("HP", "Attack", "Defense", "Speed", "SpAttack", "SpDefense")},
              evs=me.get("evs", {}), stages=dict(my_stages or {}))
    # 画面で読めたレベルがあればそれを使う。出現表で分からないときに「自分のレベル -5」としていたため、Lv41 のリザードンで
    # Lv13 のイワークを Lv36 とみなし（HP 71）、ひのこで倒してしまった（2026-12-09 実機 イワヤマトンネル。途中から始めて位置が未確定だった）
    rng = wild_level_range(opp_species, map_id)
    if opp_level:
        lv = int(opp_level)
    elif rng:
        lv = rng[0]
    else:
        return None         # レベルが分からない: 倒すおそれがあるので弱らせない
    dfn = Mon(opp_species, lv, ivs={k: 0 for k in ("HP", "Attack", "Defense", "Speed", "SpAttack", "SpDefense")},
              stages=dict(opp_stages or {}))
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


# 捕まえる前に使う状態異常の技（捕まえやすさ: ねむり・こおり 2倍、まひ・どく・やけど 1.5倍。battle_script_commands.c Cmd_handleballthrow）。
# ダメージで倒しうる どく・やけど は使わない（どくのこな など。2026-12-06 の指示）。上から順に優先
CATCH_STATUS_EFFECTS = ("EFFECT_SLEEP", "EFFECT_PARALYZE")


def speed_range(species, level):
    """素早さの幅（個体値 0・下がる性格 〜 個体値 31・上がる性格。努力値は 0 とみなす）"""
    b = data.species()[species]["base"]["Speed"]
    lo = int((int((2 * b) * level / 100) + 5) * 0.9)
    hi = int((int((2 * b + 31) * level / 100) + 5) * 1.1)
    return lo, hi


def surely_faster(me_species, me_level, opp_species, opp_level):
    """自分がかならず先に動けるか（いちばん遅い自分 > いちばん速い相手）"""
    try:
        return speed_range(me_species, me_level)[0] > speed_range(opp_species, opp_level)[1]
    except (KeyError, TypeError):
        return False


def status_move(party, opp_species, lead=0, pp=None, opp_status=None, effects=None):
    """捕まえる前に使う状態異常の技 (技の番号, 技, {"effect", "acc"})。相手がもう状態異常・使える技が無ければ None。
    相性で効かない技（でんじは は じめん に効かない: 技のタイプの相性が 0）は使わない"""
    if not party or opp_species not in data.species() or opp_status:
        return None
    me = party[lead]
    types = data.species()[opp_species]["types"]
    best = None
    for i, mv_id in enumerate(me["moves"]):
        if pp and i < len(pp) and pp[i] is not None and pp[i] <= 0:
            continue
        mv = data.moves().get(mv_id) or {}
        eff = mv.get("effect")
        if eff not in (effects or CATCH_STATUS_EFFECTS) or data.effectiveness(mv.get("type"), types) == 0:
            continue
        key = (-CATCH_STATUS_EFFECTS.index(eff), mv.get("accuracy") or 100)
        if best is None or key > best[0]:
            best = (key, i, mv_id, {"effect": eff, "acc": (mv.get("accuracy") or 100) / 100})
    return best[1:] if best else None


def move_cursor_presses(idx):
    """技の画面で idx 番目へ動かす入力（カーソルは前の位置を覚えているので、まず左上へ戻す）"""
    out = ["UP", "LEFT"]
    if idx in (1, 3):
        out.append("RIGHT")
    if idx in (2, 3):
        out.append("DOWN")
    return out
