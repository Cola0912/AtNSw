"""第 3 世代の希少ポケモンの色違いを、当時の作り方どおりに組み立てる（実機に触らない）。

2026-12-14 ユーザー「先にポケモンの生成を進めて」（調査リスト RARE_POKEMON_GEN3.md の続き）。
「ジグザグマとピチューは５通りくらいでいいや。そんなに数要らない」→ きのみ修正のジグザグマ・5周年のピチュー（必ず色違い）は 5 匹ずつ。

作り方は PKHeX（external/ref/PKHeX、kwsch/PKHeX 86d58ed）の次の物と同じにした:
  配信のタマゴ       EncounterGift3（dist3.build_one に色違いだけを選ぶ want_shiny を足した）
  GBA の固定シンボル  Method 1（EncounterStatic3）。PID の下→上、続けて個体値 2 回
  コロシアムのダーク  MethodCXD.SetRandom（fakePID×2・個体値×2・特性・PID×2、PID は 1 つずつずらして使い回す）
                      チームの決まりは LockFinder / TeamLockResult をそのまま移した（lock_ok）
  カードe＋          EncounterShadow3Colo.SetPINGA_EReader（性格・性別固定、個体値 0、自分自身も決まりに入る）
  XD のイーブイ      MethodCXD.SetStarterRandom（ID・裏 ID も同じ乱数から。日本語版は名前入力画面の確かめ）
  XD の御三家        MethodCXD.SetRandom（決まりなし）。親は XD のイーブイと同じ人
チームの決まりの表は PKHeX のソースから読む（Encounters3Colo.cs・Encounters3ColoShadow.cs・Encounters3ColoTeams.cs）。

親（このファイアレッドとは別の記録。名前は同じ（主人公の名前）、ID は別）:
  ルビー  dist3.RUBY_TRAINER（今までと同じ）
  エメラルド・コロシアム … 下の EMERALD_TRAINER・COLO_TRAINER（作り話の ID）
  XD      … イーブイの乱数から決まる

  python frlg_debug_system/tools/installer/rare3.py            # 一覧を出す
  python frlg_debug_system/tools/installer/rare3.py --save     # data/rare3/ に .pk3 と一覧を書く
"""
import json
import random
import re
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import me  # noqa: E402  主人公の名前（手元の data/me.json）
import dist3 as D  # noqa: E402
from dist3 import P, SD, SP  # noqa: E402

GAME = D.GAME
PKHEX = GAME.parents[1] / 'external' / 'ref' / 'PKHeX' / 'PKHeX.Core' / 'Legality' / 'Encounters' / 'Data' / 'Gen3'
M32 = 0xFFFFFFFF
CXD = 15                     # 出身のゲーム（コロシアム・XD）
COLO_TRAINER = dict(name=me.NAME, tid=40917, sid=23188, gender=0)
EMERALD_TRAINER = dict(name=me.NAME, tid=8125, sid=61733, gender=0)
NOT_FORCED = 0xFFFFFFFF

# ---------------------------------------------------------------- XDRNG
XM, XA = 0x000343FD, 0x00269EC3
XRM, XRA = 0xB9B33155, 0xA170F641


def xnext(s, n=1):
    for _ in range(n):
        s = (s * XM + XA) & M32
    return s


def xprev(s, n=1):
    for _ in range(n):
        s = (s * XRM + XRA) & M32
    return s


def jump(mult, add, n):
    """n 回分をまとめた (掛ける数, 足す数)"""
    m, a = 1, 0
    for _ in range(n):
        m, a = (m * mult) & M32, (a * mult + add) & M32
    return m, a


J_PREV1000 = jump(XRM, XRA, 1000)


def xprev1000(s):
    return (s * J_PREV1000[0] + J_PREV1000[1]) & M32


def v_x(s, n=1):
    for _ in range(n):
        s = (s * np.uint32(XM) + np.uint32(XA)).astype(np.uint32)
    return s


def iv15(s):
    return (s >> 16) & 0x7FFF


def ivs_cxd(iv1, iv2):
    return [iv1 & 31, (iv1 >> 5) & 31, (iv1 >> 10) & 31, iv2 & 31, (iv2 >> 5) & 31, (iv2 >> 10) & 31]


