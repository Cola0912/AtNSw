"""どの技を覚えさせておくと、この先のストーリー攻略にいちばん役に立つかを見積もる。

2026-12-09 ユーザー「どの技を覚えさせておくのが1番ストーリー攻略に使えるかを考慮して育成して」。

考え方:
- この先に戦う強い相手（ジムリーダー・ライバル・サカキ・四天王）を、ストーリーの順に並べておく（BOSSES）。
  まだ倒していない最初の数人を「この先の相手」として使う（近い相手ほど重い）
- 技の組み合わせ（4 つ）の点数 = この先の相手のポケモン 1 匹ずつについて、組み合わせの中でいちばん効く技の
  「1 ターンに削れる割合」（ダメージの乱数の真ん中 × 命中 ÷ 相手の最大 HP、1 で頭打ち）の重み付きの平均。
  ねむり・まひ にする技は少しだけ足す（倒す速さには入らないが、捕獲・危ない相手で役に立つ）
- 自分のレベルは、相手のポケモンの最高レベルまでは上がっているとみなす（その相手と戦う頃のレベル）
- ひでん技は忘れない（battle.learn.HM_MOVES）
値うちは見積もりで、勝てる確率そのものではない。
"""
from battle import data
from battle.calc import Mon, damage_range, hit_chance
from battle.learn import HM_MOVES, STATUS_VALUE, choose_forget, is_damaging

# ストーリーの順（最初のポケモンはヒトカゲなので、ライバルはゼニガメの組）
BOSSES = [
    "TRAINER_LEADER_LT_SURGE",
    "TRAINER_RIVAL_SS_ANNE_SQUIRTLE",
    "TRAINER_LEADER_ERIKA",
    "TRAINER_BOSS_GIOVANNI",
    "TRAINER_RIVAL_POKEMON_TOWER_SQUIRTLE",
    "TRAINER_RIVAL_SILPH_SQUIRTLE",
    "TRAINER_BOSS_GIOVANNI_2",
    "TRAINER_LEADER_SABRINA",
    "TRAINER_LEADER_KOGA",
    "TRAINER_LEADER_BLAINE",
    "TRAINER_LEADER_GIOVANNI",
    "TRAINER_RIVAL_ROUTE22_LATE_SQUIRTLE",
    "TRAINER_ELITE_FOUR_LORELEI",
    "TRAINER_ELITE_FOUR_BRUNO",
    "TRAINER_ELITE_FOUR_AGATHA",
    "TRAINER_ELITE_FOUR_LANCE",
    "TRAINER_CHAMPION_FIRST_SQUIRTLE",
]
LOOK_AHEAD = 4          # この先の相手として見る人数
CHANGE_MARGIN = 0.02    # 点数がこれより上がるときだけ技を入れ替える（行ったり来たりしない）
STATUS_BONUS = {"EFFECT_SLEEP": 0.06, "EFFECT_PARALYZE": 0.04}
# 確かな技（命中 0.9 以上・PP 10 以上）でどれだけ戦えるかも点に入れる。命中 75・PP 5 のメガトンキックだけに
# 頼る組み合わせは、外れたり PP が切れたりする（2026-12-09 ユーザー「命中が低くて決まらないパターンが多い」）
RELIABLE_W = 0.35
# 同じ点の組み合わせ（一番効く技が別の技で決まる）を分けるため、全部の技の平均の削り量を少しだけ足す
# （ひっかく と メタルクロー のどちらを残すか、など）
SPREAD_W = 0.03


def upcoming(defeated=(), n=LOOK_AHEAD):
    """まだ倒していない強い相手（ストーリーの順に n 人）"""
    d = set(defeated or ())
    return [t for t in BOSSES if t not in d][:n]


def _opp_mons(trainers):
    from battle.trainers import party_of
    out = []
    for i, t in enumerate(trainers):
        w = 1.0 / (1.0 + 0.5 * i)
        for p in party_of(t) or []:
            out.append((t, p, w))
    return out


def _mon_with(me, moves, level):
    return Mon(me["species"], max(me.get("level") or 1, level), moves=list(moves), ivs=me.get("ivs", {}),
               evs=me.get("evs", {}))


def _foe(p):
    sp = data.species().get(p["species"]) or {}
    ivs = {k: p.get("iv", 0) for k in (sp.get("base") or {})}
    return Mon(p["species"], p["level"], moves=p.get("moves") or data.wild_moves(p["species"], p["level"]), ivs=ivs)


def per_turn(att, dfn, move):
    """その技で 1 ターンに削れる割合の見込み（乱数の真ん中 × 命中 ÷ 最大 HP、1 で頭打ち）"""
    m = data.moves().get(move) or {}
    if not is_damaging(move):
        return 0.0
    try:
        lo, hi = damage_range(att, dfn, move)
        acc = hit_chance(att, dfn, move)
    except Exception:
        return 0.0
    hp = max(1, dfn.stats()["HP"])
    return min(1.0, (lo + hi) / 2 * acc / hp) if m else 0.0


