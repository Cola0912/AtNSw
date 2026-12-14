"""第 3 世代の配信ポケモンを、配信の作り方どおりに組み立てる（実機に触らない）。

2026-12-12 ユーザー「当時の配信限定ポケモンも全部再現して」。質問への答え: 配信の色は「色違いにせず再現（推奨）」
（色違いになれない配信は通常色で配信どおり）、地域は「海外の配信も含める」。

一覧は PKHeX（kwsch/PKHeX master）の EncountersWC3.cs・Distribution3JPN.cs・encounter_pcny.pkl を書き写した物で、
data/events/ に置く（gitignore）:
  wc3_common_jp_eggs.csv  Common 3・Japan 23・Eggs 54
  wc3_international.csv   International 97
  pcjp.csv                ポケモンセンターの配信機（日本）58
  pcny.csv                ポケモンセンター ニューヨーク 50
作り方（PID と個体値）は PKHeX の CommonEvent3 / MystryMew / ChannelJirachi / PCJPFifthAnniversary /
EncounterGift3*.cs と同じ。乱数の始まり（seed）は配信の決まりの範囲から選び、その中で個体値の合計がいちばん高い物にする
（範囲の外は選ばないので、乱数の並びは本物と同じになる）。

タマゴは孵した体にする（ホームはタマゴを受け取らない）。孵した人が親になる（PKHeX SetForceHatchDetails）:
  ルビーだけの配信（R）  … ルビーで孵した体。親はルビーの主人公（RUBY_TRAINER）、出会った場所 32（117 番道路）
  それ以外（FRLG・EFL・Gen3） … この記録（ファイアレッド）で孵した体。出会った場所 146（4 の島）
どちらも出会ったレベル 0・Lv5・なつき度 120・モンスターボール・言語は孵した人の言語（日本語）。

  python frlg_debug_system/tools/installer/dist3.py           # 一覧を出す
"""
import csv
import random
import re
import sys
from functools import lru_cache
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
GAME = HERE.parents[2]
sys.path[:0] = [str(HERE), str(GAME / 'scripts'), str(GAME / 'src')]
import me  # noqa: E402  主人公の名前（手元の data/me.json）
import pokemon as P  # noqa: E402
import shiny_dex as SD  # noqa: E402
import species as SP  # noqa: E402

EV = GAME / 'data' / 'events'
PFR = SD.PFR
M32 = 0xFFFFFFFF

# ルビーで孵したタマゴの親（このファイアレッドとは別の記録。名前は同じで ID は別）
RUBY_TRAINER = dict(name=me.NAME, tid=52417, sid=10386, gender=0)
PLAYER_GENDER = 0      # 主人公は男の子

LANG = {'Japanese': 1, 'English': 2, 'French': 3, 'Italian': 4, 'German': 5, 'Spanish': 7}
VER = {'S': 1, 'R': 2, 'E': 3, 'FR': 4, 'LG': 5}
HATCH_FRLG, HATCH_RSE = 146, 32
EVENT_LOC = 255
RIBBON_NATIONAL = 1 << 24
FATEFUL = 1 << 31
WISH = 273

# 10ANNIV のフランス語・ドイツ語の種族名（イタリア語・スペイン語は英語と同じ）
NAMES_FR = {6: 'DRACAUFEU', 25: 'PIKACHU', 144: 'ARTIKODIN', 243: 'RAIKOU', 244: 'ENTEI', 245: 'SUICUNE',
            249: 'LUGIA', 250: 'HO-OH', 380: 'LATIAS', 381: 'LATIOS'}
NAMES_DE = {6: 'GLURAK', 25: 'PIKACHU', 144: 'ARKTOS', 243: 'RAIKOU', 244: 'ENTEI', 245: 'SUICUNE',
            249: 'LUGIA', 250: 'HO-OH', 380: 'LATIAS', 381: 'LATIOS'}


# ---------------------------------------------------------------- 乱数（numpy でまとめて回す）
def lc(s, n=1):
    for _ in range(n):
        s = (s * 0x41C64E6D + 0x6073) & M32
    return s