# ---------------------------------------------------------------- チームの決まり（PKHeX Encounters3ColoShadow.cs）
class NPCLock:
    def __init__(self, species, nature=None, gender=None, ratio=None, shadow=False, seen=False):
        self.species = species
        self.nature, self.gender, self.ratio = nature or 0, gender, ratio
        self.state = (2 if seen else 1) if shadow else 0

    frames = property(lambda self: 5 if self.state > 1 else 7)
    shadow = property(lambda self: self.state != 0)

    def matches(self, pid):
        if self.shadow and self.nature == 0:
            return True
        if self.gender != 2 and self.gender != (1 if (pid & 0xFF) < self.ratio else 0):
            return False
        return self.nature == pid % 25


def load_locks():
    t = (PKHEX / 'Encounters3ColoShadow.cs').read_text(encoding='utf-8')
    locks = {}
    for name, body in re.findall(r'TeamLock (\w+) = new\(\s*\d+,[^\[]*\[(.*?)\]\);', t, re.S):
        L = []
        for args in re.findall(r'new NPCLock\(([^)]*)\)', body):
            a = [x.strip() for x in args.split(',')]
            if len(a) == 4:
                L.append(NPCLock(int(a[0]), int(a[1]), int(a[2]), int(a[3])))
            else:
                L.append(NPCLock(int(a[0]), shadow=True, seen=(len(a) > 1 and a[1] == 'true')))
        locks[name] = L
    teams = {}
    t2 = (PKHEX / 'Encounters3ColoTeams.cs').read_text(encoding='utf-8')
    for name, body in re.findall(r'TeamLock\[\] (\w+) = \[(.*?)\];', t2):
        teams[name] = [locks[x.strip()] for x in body.split(',') if x.strip()]
    return teams


def load_colo():
    t = (PKHEX / 'Encounters3Colo.cs').read_text(encoding='utf-8')
    out = {}
    for sec in ('Shadow', 'EReader'):
        body = t.split(f'EncounterShadow3Colo[] {sec} =')[1].split('];')[0]
        out[sec] = [dict(index=int(i), team=team, species=int(sp), level=int(lv), moves=[int(x) for x in mv.split(',')],
                         location=int(loc), comment=c.strip())
                    for i, team, sp, lv, mv, loc, c in re.findall(
                        r'new\((\d+), \d+, (\w+)\)\s*\{ Species = (\d+), Level = (\d+), Moves = new\(([\d, ]+)\), Location = (\d+) \}, //(.*)', body)]
    return out


class Cache:
    def __init__(self, origin):
        self.seeds = [origin]

    def __getitem__(self, i):
        while i >= len(self.seeds):
            self.seeds.append(xprev(self.seeds[-1]))
        return self.seeds[i] >> 16


class TeamLockResult:
    """PKHeX TeamLockResult の書き写し（TSV は コロシアムなので NOT_FORCED）"""

    def __init__(self, locks, origin, tsv=NOT_FORCED):
        self.spec = locks
        self.locks = list(locks)            # C# の Stack: 最後の物から取り出す
        self.team = []
        self.cache = Cache(xprev(origin, 2))
        self.tsv = tsv
        self.rcsv = NOT_FORCED
        self.valid = self.find(0, None)

    def find(self, frame, prior):
        if not self.locks:
            return self.verify(frame)
        cur = self.locks.pop()
        for sf in (self.single(frame, cur) if not (prior is not None and not prior.shadow) else self.all(frame, cur, prior)):
            self.team.append(sf)
            if self.find(sf[1], cur):
                return True
            self.team.pop()
        self.locks.append(cur)
        return False

    def single(self, ctr, cur):
        C = self.cache
        pid = (C[ctr + 1] << 16) | C[ctr]
        if cur.matches(pid):
            yield (pid, ctr + cur.frames)
        else:
            return
        forced = False
        start = 2
        while True:
            upper, lower = C[start + 1], C[start]
            sv = (upper ^ lower) >> 3
            if sv == self.tsv:
                pass
            elif self.rcsv != NOT_FORCED:
                if sv == self.rcsv:
                    self.rcsv = sv
                    forced = True
                    continue
                if forced:
                    self.rcsv = NOT_FORCED
                return
            yield (pid, start + cur.frames)
            start += 2

    def all(self, ctr, cur, prior):
        C = self.cache
        start = ctr
        forced = False
        while True:
            p7 = ctr - 7
            if p7 > start:
                upper, lower = C[p7 + 1], C[p7]
                cid = (upper << 16) | lower
                sv = (upper ^ lower) >> 3
                if sv == self.tsv:
                    pass
                elif prior.matches(cid):
                    if self.rcsv != NOT_FORCED:
                        if sv != self.rcsv:
                            if forced:
                                self.rcsv = NOT_FORCED
                            return
                    else:
                        self.rcsv = sv
                        forced = True
            pid = (C[ctr + 1] << 16) | C[ctr]
            if cur.matches(pid):
                yield (pid, ctr + cur.frames)
            ctr += 2

    def verify(self, ctr):
        C = self.cache
        cpusv = (C[ctr + 1] ^ C[ctr]) >> 3
        if self.rcsv != NOT_FORCED and self.rcsv != cpusv:
            return False
        pos = len(self.team) - 1
        for pid, _ in reversed(self.team):           # C# の Stack は新しい物から数える
            psv = ((pid & 0xFFFF) ^ (pid >> 16)) >> 3
            if psv == cpusv:
                if not self.spec[pos].shadow:
                    return False
                if self.tsv != NOT_FORCED:
                    return False
            pos -= 1
        return True