def _reliable(move):
    m = data.moves().get(move) or {}
    return (m.get("accuracy") or 100) >= 90 and (m.get("pp") or 0) >= 10


def score(me, moves, trainers):
    """技の組み合わせ moves の点数（0〜1 くらい）と、相手ごとの内訳"""
    from battle.trainers import party_of
    mons = _opp_mons(trainers)
    if not mons:
        return 0.0, []
    total, wsum, rows, spread = 0.0, 0.0, [], 0.0
    bonus = sum(STATUS_BONUS.get((data.moves().get(mv) or {}).get("effect"), 0.0) for mv in moves)
    for t, p, w in mons:
        lv = max(q["level"] for q in (party_of(t) or [p]))
        att = _mon_with(me, moves, lv)
        dfn = _foe(p)
        vals = {mv: per_turn(att, dfn, mv) for mv in moves}
        best = max(vals.values()) if vals else 0.0
        rel = max([v for mv, v in vals.items() if _reliable(mv)] or [0.0])
        total += w * min(1.0, (1 - RELIABLE_W) * best + RELIABLE_W * rel + bonus)
        spread += w * (sum(vals.values()) / max(1, len(vals)))
        wsum += w
        rows.append({"trainer": t, "opp": p["species"], "opp_level": p["level"], "best": max(vals, key=vals.get) if vals else None,
                     "per_turn": round(best, 3)})
    return (total + SPREAD_W * spread) / wsum, rows


# メールバグ（任意コード実行の前提）に要る技（2026-12-09 ユーザー「任意コード実行の準備を進めて」）。
# カモネギの はたきおとす は忘れない。バリヤードの リサイクル は必ず覚える（ほかの技の値うちに関わらず）
MUST_KEEP = {"SPECIES_FARFETCHD": {"MOVE_KNOCK_OFF"}, "SPECIES_MR_MIME": {"MOVE_RECYCLE"}}
MUST_LEARN = {"SPECIES_MR_MIME": {"MOVE_RECYCLE"}, "SPECIES_FARFETCHD": {"MOVE_KNOCK_OFF"}}


# 種類ごとの育成方針（2026-12-10 ユーザー「バリヤンの覚えるレベル技も育成方針を立てて必要な物を覚えさせて」）。
# learn: 覚える技（必要な物）。decline: 覚えない技。forget: 忘れてよい順（先頭から忘れる）。
# バリヤード: 役目はメールバグの リサイクル（Lv33）。育てるあいだ自分で戦えるよう、エスパーの攻撃技（ねんりき → サイケこうせん
# → サイコキネシス。上位の技を覚えたら下位を忘れる）と、相性を補う マジカルリーフ を持つ。
# おうふくビンタ（攻撃の低いバリヤードの物理）・壁・アンコール などは自動の戦いでは使わないので覚えない
SPECIES_PLAN = {
    "SPECIES_MR_MIME": {
        "learn": {"MOVE_MAGICAL_LEAF", "MOVE_PSYBEAM", "MOVE_RECYCLE", "MOVE_PSYCHIC"},
        "decline": {"MOVE_DOUBLE_SLAP", "MOVE_LIGHT_SCREEN", "MOVE_REFLECT", "MOVE_ENCORE", "MOVE_TRICK",
                    "MOVE_ROLE_PLAY", "MOVE_BATON_PASS", "MOVE_SAFEGUARD"},
        "forget": ["MOVE_MEDITATE", "MOVE_BARRIER", "MOVE_DOUBLE_SLAP", "MOVE_LIGHT_SCREEN", "MOVE_REFLECT",
                   "MOVE_ENCORE", "MOVE_SUBSTITUTE", "MOVE_CONFUSION"],
    },
}
# 上位の技を覚えたら下位の技と入れ替える、から外す技の効果（威力が低くても役目が違う: 先制・みねうち）
NO_SUPERSEDE = {"EFFECT_QUICK_ATTACK", "EFFECT_FALSE_SWIPE"}


def _power(move):
    from battle import data as _d
    m = _d.moves().get(move) or {}
    hits = 3.0 if m.get("effect") == "EFFECT_MULTI_HIT" else (2.0 if m.get("effect") == "EFFECT_DOUBLE_HIT" else 1.0)
    return (m.get("power") or 0) * hits * (m.get("accuracy") or 100) / 100