def xd(s, n=1):
    for _ in range(n):
        s = (s * 0x000343FD + 0x00269EC3) & M32
    return s


def v_next(s):
    return (s * np.uint32(0x41C64E6D) + np.uint32(0x6073)).astype(np.uint32)


def ivs_of(iv32):
    return [(iv32 >> (5 * i)) & 31 for i in range(6)]       # H A B S C D（低い方から）= [HP, 攻撃, 防御, 素早さ, 特攻, 特防]


def shiny3(idxor, pid):
    return ((pid >> 16) ^ (pid & 0xFFFF) ^ idxor) < 8


# PID の作り方（CommonEvent3 / EncounterGift3.GetMethod2）。どれも (pid, 続きの seed) を返す
def pid_regular(s, idxor):
    s = lc(s); a = s >> 16
    s = lc(s); b = s >> 16
    return (a << 16) | b, s


def pid_regular_antishiny(s, idxor):
    pid, s = pid_regular(s, idxor)
    if shiny3(idxor, pid):
        pid = (pid + 8) & 0xFFFFFFF8
    return pid, s


def pid_antishiny(s, idxor):              # BACD_U_AX
    while True:
        s = lc(s); a = s >> 16
        if a & ~7:
            break
    s = lc(s); b = s >> 16
    return (((a ^ (idxor ^ b)) & 0xFFFF) << 16) | b, s


def pid_force_shiny(s, idxor):
    s = lc(s); x = s >> 16
    s = lc(s)
    s = lc(s); b = s >> 16
    return (x << 16) | (((idxor ^ x) & 0xFFF8) | (b & 7)), s


def pkhex_force_shiny_ok(s0, idxor):
    """PKHeX（MethodFinder.GetBACDMatch）が、この seed の「必ず色違い」の個体を BACD_S と見分けるか。
    PKHeX は色違いの PID に対して、先に「孵した人が違う」型（BACD_EA・BACD_EAX）を疑い、当てはまるとそちらにしてしまう
    （きのみ修正のジグザグマは BACD_S でないと不正）。2026-12-14 PKHeX 本体で確かめて分かった"""
    s1 = lc(s0); x16 = s1 >> 16
    s2 = lc(s1); a16 = s2 >> 16
    s3 = lc(s2); b16 = s3 >> 16
    pid, _ = pid_force_shiny(s0, idxor)
    expect = (a16 << 16) | b16
    if expect == pid:
        return False
    if (pid & 7) == 0 and 0 < ((pid - expect) & 0xFFFFFFFF) < 8:                      # BACD_EA
        return False
    if (a16 & ~7) and (pid & 0xFFFF) == b16:                                          # BACD_EAX
        anti = (((a16 ^ (idxor ^ b16)) & 0xFFFF) << 16) | b16
        if anti >> 19 != pid >> 19:
            return False
    return True