def lock_ok(teams, origin):
    if not teams:
        return True
    return any(TeamLockResult(t, origin).valid for t in teams)


# ---------------------------------------------------------------- 色違いになる PID の候補（numpy で一気に）
def shiny_states(idxor, his, gen_lo):
    """PID の上 16 ビット his のそれぞれについて、次の呼び出しの上 16 ビット（=PID の下）が色違いになる状態を全部返す。
    gen_lo(s) は状態 s の次の状態"""
    low = np.arange(0x10000, dtype=np.uint32)
    out = []
    for a in his:
        s = (np.uint32(a) << np.uint32(16)) | low
        b = gen_lo(s) >> np.uint32(16)
        ok = ((np.uint32(a) ^ b ^ np.uint32(idxor)) < 8)
        out.extend(int(x) for x in s[ok])
    return out


# ---------------------------------------------------------------- 1 匹を組み立てる
def species_of(national):
    sp_name = D.national_to_species()[national]
    return sp_name, SD.species_ids()[sp_name]


def ot_jp(name):
    """日本語版の記録の親の名前（7 バイト）。セーブの名前の欄をそのまま写すので、名前・FF（6 バイト目まで）・00 になる
    （PKHeX MiscVerifierG3.VerifyTrashJPN「Byte 7 & 8 are always zero」。2026-12-14 PKHeX 本体で確かめて分かった）"""
    return SD.jp_ot(D.enc_jp(name, 7))


def make(national, level, trainer, game, met_loc, met_lv, pid, ivs, ability_bit, moves, fateful=False, national_ribbon=False,
         lang=1, how='', extra=None):
    sp_name, sp = species_of(national)
    base = SP.base(sp)
    if not moves:
        moves = [SD.move_ids()[n] for n in SD.wild_moves(sp_name, level)]
    moves = (list(moves) + [0] * 4)[:4]
    inv = {v: k for k, v in SD.move_ids().items()}
    pp = [SD.move_pp()[inv[m]] if m else 0 for m in moves]
    ability = ability_bit if base['abilities'][1] else 0
    origins = (met_lv & 0x7F) | (game << 7) | (SD.POKE_BALL << 11) | (trainer['gender'] << 15)
    ribbons = (D.FATEFUL if fateful else 0) | (D.RIBBON_NATIONAL if national_ribbon else 0)
    d = dict(pid=pid, otid=(trainer['sid'] << 16) | trainer['tid'], species=sp, held_item=0, exp=P.exp_for(level, base['curve']),
             friendship=base['friendship'], moves=moves, pp=pp, ivs=list(ivs), met_location=met_loc, origins=origins,
             ability=ability, nickname=D.nickname(national, sp_name, lang), ot_name=ot_jp(trainer['name']),
             language=lang, flags=2, ribbons=ribbons)
    raw = P.encode(d)
    info = dict(section=how, national=national, species=sp_name, level=level, pid=pid, ivs=list(ivs), tid=trainer['tid'],
                sid=trainer['sid'], game=game, met_location=met_loc, moves=moves, fateful=fateful,
                shiny=P.is_shiny(pid, trainer['tid'], trainer['sid']), **(extra or {}))
    return raw, info