def superseded(moves, new_move, keep=()):
    """new_move の下位の技（同じタイプの攻撃技で、威力×命中×回数が new_move より 1 割以上低い）の位置。
    いちばん弱いものを返す。無ければ None（2026-12-10 ユーザー「上位互換になる技は下位互換と交換して。念力はサイコキネシスと交換等」）"""
    from battle import data as _d
    nm = _d.moves().get(new_move) or {}
    if not is_damaging(new_move) or nm.get("effect") in NO_SUPERSEDE:
        return None
    cand = []
    for k, mv in enumerate(moves):
        om = _d.moves().get(mv) or {}
        if mv in keep or not is_damaging(mv) or om.get("effect") in NO_SUPERSEDE:
            continue
        if om.get("type") == nm.get("type") and _power(mv) * 1.1 <= _power(new_move):
            cand.append(k)
    return min(cand, key=lambda k: _power(moves[k])) if cand else None


def choose_forget_plan(me, new_move, defeated=(), trainers=None):
    """レベルアップで new_move を覚えるとき、忘れる技の位置（0 始まり）。覚えない方がよければ None。
    この先の相手が分からなければ、技の値うちだけで決める（battle.learn.choose_forget）"""
    moves = list(me.get("moves") or [])
    if len(moves) < 4 or new_move in moves:
        return None
    keep = HM_MOVES | MUST_KEEP.get(me.get("species"), set())
    plan = SPECIES_PLAN.get(me.get("species"))
    sup = superseded(moves, new_move, keep)
    if plan:
        if new_move in plan.get("decline", ()):
            return None
        if new_move in plan.get("learn", ()) or new_move in MUST_LEARN.get(me.get("species"), set()):
            if sup is not None:
                return sup
            for mv in plan.get("forget", []):
                if mv in moves and mv not in keep and mv not in plan.get("learn", ()):
                    return moves.index(mv)
            from battle.learn import move_value
            cand = [k for k, mv in enumerate(moves) if mv not in keep and mv not in plan.get("learn", ())]
            return min(cand, key=lambda k: move_value(me["species"], moves[k])) if cand else None
    if sup is not None:
        return sup
    if new_move in MUST_LEARN.get(me.get("species"), set()):
        # 必ず覚える: 忘れてよい技のうち、値うちのいちばん低いもの
        from battle.learn import move_value
        cand = [k for k, mv in enumerate(moves) if mv not in keep]
        return min(cand, key=lambda k: move_value(me["species"], moves[k])) if cand else None
    trainers = trainers if trainers is not None else upcoming(defeated)
    if not trainers:
        k = choose_forget(me["species"], moves, new_move)
        return None if k is None or moves[k] in keep else k
    base, _ = score(me, moves, trainers)
    best_k, best_s = None, base
    for k, mv in enumerate(moves):
        if mv in keep:
            continue
        cand = moves[:k] + [new_move] + moves[k + 1:]
        if sum(1 for x in cand if is_damaging(x)) < 2 and sum(1 for x in moves if is_damaging(x)) >= 2:
            continue                    # 攻撃技を 2 つより減らさない
        s, _ = score(me, cand, trainers)
        if s > best_s:
            best_k, best_s = k, s
    if best_k is None or best_s < base + CHANGE_MARGIN:
        # この先のボスへの点数が上がらなくても、技そのものの値うちで明らかに良い技（ひっかく → きりさく など）は覚える。
        # ボスへの点数は「相手ごとにいちばん強い 1 つの技」で決まるので、かえんほうしゃ があると 2 つ目の攻撃技は
        # 何を覚えても点数が変わらず、つばさでうつ・きりさく を断っていた（2026-12-09 ユーザー「なんで覚えさせなかったの」）。
        # ボスへの点数が下がらないときだけ
        k = choose_forget(me["species"], moves, new_move)
        if k is None or moves[k] in keep:
            return None
        cand = moves[:k] + [new_move] + moves[k + 1:]
        s, _ = score(me, cand, trainers)
        return k if s >= base - CHANGE_MARGIN else None
    return best_k


def future_moves(species, level, upto=None):
    """これからレベルアップで覚える技 [(レベル, 技)]（いまのレベルより上。進化後は見ない）"""
    return [(l, mv) for l, mv in data.learnsets().get(species, []) if l > level and (upto is None or l <= upto)]


def best_set(me, pool, trainers):
    """技の候補 pool（今の技 + これから覚える技 など）から、点数がいちばん高い 4 つ。ひでん技は必ず残す"""
    from itertools import combinations
    keep = [mv for mv in me.get("moves") or [] if mv in HM_MOVES]
    rest = [mv for mv in dict.fromkeys(pool) if mv not in keep]
    k = max(0, 4 - len(keep))
    best = (-1.0, None)
    for combo in combinations(rest, min(k, len(rest))):
        s, _ = score(me, keep + list(combo), trainers)
        if s > best[0]:
            best = (s, keep + list(combo))
    return best