def fixed_gender_ok(kind, s0):
    """親の性別が決まっている配信（RandD3_0・RandD3_1、きのみ修正）は、乱数の 6 回目から出す性別もそれと合う seed だけ
    （EncounterGift3.IsMatchGender: GetGenderBit0(LCRNG.Next6(seed) >> 16)）。2026-12-14 PKHeX 本体で確かめて分かった"""
    if kind not in ('RandD3_0', 'RandD3_1'):
        return True
    return ((lc(s0, 6) >> 16) // 3) & 1 == int(kind[-1])


def pid_method2(s, idxor):
    s = lc(s); a = s >> 16
    s = lc(s); b = s >> 16
    return (b << 16) | a, lc(s)


def ivs_seq(s):
    s = lc(s); r1 = (s >> 16) & 0x7FFF
    s = lc(s); r2 = (s >> 16) & 0x7FFF
    return (r2 << 15) | r1, s


def v_ivsum(s0, skip_pid):
    """seed の配列 → 個体値の合計（PID の呼び出しを skip_pid 回とばしてから C, D）"""
    s = s0
    for _ in range(skip_pid):
        s = v_next(s)
    s = v_next(s); r1 = (s >> 16) & 0x7FFF
    s = v_next(s); r2 = (s >> 16) & 0x7FFF
    iv = (r2.astype(np.uint64) << 15) | r1
    return sum(((iv >> (5 * i)) & 31) for i in range(6))


# ---------------------------------------------------------------- 決まった seed の候補
MYSTRY_MEW = [
    0x0652, 0x0932, 0x0C13, 0x0D43, 0x0EEE, 0x1263, 0x13C9, 0x1614, 0x1C09, 0x1EA5,
    0x20BF, 0x2389, 0x2939, 0x302D, 0x306E, 0x34F3, 0x45F3, 0x46CE, 0x4A0D, 0x4B63,
    0x4C79, 0x508E, 0x50AB, 0x5240, 0x5327, 0x56BA, 0x56CC, 0x5841, 0x5A60, 0x5BC1,
    0x5E2B, 0x5EF3, 0x6065, 0x643F, 0x6457, 0x67A3, 0x6944, 0x6E06, 0x6E62, 0x7667,
    0x77EF, 0x78D2, 0x8655, 0x8A92, 0x8B48, 0x93D0, 0x941D, 0x95A0, 0x967D, 0x9690,
    0x9C37, 0x9C40, 0x9D9C, 0x9DE4, 0x9E86, 0xA153, 0xA443, 0xA8AC, 0xAC08, 0xAFFB,
    0xB1F2, 0xB831, 0xBE96, 0xC2D4, 0xC385, 0xC6CE, 0xC92C, 0xC953, 0xC962, 0xCC43,
    0xCD47, 0xCD96, 0xD1E4, 0xDFED, 0xE62C, 0xE6CC, 0xE90A, 0xE95D, 0xE991, 0xEBB2,
    0xEE7F, 0xEE9F, 0xEFC8, 0xF0E4, 0xFE4E, 0xFE9D]


def mystry_mew_seeds():
    out = []
    for t in MYSTRY_MEW:
        if t == 0x6065:
            out.append(0xE8D1A0BF)           # 配られたのは 2 番目の兄弟だけ
            continue
        s = t
        for _ in range(4):                   # BACD_M は 1〜4 番目の兄弟（5 回ずつ進めた所）
            s = lc(s, 5)
            out.append(s)
    return out


def periodic_weight(rand, mx):
    high = rand >> 16
    first = ((high << 2) & 0xFFFF) + high
    second = ((rand & 0xFFFF) << 1) + (first >> 16)
    second += high + (second >> 16)
    return (mx * (second & 0xFFFF)) >> 16


def pcjp5_match(species, shiny, wish, u16):
    s = lc(u16); r1 = s >> 16
    s = lc(s); r2 = s >> 16
    res = periodic_weight((r1 << 16) | r2, 1000)
    eighth = res // 125
    idx = ((species >> 2) + 1) & 3
    return (eighth >> 1) == idx and bool(eighth & 1) == wish and ((eighth >> 1) == 0 and res % 125 >= 100) == shiny


# ---------------------------------------------------------------- 名前
@lru_cache(None)
def charmap_west():
    m = {}
    for line in (PFR / 'charmap.txt').read_text(encoding='utf-8').splitlines():
        mm = re.match(r"^'(.)'\s*=\s*([0-9A-F]{2})\s*$", line)
        if mm and mm.group(1) not in m:
            m[mm.group(1)] = int(mm.group(2), 16)
    return m


def enc_west(text, size):
    cm = charmap_west()
    b = bytes(cm[c] for c in text)
    assert len(b) <= size, text
    return (b + b'\xff').ljust(size, b'\xff')[:size]


@lru_cache(None)
def charmap_all():
    m = {}
    for line in (PFR / 'charmap.txt').read_text(encoding='utf-8').splitlines():
        mm = re.match(r"^'(.)'\s*=\s*([0-9A-F]{2})\s*$", line)
        if mm:
            m.setdefault(mm.group(1), int(mm.group(2), 16))
    return m


def enc_jp(text, size):
    """日本語版の文字コード。全角の英字は半角と同じ番号（日本語版では全角で表示される）、ー は 0xAE"""
    import gametext as T
    out = bytearray()
    for ch in text:
        h = chr(ord(ch) - 0xFEE0) if 0xFF01 <= ord(ch) <= 0xFF5E else ch
        try:
            out += T.encode(ch, end=False)
        except ValueError:
            out.append(charmap_all()[h])
    b = bytes(out)
    assert len(b) <= size, text
    return (b + b'\xff').ljust(size, b'\xff')[:size]


@lru_cache(None)
def national_to_species():
    names = re.findall(r'^\s*NATIONAL_DEX_([A-Z0-9_]+),', (PFR / 'include/constants/pokedex.h').read_text(encoding='utf-8'), re.M)
    ids = SD.species_ids()
    return {i: f'SPECIES_{n}' for i, n in enumerate(names) if n != 'NONE' and f'SPECIES_{n}' in ids}


@lru_cache(None)
def english_names():
    t = (PFR / 'src/data/text/species_names.h').read_text(encoding='utf-8')
    return dict(re.findall(r'\[(SPECIES_[A-Z0-9_]+)\]\s*=\s*_\("([^"]*)"\)', t))


def nickname(national, sp_name, lang):
    if lang == 1:
        return SD.name_bytes(sp_name).ljust(10, b'\xff')[:10]
    name = {3: NAMES_FR, 5: NAMES_DE}.get(lang, {}).get(national) or english_names()[sp_name]
    return enc_west(name, 10)


def ot_bytes(name, lang):
    return enc_jp(name, 7) if lang == 1 else enc_west(name, 7)


# ---------------------------------------------------------------- 一覧を読む
def load():
    rows = []
    for fn in ('wc3_common_jp_eggs.csv', 'wc3_international.csv'):
        for r in csv.DictReader(open(EV / fn, encoding='utf-8')):
            r.setdefault('section', 'International')
            r['src'] = 'WC3'
            rows.append(r)
    pcny_ot = {'Evolution': 'PCNYb', 'Monster': 'PCNYb', 'Halloween': 'PCNYb', 'EXDragon': 'PCNYb',
               'Dragon': 'PCNYc', 'UnknownSpring': 'PCNYc', 'Colosseum': 'PCNYc', 'Box': 'PCNYc'}
    for r in csv.DictReader(open(EV / 'pcny.csv', encoding='utf-8')):
        rows.append(dict(src='PCNY', section='PCNY ' + r['distribution'], species_number=r['species_number'],
                         level=r['level'], met_level='', version='R', method='BACD_U_AX', shiny='Never', tid='', sid='0',
                         ot_name=pcny_ot.get(r['distribution'], 'PCNYd'), ot_gender='Recipient', language='English',
                         fateful='', is_egg='', moves=r['moves'], flags='', comment=f"PCNY {r['distribution']}"))
    for r in csv.DictReader(open(EV / 'pcjp.csv', encoding='utf-8')):
        rows.append(dict(src='PCJP', section='PCJP ' + r['distribution'], species_number=r['species_number'],
                         level='10', met_level='', version='R', method='BACD_R_A', shiny='Never', tid=r['tid'], sid='0',
                         ot_name='', ot_gender='S7', language='Japanese', fateful='', is_egg='', moves='',
                         flags='', comment=f"PCJP {r['distribution']}"))
    return rows


# ---------------------------------------------------------------- 1 匹を作る
def gender_bit(kind, s0):
    """親の性別（CommonEvent3.GetGenderBit*）。s0 は PID を作り始める前の seed。E は 5 回目、F は 6 回目の呼び出し"""
    e = lc(s0, 5) >> 16
    f = lc(s0, 6) >> 16
    return {'Only0': 0, 'Only1': 1, 'RandD3_0': 0, 'RandD3_1': 1, 'RandD3': (e // 3) & 1, 'RandS3': (e >> 3) & 1,
            'RandS7': ((e >> 7) & 1) ^ 1, 'S7': ((e >> 7) & 1) ^ 1, 'RandSG15': (f >> 15) & 1}.get(kind, PLAYER_GENDER)


def best_seed(cands, skip, pick=None, rnd=None, top=12):
    """候補の中で個体値の合計が高い方から top 個を取り、その中から 1 つ選ぶ（全部同じ PID にならないように）"""
    arr = np.array(cands, dtype=np.uint32)
    tot = v_ivsum(arr, skip)
    order = np.argsort(-tot.astype(np.int64), kind="stable")
    good = []
    for i in order:
        s = int(arr[i])
        if pick is None or pick(s):
            good.append(s)
            if len(good) >= top:
                break
    if not good:
        raise RuntimeError('合う seed が無い')
    return rnd.choice(good) if rnd else good[0]


def build_one(r, tid, sid, ot_name, rnd, force_seed=None, want_shiny=False):
    national = int(r['species_number'])
    sp_name = national_to_species()[national]
    sp = SD.species_ids()[sp_name]
    base = SP.base(sp)
    level = int(r['level'])
    method, shiny = r['method'], r['shiny']
    egg = r['is_egg'] == 'true'
    moves_csv = [int(x) for x in r['moves'].split(';')] if r['moves'] else None
    ver = r['version']

    # 親と産地
    if egg:
        hatcher = RUBY_TRAINER if ver == 'R' else dict(name=None, tid=tid, sid=sid, gender=PLAYER_GENDER)
        game = VER['R'] if ver == 'R' else VER['FR']
        o_tid, o_sid = hatcher['tid'], hatcher['sid']
        lang = 1
    else:
        game = VER['R'] if ver in ('R', 'RS', 'Gen3') else VER[ver]
        o_tid = int(r['tid']) if r['tid'] else rnd.randrange(1, 3000)       # PCNY の ID は 1〜2999
        o_sid = int(r['sid'] or 0)
        lang = LANG.get(r['language'], 2)        # 指定なし（Aura・CHANNEL）は日本語以外 → 英語（GetSafeLanguageNotEgg）
    idxor = o_tid ^ o_sid

    # seed の範囲と PID の作り方
    if method == 'Channel':
        s0, pid, iv32, extra = channel(rnd, want_shiny)
        o_sid, game = extra['sid'], extra['version']
        otg, held = extra['otg'], extra['held']
    else:
        held = 0
        wish = moves_csv is not None and WISH in moves_csv
        if method in ('BACD_R', 'BACD_R_A'):
            cands = range(0x10000)
        elif method == 'BACD_RBCD':
            cands = range(214)
        elif method == 'BACD_M':
            cands = mystry_mew_seeds()
        elif method == 'BACD_TA' and national == 385:
            cands = [lc(u, 2) for u in range(0x10000)]
        elif method in ('BACD_TA', 'BACD_TS'):
            cands = [lc(u, 2) for u in range(0x10000) if pcjp5_match(national, method == 'BACD_TS', wish, u)]
        else:                                   # BACD_U・BACD_U_AX・Method_2 は 32 ビットの全部から（ためしに 20 万個）
            cands = [rnd.getrandbits(32) for _ in range(200000)]
        if shiny == 'Never' and method == 'BACD_U_AX':
            gen = pid_antishiny
        elif shiny == 'Never':
            gen = pid_regular_antishiny
        elif shiny == 'Always':
            gen = pid_force_shiny
        elif method == 'Method_2':
            gen = pid_method2
        else:
            gen = pid_regular
        # 個体値の前に使う呼び出しの数（ふつう 2、色違いにする作り方は 3、Method_2 は 1 回とばす）
        skip = 3 if gen in (pid_force_shiny, pid_method2) else 2

        def ok_seed(s):
            if want_shiny and not shiny3(idxor, gen(s, idxor)[0]):
                return False
            if gen is pid_force_shiny and not pkhex_force_shiny_ok(s, idxor):
                return False
            if not fixed_gender_ok(r['ot_gender'], s):
                return False
            if gen is pid_antishiny:
                p, s2 = gen(s, idxor)
                return (s2 == lc(s, 2))         # 最初の 1 回で決まった物だけ（個体値の位置がずれない）
            return True
        s0 = force_seed if force_seed is not None else best_seed(list(cands), skip, ok_seed, rnd)
        pid, s = gen(s0, idxor)
        iv32, s = ivs_seq(s)
        otg = gender_bit(r['ot_gender'], s0)

    if egg:
        otg = hatcher['gender']
    nature_ok = True
    ivs = ivs_of(iv32)
    # 技
    if moves_csv:
        mv_ids = [m for m in moves_csv]
    else:                                        # PCJP: ルビーの Lv10 までに覚える最後の 4 つ
        names = SD.wild_moves(sp_name, level)
        mv_ids = [SD.move_ids()[n] for n in names]
    mv_ids = (mv_ids + [0] * 4)[:4]
    inv = {v: k for k, v in SD.move_ids().items()}
    pp = [SD.move_pp()[inv[m]] if m else 0 for m in mv_ids]

    if egg:
        ot = SD.jp_ot(enc_jp(RUBY_TRAINER['name'], 7) if ver == 'R' else ot_name)     # 孵した人の記録の名前（名前・FF・00）
        met_loc, met_lv, lvl, friend = (HATCH_RSE if ver == 'R' else HATCH_FRLG), 0, 5, 120
    else:
        ot = ot_bytes(r['ot_name'] or PCJP_NAMES[rnd.randrange(5 if r['section'] == 'PCJP Sixth' else 6)], lang)
        met_loc, lvl, friend = EVENT_LOC, level, base['friendship']
        met_lv = int(r['met_level']) if r['met_level'] != '' else level
    ribbons = (FATEFUL if r['fateful'] == 'true' else 0) | (RIBBON_NATIONAL if 'RibbonNational' in r['flags'] else 0)
    origins = (met_lv & 0x7F) | (game << 7) | (SD.POKE_BALL << 11) | (otg << 15)
    ability = (pid & 1) if base['abilities'][1] else 0
    d = dict(pid=pid, otid=(o_sid << 16) | o_tid, species=sp, held_item=held, exp=P.exp_for(lvl, base['curve']),
             friendship=friend, moves=mv_ids, pp=pp, ivs=ivs, met_location=met_loc, origins=origins, ability=ability,
             nickname=nickname(national, sp_name, lang), ot_name=ot, language=lang, flags=2, ribbons=ribbons)
    raw = P.encode(d)
    info = dict(section=r['section'], comment=r['comment'], national=national, species=sp_name, species_id=sp,
                level=lvl, pid=pid, ivs=ivs, seed=s0, ot_gender=otg, tid=o_tid, sid=o_sid, game=game, lang=lang,
                egg=egg, method=method, shiny=P.is_shiny(pid, o_tid, o_sid), moves=mv_ids, met_location=met_loc,
                ot=r['ot_name'], fateful=bool(ribbons & FATEFUL), held=held, row=r)
    return raw, info


PCJP_NAMES = ['トウキョー', 'ヨコハマ', 'ナゴヤ', 'オーサカ', 'フクオカ', 'サッポロ']


def channel(rnd, want_shiny=False):
    """ポケモンチャンネルのジラーチ（ChannelJirachi.SkipToPIDIV / SetValuesFromSeedChannel）。個体値の良い物を 2 万個から
    （want_shiny なら色違いになる物だけを、色違いが 24 匹見つかるまで探してその中から）"""
    best = None
    found = 0
    while (found < 24) if want_shiny else (found < 20000):
        s = rnd.getrandbits(32)
        seen = 0
        while True:                       # SkipMenuPattern
            s = xd(s)
            seen |= 1 << (s >> 30)
            if seen >= 0b1110:
                break
        s = xd(s, 4)                      # SkipAccept
        s = xd(s); r = s >> 16
        if r <= 0x4000:
            s = xd(s)
        else:
            s = xd(s); r = s >> 16
            s = xd(s) if r <= 0x547A else xd(s, 2)
        s0 = s
        s = xd(s); sid = s >> 16
        s = xd(s); p1 = s >> 16
        s = xd(s); p2 = s >> 16
        pid = (p1 << 16) | p2
        if (0 if p2 > 7 else 1) != (p1 ^ sid ^ 40122):
            pid ^= 0x80000000
        s = xd(s); held = (s >> 16 >> 15) + 169      # 0: ヤタピのみ 1: カムラのみ
        s = xd(s); version = VER['S'] + ((s >> 16) >> 15)
        s = xd(s); otg = (s >> 16) >> 15
        iv = 0
        for i in range(6):
            s = xd(s)
            iv |= (s >> 27) << (5 * i)
        if want_shiny and ((pid >> 16) ^ (pid & 0xFFFF) ^ sid ^ 40122) >= 8:
            continue
        found += 1
        tot = sum(ivs_of(iv))
        if best is None or tot > best[0]:
            best = (tot, s0, pid, iv, dict(sid=sid, version=version, otg=otg, held=held))
    return best[1:]


def build_all(tid, sid, ot_name, seed=0x20261213):
    rnd = random.Random(seed)
    return [build_one(r, tid, sid, ot_name, rnd) for r in load()]


def wishmkr_shiny_seeds():
    """WISHMKR（コロシアムのおまけディスク）のジラーチが色違いになる seed（16 ビットの全部を調べる）。
    親 ID 20043/0 なので 9 通りしかない（ネットの情報と同じ数。PID C90E8744 しんちょう、7B053548 ようき などが一致）"""
    out = []
    for u in range(0x10000):
        p, _ = pid_regular(u, 20043)
        if shiny3(20043, p):
            out.append(u)
    return out


def build_shiny_events(tid, sid, ot_name, seed=0x20261214):
    """乱数で色違いになる配信（2026-12-14 ユーザー「乱数によって出る色違いの個体…その出る分を全部欲しい」）
      WISHMKR ジラーチ … 色違いになる 9 通りを全部
      チャンネルのジラーチ … seed が 32 ビットで色違いの組み合わせは数えきれないので、色違いの中で個体値の良い 1 匹"""
    rnd = random.Random(seed)
    rows = load()
    wish = next(r for r in rows if r['ot_name'] == 'WISHMKR')
    chan = next(r for r in rows if r['method'] == 'Channel')
    res = [build_one(wish, tid, sid, ot_name, rnd, force_seed=u) for u in wishmkr_shiny_seeds()]
    res.append(build_one(chan, tid, sid, ot_name, rnd, want_shiny=True))
    for raw, i in res:
        assert i['shiny'], i
    return res


FIRST = 178        # 1 回目（2026-12-13）に入れる数。箱 5〜11 の 210 枠から、アンノーン・伝説の 32 匹を引いた残り


def build_batch(name, tid, sid, ot_name):
    res = build_all(tid, sid, ot_name)
    return res[:FIRST] if name == 'dist1' else res[FIRST:]


def main():
    import gametext as T
    shiny = '--shiny' in sys.argv
    res = (build_shiny_events if shiny else build_all)(36768, 59891, T.encode(me.NAME, end=False))
    for raw, i in res:
        print(f"{i['section']:18s} {i['national']:3d} {SD.jp_name(i['species']):6s} Lv{i['level']:3d} "
              f"{'タマゴ→孵化 ' if i['egg'] else ''}{i['method']:9s} 親 {i['ot'] or '(孵した人)'} {i['tid']:05d}/{i['sid']:05d} "
              f"言語 {i['lang']} 個体値 {i['ivs']} 計 {sum(i['ivs'])} 色違い {i['shiny']}  {i['comment']}")
    print(len(res), '匹')


if __name__ == '__main__':
    main()