def pick_best(cands):
    """(個体値の合計, …) の並びから合計がいちばん高い物"""
    return max(cands, key=lambda c: c[0])


# ---- GBA の固定シンボル（Method 1）
def static_method1(national, level, trainer, game, met_loc, fateful, rnd, n_hi=600):
    idxor = trainer['tid'] ^ trainer['sid']
    best = None
    # 1 回目の呼び出しの状態 s1（上 16 = PID の下）。2 回目 s2 の上 16 = PID の上
    for s1 in shiny_states(idxor, [rnd.getrandbits(16) for _ in range(n_hi)], D.v_next):
        s2 = D.lc(s1)
        pid = ((s2 >> 16) << 16) | (s1 >> 16)
        iv32, _ = D.ivs_seq(s2)
        ivs = D.ivs_of(iv32)
        c = (sum(ivs), pid, ivs, (s1 * 0xEEB9EB65 + 0x0A3561A1) & M32)      # 1 回前の状態 = 始まりの seed
        if best is None or c[0] > best[0]:
            best = c
    tot, pid, ivs, seed = best
    s1 = D.lc(seed); s2 = D.lc(s1)                     # 確かめ: 始まりから Method 1 で作り直して同じになるか
    assert ((s2 >> 16) << 16 | (s1 >> 16)) == pid and D.ivs_of(D.ivs_seq(s2)[0]) == ivs
    return make(national, level, trainer, game, met_loc, level, pid, ivs, pid & 1, None, fateful=fateful,
                how='固定シンボル（Method 1）', extra=dict(seed=seed, method='Method_1'))


# ---- コロシアムのダーク
USED_CXD = set()


def colo_shadow(enc, teams, trainer, rnd, n_hi=400):
    idxor = trainer['tid'] ^ trainer['sid']
    team = teams[enc['team']]
    cands = []
    # s4 = PID の 1 回目（上 16 = PID の上）、次の状態 s5 の上 16 = PID の下
    for s4 in shiny_states(idxor, [rnd.getrandbits(16) for _ in range(n_hi)], lambda s: v_x(s)):
        origin = xprev(s4, 4)
        s1 = xnext(origin); s2 = xnext(s1); s3 = xnext(s2)
        ivs = ivs_cxd(iv15(s1), iv15(s2))
        cands.append((sum(ivs), s4, origin, ivs, (s3 >> 16) & 1))
    cands.sort(key=lambda c: -c[0])
    for tot, s4, origin, ivs, abit in cands:
        if s4 in USED_CXD or not lock_ok(team, origin):
            continue
        USED_CXD.add(s4)
        pid = ((s4 >> 16) << 16) | (xnext(s4) >> 16)
        return make(enc['species'], enc['level'], trainer, CXD, enc['location'], enc['level'], pid, ivs, abit, enc['moves'],
                    national_ribbon=True, how='コロシアムのダーク（CXD）',
                    extra=dict(seed=origin, method='CXD', lock=enc['team'], where=enc['comment']))
    raise RuntimeError(f"合う seed が無い: {enc}")


def colo_ereader(enc, teams, trainer, rnd, n_hi=3000):
    idxor = trainer['tid'] ^ trainer['sid']
    team = teams[enc['team']]
    last = team[0][-1]
    for d in shiny_states(idxor, [rnd.getrandbits(16) for _ in range(n_hi)], lambda s: v_x(s)):
        pid = ((d >> 16) << 16) | (xnext(d) >> 16)
        if not last.matches(pid):
            continue
        seed = xnext(d, 3)
        if not lock_ok(team, seed):
            continue
        return make(enc['species'], enc['level'], trainer, CXD, enc['location'], enc['level'], pid, [0] * 6, 0, enc['moves'],
                    national_ribbon=True, how='カードe＋（日本版コロシアム）', extra=dict(seed=seed, method='None（EReader）',
                                                                              lock=enc['team'], where=enc['comment']))
    raise RuntimeError(f"合う seed が無い: {enc}")


# ---- XD
def name_screen_ok(seed):
    """MethodCXD.IsValidNameScreenEndSeed の書き写し"""
    T = 0x1999

    def prev16(s):
        s = xprev(s)
        return s, s >> 16
    p1 = (seed >> 16) > T
    seed, v = prev16(seed); p2 = v > T
    seed, v = prev16(seed); p3 = v > T
    seed, v = prev16(seed); p4 = v > T
    if p1 and p2 and p3 and p4:
        return True
    conds = [True, p1, p1 and p2, p1 and p2 and p3]
    for c in conds:
        seed, v = prev16(seed)
        if v <= T and c and name_screen_ok(xprev(seed)):
            return True
    return False


def xd_eevee(rnd, batch=1 << 20):
    best = None
    while best is None:
        st = np.array([rnd.getrandbits(32) for _ in range(batch)], dtype=np.uint32)
        s1 = v_x(st); s2 = v_x(s1)
        tid, sid = s1 >> np.uint32(16), s2 >> np.uint32(16)
        s9 = v_x(s2, 7); s8 = v_x(s2, 6)
        p1, p2 = s8 >> np.uint32(16), s9 >> np.uint32(16)
        ok = (tid ^ sid ^ p1 ^ p2) < 8
        for start in st[ok]:
            start = int(start)
            if not name_screen_ok(xprev1000(start)):
                continue
            s = xnext(start, 2 + 2)
            a = xnext(s); b = xnext(a)
            ivs = ivs_cxd(iv15(a), iv15(b))
            c = (sum(ivs), start, ivs)
            if best is None or c[0] > best[0]:
                best = c
    tot, start, ivs = best
    tid, sid = xnext(start) >> 16, xnext(start, 2) >> 16
    pid = ((xnext(start, 8) >> 16) << 16) | (xnext(start, 9) >> 16)
    trainer = dict(name=me.NAME, tid=tid, sid=sid, gender=0)
    raw, info = make(133, 10, trainer, CXD, 0, 10, pid, ivs, 0, [33, 39, 44, 28], fateful=True, how='XD のイーブイ',
                     extra=dict(seed=start, method='CXD（XD 最初のイーブイ）'))
    return raw, info, trainer


def xd_gift(national, level, moves, location, trainer, rnd, n_hi=400):
    idxor = trainer['tid'] ^ trainer['sid']
    best = None
    for s4 in shiny_states(idxor, [rnd.getrandbits(16) for _ in range(n_hi)], lambda s: v_x(s)):
        origin = xprev(s4, 4)
        s1 = xnext(origin); s2 = xnext(s1); s3 = xnext(s2)
        ivs = ivs_cxd(iv15(s1), iv15(s2))
        c = (sum(ivs), s4, origin, ivs, (s3 >> 16) & 1)
        if best is None or c[0] > best[0]:
            best = c
    tot, s4, origin, ivs, abit = best
    pid = ((s4 >> 16) << 16) | (xnext(s4) >> 16)
    return make(national, level, trainer, CXD, location, level, pid, ivs, abit, moves, fateful=True, how='XD の贈り物',
                extra=dict(seed=origin, method='CXD'))


# ---------------------------------------------------------------- 配信の物（dist3 に任せる）
def dist_variants(rows, n, used, tid, sid, ot, rnd):
    """必ず色違いになる配信（きのみ修正・5 周年 TS）から、dist3 で使った seed を除いて個体値の良い順に n 匹"""
    cands = []
    for r in rows:
        if r['method'] == 'BACD_RBCD':
            seeds = range(214)
        else:
            wish = D.WISH in [int(x) for x in r['moves'].split(';')]
            seeds = [D.lc(u, 2) for u in range(0x10000) if D.pcjp5_match(int(r['species_number']), True, wish, u)]
        idxor = int(r['tid'] or 0) ^ int(r['sid'] or 0) if r['method'] == 'BACD_RBCD' else D.RUBY_TRAINER['tid'] ^ D.RUBY_TRAINER['sid']
        for s in seeds:
            if not D.pkhex_force_shiny_ok(s, idxor) or not D.fixed_gender_ok(r['ot_gender'], s):
                continue
            if (r['comment'], s) in used:     # dist3 で入れた物と同じ個体は作らない
                continue
            iv32, _ = D.ivs_seq(D.lc(s, 3))
            cands.append((sum(D.ivs_of(iv32)), s, r))
    cands.sort(key=lambda c: -c[0])
    out, per, seen = [], {}, set()
    cap = -(-n // len(rows))                      # 1 つの配信から何匹まで（種類を散らす）
    for tot, s, r in cands:
        key = (r['section'], r['comment'])
        if per.get(key, 0) >= cap or s in seen:   # 同じ seed は 1 回だけ（親が違っても個体値が同じになるので）
            continue
        per[key] = per.get(key, 0) + 1
        seen.add(s)
        out.append(D.build_one(r, tid, sid, ot, rnd, force_seed=s))
        if len(out) >= n:
            break
    return out


def build(tid=36768, sid=59891, seed=0x20261214):
    import gametext as T
    ot = T.encode(me.NAME, end=False)
    rnd = random.Random(seed)
    res, skipped = [], []
    rows = D.load()
    used = {(i['comment'], i['seed']) for _, i in D.build_all(tid, sid, ot)}

    # 1. 配信のタマゴ（色違いになれる物を 1 種類 1 匹）
    for r in rows:
        if r['is_egg'] == 'true' and (r['shiny'] or 'Random') == 'Random':
            try:
                res.append(D.build_one(r, tid, sid, ot, rnd, want_shiny=True))
            except RuntimeError:
                skipped.append(f"{r['comment']}（{r['method']}）: この親で色違いになる seed が無い")
    # 2. 必ず色違いの配信は 5 匹ずつ
    res += dist_variants([r for r in rows if r['method'] == 'BACD_RBCD'], 5, used, tid, sid, ot, rnd)
    res += dist_variants([r for r in rows if r['method'] == 'BACD_TS'], 5, used, tid, sid, ot, rnd)
    # 3. GBA の固定シンボル（FR で出会えない物。デオキシス・ルギア・ホウオウは実機で乱数調整して捕まえる予定なので作らない）
    res.append(static_method1(380, 50, D.RUBY_TRAINER, D.VER['R'], 73, False, rnd))          # ラティアス（ルビー、みなみのことう）
    res.append(static_method1(381, 50, EMERALD_TRAINER, D.VER['E'], 73, True, rnd))          # ラティオス（エメラルド、みなみのことう）
    res.append(static_method1(151, 30, EMERALD_TRAINER, D.VER['E'], 201, True, rnd))         # ミュウ（エメラルド、さいはてのことう）
    # 4. コロシアム
    teams = load_locks()
    colo = load_colo()
    seen = set()
    for enc in colo['Shadow']:
        if enc['species'] in seen:
            continue
        seen.add(enc['species'])
        res.append(colo_shadow(enc, teams, COLO_TRAINER, rnd))
    for enc in colo['EReader']:
        res.append(colo_ereader(enc, teams, COLO_TRAINER, rnd))
    # 5. XD（イーブイと御三家）
    raw, info, xdt = xd_eevee(rnd)
    res.append((raw, info))
    for nat, mv in ((152, [246, 33, 45, 338]), (155, [179, 33, 43, 307]), (158, [242, 10, 43, 308])):
        res.append(xd_gift(nat, 5, mv, 16, xdt, rnd))
    for raw, i in res:
        assert i['shiny'], i
    return res, skipped


def main():
    res, skipped = build()
    for raw, i in res:
        print(f"{i['section'][:16]:16s} {i['national']:3d} {SD.jp_name(i['species']):6s} Lv{i['level']:3d} 親 {i['tid']:05d}/{i['sid']:05d} "
              f"PID {i['pid']:08X} 性格 {i['pid'] % 25:2d} 個体値 {i['ivs']} 計 {sum(i['ivs'])} {i.get('comment') or i.get('where') or ''}")
    print(len(res), '匹')
    for s in skipped:
        print('作れない:', s)
    if '--save' in sys.argv:
        out = GAME / 'data' / 'rare3'
        out.mkdir(parents=True, exist_ok=True)
        lst = []
        for k, (raw, i) in enumerate(res):
            (out / f"{k:03d}_{i['national']:03d}.pk3").write_bytes(raw)
            lst.append({kk: (vv if kk != 'row' else None) for kk, vv in i.items()})
        (out / 'list.json').write_text(json.dumps(dict(pokemon=lst, skipped=skipped), ensure_ascii=False, indent=1, default=str),
                                       encoding='utf-8')
        print('書いた:', out)


if __name__ == '__main__':
    main()
