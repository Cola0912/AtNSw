"""カントー 151 匹の色違いを「正規に手に入れた体」で組み立てる（手元の計算だけ。実機には触らない）。

  python frlg_debug_system/tools/installer/shiny_dex.py            # 一覧を出す
  python frlg_debug_system/tools/installer/shiny_dex.py --json out.json

決まり（2026-12-12 ユーザー「正規で手に入る個体と同じ。出会った場所・レベル・親名の辻褄を合わせる。
進化でしか手に入らないものは育てて進化させた体で」）:

1. ファイアレッドの野生にいる → そこで捕まえた体。出会った場所はそのマップの区画、出会ったレベルは
   そのマップで出る最低レベル（いちばん早く出会える所＝最低レベルがいちばん低い所を選ぶ）。モンスターボール。
2. 野生にいないが、進化前が野生にいる → 進化前を捕まえて育て、進化させた体。
   レベルは進化に要るレベル（石・通信交換で進化するものは捕まえたときのレベル以上でよいので、そのまま）。
3. スロットの景品（タマムシ、ファイアレッドの値）は何匹でも買えるので 1 と同じ扱い。
4. 伝説（フリーザー・サンダー・ファイヤー・ミュウツー）は 1 匹しかいない固定シンボルを捕まえた体。ハイパーボール。
5. それ以外（御三家・イーブイ一族・ラプラス・カビゴン・化石・エビワラー/サワムラー・交換でしか来ない
   カモネギ/ベロリンガ/バリヤード/ルージュラ・リーフグリーン限定）は、親を預けて
   **ナナシマの 4 の島の育て屋で生まれたタマゴからかえした体**。かえったレベル 5、出会ったレベル 0、
   出会った場所は 4 の島、なつき度 120（pokefirered daycare.c の CreatedHatchedMon / AddHatchedMonToParty）。
   ベイビー（ピチュー・ピィ・ププリン・バルキー・ムチュール・エレキッド・ブビィ）がいる種は、その子から進化させる。
   一度しかもらえない物（御三家・イーブイ・ラプラス・化石・格闘家の 1 匹）をボックスに使うと、本編で受け取る分と
   数が合わなくなるので使わない（タマゴで代える）。
6. ミュウは正規の入手手段が配布しかなく、第 3 世代の配布ミュウは色違いになれない。ここだけは辻褄が合わない
   （運命的な出会いの印を立て、出会った場所は「うんめいてきな であい」0xFF、Lv10）。

親はすべて主人公（名前と ID はセーブから写す）、ファイアレッドで出会った体（origins の game = 4）。
PID と個体値は野生の作り方（Method 1: 乱数 4 回で PID 下・上、個体値 2 語）で、色違いになる種を探す。
技はその種の覚える技のうち、いまのレベル以下で最後の 4 つ（野生や進化で自然に残る並び）。
"""
import argparse
import json
import re
import sqlite3
import struct
import sys
from functools import lru_cache
from pathlib import Path

HERE = Path(__file__).resolve().parent
GAME = HERE.parents[2]
PFR = GAME / 'sources' / 'pokefirered'
sys.path[:0] = [str(HERE), str(GAME / 'scripts'), str(GAME / 'src')]
import me  # noqa: E402  主人公の名前（手元の data/me.json）
import pokemon as P  # noqa: E402
import species as SP  # noqa: E402

FR, LG = 4, 5
POKE_BALL, ULTRA_BALL = 4, 2
GREAT_BALL, SAFARI_BALL, NET_BALL, NEST_BALL, REPEAT_BALL, TIMER_BALL, PREMIER_BALL = 3, 5, 6, 8, 9, 10, 12
HATCH_SEC = 'MAPSEC_FOUR_ISLAND'
FATEFUL_LOC = 0xFF
BABY = {'SPECIES_PIKACHU': 'SPECIES_PICHU', 'SPECIES_CLEFAIRY': 'SPECIES_CLEFFA',
        'SPECIES_JIGGLYPUFF': 'SPECIES_IGGLYBUFF', 'SPECIES_HITMONLEE': 'SPECIES_TYROGUE',
        'SPECIES_HITMONCHAN': 'SPECIES_TYROGUE', 'SPECIES_JYNX': 'SPECIES_SMOOCHUM',
        'SPECIES_ELECTABUZZ': 'SPECIES_ELEKID', 'SPECIES_MAGMAR': 'SPECIES_MAGBY'}
LEGEND = {'SPECIES_ARTICUNO': ('MAP_SEAFOAM_ISLANDS_B4F', 50), 'SPECIES_ZAPDOS': ('MAP_POWER_PLANT', 50),
          'SPECIES_MOLTRES': ('MAP_MT_EMBER_SUMMIT', 50), 'SPECIES_MEWTWO': ('MAP_CERULEAN_CAVE_B1F', 70)}
# チケットのイベント（ふしぎなおくりもの）で行ける島の伝説。pokefirered の seteventmon → CreateEventMon で
# 運命的な出会いの印が立つ。出会った場所はその島（0xFF ではない）
EVENT_FR = {'SPECIES_LUGIA': ('MAP_NAVEL_ROCK_BASE', 70), 'SPECIES_HO_OH': ('MAP_NAVEL_ROCK_SUMMIT', 70),
            'SPECIES_DEOXYS': ('MAP_BIRTH_ISLAND_EXTERIOR', 30)}
# 徘徊（pokefirered roamer.c: 御三家で決まる。ヒトカゲ→スイクン、フシギダネ→エンテイ、ゼニガメ→ライコウ）
ROAMER_SEC = {'SPECIES_SUICUNE': 'MAPSEC_ROUTE_8', 'SPECIES_ENTEI': 'MAPSEC_ROUTE_6', 'SPECIES_RAIKOU': 'MAPSEC_ROUTE_7'}
# イレスのせきしつの部屋ごとの字（pokefirered wild_encounter.c sUnownLetterSlots、部屋の並びは map_groups.json）
CHAMBERS = ['MONEAN', 'LIPTOO', 'WEEPTH', 'DILFORD', 'SCUFIB', 'RIXY', 'VIAPOIS']
CHAMBER_LETTERS = [{0, 27}, {2, 3, 7, 20, 14}, {13, 18, 8, 4}, {15, 11, 9, 17, 16}, {24, 19, 6, 5, 10},
                   {21, 22, 23, 12, 1}, {25, 26}]
UNOWN_CHARS = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ!?'


def unown_chamber(letter):
    return next(c for c, ls in zip(CHAMBERS, CHAMBER_LETTERS) if letter in ls)


PRIZE_FR = {'SPECIES_ABRA': 9, 'SPECIES_CLEFAIRY': 8, 'SPECIES_DRATINI': 18,
            'SPECIES_SCYTHER': 25, 'SPECIES_PORYGON': 26}          # タマムシのスロットの景品（ファイアレッド）
NO_WILD_METHODS = ()            # 釣り・いわくだきも正規の出会い方なので除かない


# ---------------------------------------------------------------- pokefirered から読む
@lru_cache(None)
def species_ids():
    txt = (PFR / 'include/constants/species.h').read_text(encoding='utf-8')
    return {k: int(v) for k, v in re.findall(r'#define (SPECIES_\w+)\s+(\d+)\b', txt)}


@lru_cache(None)
def move_ids():
    txt = (PFR / 'include/constants/moves.h').read_text(encoding='utf-8')
    return {k: int(v) for k, v in re.findall(r'#define (MOVE_\w+)\s+(\d+)\b', txt)}


@lru_cache(None)
def move_pp():
    txt = (PFR / 'src/data/battle_moves.h').read_text(encoding='utf-8')
    return {m: int(pp) for m, pp in re.findall(r'\[(MOVE_\w+)\]\s*=\s*\{[^}]*?\.pp\s*=\s*(\d+)', txt, re.S)}


@lru_cache(None)
def evolutions():
    """{進化前: [(方法, 値, 進化後), ...]}  分岐進化は行をまたぐので、行ごとに読む"""
    out, cur = {}, None
    for line in (PFR / 'src/data/pokemon/evolution.h').read_text(encoding='utf-8').splitlines():
        m = re.match(r'\s*\[(SPECIES_\w+)\]\s*=', line)
        if m:
            cur = m.group(1)
        if cur:
            for e in re.findall(r'\{(EVO_\w+),\s*(\w+),\s*(SPECIES_\w+)\}', line):
                out.setdefault(cur, []).append(e)
        if line.rstrip().endswith('}},'):
            cur = None
    return out


@lru_cache(None)
def pre_evo():
    out = {}
    for src, lst in evolutions().items():
        for m, v, d in lst:
            out.setdefault(d, (src, m, v))
    return out


@lru_cache(None)
def learnsets():
    txt = (PFR / 'src/data/pokemon/level_up_learnsets.h').read_text(encoding='utf-8')
    sets = {}
    for name, body in re.findall(r'static const u16 (s\w+LevelUpLearnset)\[\]\s*=\s*\{(.*?)\};', txt, re.S):
        sets[name] = [(int(l), m) for l, m in re.findall(r'LEVEL_UP_MOVE\(\s*(\d+),\s*(MOVE_\w+)\)', body)]
    ptr = (PFR / 'src/data/pokemon/level_up_learnset_pointers.h').read_text(encoding='utf-8')
    return {s: sets[n] for s, n in re.findall(r'\[(SPECIES_\w+)\]\s*=\s*(s\w+LevelUpLearnset)', ptr)}


@lru_cache(None)
def mapsec_ids():
    d = json.loads((PFR / 'src/data/region_map/region_map_sections.json').read_text(encoding='utf-8'))
    return {x['id']: i for i, x in enumerate(d['map_sections'])}


@lru_cache(None)
def wild_fr():
    """{種族: (マップ, 出会い方, 最低レベル, 区画)}  いちばん低いレベルで出会える所"""
    from common.paths import DB_PATH
    con = sqlite3.connect(DB_PATH)
    best = {}
    q = ("select w.map_id, w.method, w.species, w.min_level, m.region_map_section "
         "from wild_encounters w join maps m using(map_id) where w.version='FIRERED'")
    order = {'land': 0, 'water': 1, 'rock_smash': 2, 'fishing': 3}
    sevii = mapsec_ids()['MAPSEC_ONE_ISLAND']
    for mp, meth, s, lo, sec in con.execute(q):
        if 'ALTERING_CAVE' in mp and s != 'SPECIES_ZUBAT':
            continue                    # かわりゆくどうくつのズバット以外は配信（一度も行われなかった）が要る
        key = (mapsec_ids()[sec] >= sevii, lo, order.get(meth, 9), mp)   # 本編のカントーで会える所を先に
        if s not in best or key < best[s][0]:
            best[s] = (key, (mp, meth, lo, sec))
    return {s: v[1] for s, v in best.items()}


@lru_cache(None)
def map_sec(map_id):
    from common.paths import DB_PATH
    con = sqlite3.connect(DB_PATH)
    return con.execute('select region_map_section from maps where map_id=?', (map_id,)).fetchone()[0]


# ---------------------------------------------------------------- 乱数（Method 1）
def _lcg(s):
    return (s * 0x41C64E6D + 0x6073) & 0xFFFFFFFF


def method1_shiny(tid, sid, seed, accept=lambda pid, ivs: True):
    """seed から順に、色違いになる PID と個体値を探す。返り値 (pid, ivs[HP,Atk,Def,Spe,SpA,SpD], 次の seed)"""
    s = seed
    for _ in range(1 << 24):
        s1 = _lcg(s); s2 = _lcg(s1); s3 = _lcg(s2); s4 = _lcg(s3)
        pid = (s2 >> 16) << 16 | (s1 >> 16)
        if P.is_shiny(pid, tid, sid):
            a, b = s3 >> 16, s4 >> 16
            ivs = [a & 31, (a >> 5) & 31, (a >> 10) & 31, b & 31, (b >> 5) & 31, (b >> 10) & 31]
            if accept(pid, ivs):
                return pid, ivs, s4
        s = s1
    raise RuntimeError('色違いが見つからない')


# ---------------------------------------------------------------- 組み立て
SPECIES_NAMES = 0x081FD5C0        # 実機 ROM の種族名（日本語 5 文字＋終わり、6 バイトずつ）。フシギダネを探して確かめた


def name_bytes(sid_name):
    rom = (GAME / 'data' / 'research' / 'rom' / 'switch_jp_fr.gba').read_bytes()
    off = (SPECIES_NAMES & 0x1FFFFFF) + 6 * species_ids()[sid_name]
    return rom[off:off + 6].split(bytes([0xFF]))[0]


def jp_name(sid_name):
    import gametext as T
    inv = {v: k for k, v in T.inv().items()}
    return ''.join(inv.get(b, '?') for b in name_bytes(sid_name))


def _ids(mv):
    return [move_ids()[m] for m in mv] + [0] * (4 - len(mv)), [move_pp()[m] for m in mv] + [0] * (4 - len(mv))


def wild_moves(species, level):
    """野生・タマゴ: 覚える技のうち level 以下で最後の 4 つ"""
    got = []
    for lv, m in learnsets()[species]:
        if lv <= level and m not in got:
            got.append(m)
    return got[-4:]


def grow_moves(start, met_level, chain, level):
    """start を met_level で手に入れ、1 ずつ育てて chain どおりに進化させたときの技（覚える技は全部覚え、
    4 つを超えたらいちばん古いのを忘れる）。レベルで進化するものはその Lv で進化し、進化先のその Lv の技も覚える。
    石・通信交換・なつき度で進化するものは、最後の Lv に着いてから進化させる（進化しても技は増えない）"""
    mv = wild_moves(start, met_level)
    sp, todo = start, list(chain)

    def learn(species, lv):
        for l, m in learnsets()[species]:
            if l == lv and m not in mv:
                mv.append(m)
                if len(mv) > 4:
                    mv.pop(0)
    for lv in range(met_level + 1, level + 1):
        learn(sp, lv)
        while todo and todo[0][0].startswith('EVO_LEVEL') and int(todo[0][1]) <= lv:
            sp = todo.pop(0)[2]
            learn(sp, lv)
    for _m, _v, d in todo:
        sp = d
    return mv


def chain_to(target, start):
    """start から target までの進化（[(方法, 値, 進化後), ...]）。届かなければ None"""
    if start == target:
        return []
    for m, v, d in evolutions().get(start, []):
        rest = chain_to(target, d)
        if rest is not None:
            return [(m, v, d)] + rest
    return None


def family_base(s):
    while s in pre_evo():
        s = pre_evo()[s][0]
    return s


def plan_one(target, letter=0):
    """どう手に入れた体にするか: dict(how, met_species, met_map/sec, met_level, ball, level, chain)"""
    if target == 'SPECIES_MEW':
        return dict(how='配布（色違いは本来ありえない）', met_species=target, sec=None, met_level=10,
                    ball=POKE_BALL, level=10, chain=[], fateful=True)
    if target in ROAMER_SEC:
        # この記録はヒトカゲを選んだので徘徊はスイクン。エンテイ・ライコウは別の御三家を選んだ場合（2026-12-13 ユーザー
        # 「エンテイとライコウとか…イベント入手のポケモンも全部」）。Lv50、カントーの道路で捕まえた体
        return dict(how='徘徊', met_species=target, sec=ROAMER_SEC[target], map=None, met_level=50,
                    ball=PREMIER_BALL, level=50, chain=[])
    if target in EVENT_FR:
        mp, lv = EVENT_FR[target]
        return dict(how='固定シンボル', met_species=target, sec=map_sec(mp), map=mp, met_level=lv,
                    ball=PREMIER_BALL, level=lv, chain=[], fateful_bit=True)
    if target == 'SPECIES_UNOWN':
        # 字ごとに出る部屋が決まっている（pokefirered wild_encounter.c sUnownLetterSlots）。どの部屋も Lv25
        ch = unown_chamber(letter)
        return dict(how='野生（land）', met_species=target, sec=f'MAPSEC_{ch}_CHAMBER',
                    map=f'MAP_SEVEN_ISLAND_TANOBY_RUINS_{ch}_CHAMBER', met_level=25, level=25, chain=[], letter=letter)
    if target in ('SPECIES_TOGEPI', 'SPECIES_TOGETIC'):
        src = dict(how='もらったタマゴ（5の島 みずのめいろ）', met_species='SPECIES_TOGEPI', sec=HATCH_SEC, map=None,
                   met_level=0, ball=POKE_BALL, hatched=True)
        chain = chain_to(target, 'SPECIES_TOGEPI')
        src.update(level=5 + len(chain), chain=chain)
        return src
    if target in LEGEND:
        mp, lv = LEGEND[target]
        return dict(how='固定シンボル', met_species=target, sec=map_sec(mp), map=mp, met_level=lv,
                    ball=PREMIER_BALL, level=lv, chain=[])
    # 自分か進化前が野生（または景品）にいるか、近い順に探す
    cur, back = target, []
    while True:
        if cur in wild_fr():
            mp, meth, lo, sec = wild_fr()[cur]
            src = dict(how=f'野生（{meth}）', met_species=cur, sec=sec, map=mp, met_level=lo, ball=POKE_BALL)
            break
        if cur in PRIZE_FR:
            src = dict(how='スロットの景品', met_species=cur, sec='MAPSEC_CELADON_CITY', map='MAP_CELADON_CITY_GAME_CORNER_PRIZE_ROOM',
                       met_level=PRIZE_FR[cur], ball=POKE_BALL)
            break
        if cur not in pre_evo():
            src = None
            break
        cur = pre_evo()[cur][0]
    if src is None or target in BABY and BABY[target] and src['met_species'] == target and False:
        pass
    if src is None:
        egg = BABY.get(target, family_base(target))
        src = dict(how='タマゴ（4の島の育て屋）', met_species=egg, sec=HATCH_SEC, map=None, met_level=0,
                   ball=POKE_BALL, hatched=True)
    start = src['met_species']
    chain = chain_to(target, start) or []
    level = 5 if src.get('hatched') else src['met_level']
    for m, v, d in chain:
        if m.startswith('EVO_LEVEL'):
            level = max(level, int(v))
        elif m.startswith('EVO_FRIENDSHIP'):
            level = max(level, level + 1)       # なつき度で進化するときもレベルが 1 上がる
    src.update(level=level, chain=chain)
    return src


SLOW = 50          # 種族値の素早さがこれ以下なら素早さの個体値を 0 にする（2026-12-12 ユーザー「すばやさの低いポケモンだけ素早さを逆6V」）
# 性格の番号
BRAVE, ADAMANT, IMPISH, TIMID, JOLLY, MODEST, QUIET = 2, 3, 8, 10, 13, 15, 17
T_BUG, T_GHOST, T_STEEL, T_WATER, T_PSYCHIC, T_DRAGON, T_DARK, T_ROCK = 6, 7, 8, 11, 14, 16, 17, 5


def pick_nature(target, stats):
    hp, atk, de, spe, spa, spd = stats
    if target == 'SPECIES_HITMONCHAN':
        return IMPISH          # バルキー Lv20 で こうげき < ぼうぎょ（6V なので性格で決める）
    if target in ('SPECIES_HITMONTOP',):
        return JOLLY           # こうげき = ぼうぎょ（どちらにも掛からない性格）
    phys = atk >= spa
    if spe <= SLOW:
        return BRAVE if phys else QUIET
    if spe >= 90:
        return JOLLY if phys else TIMID
    return ADAMANT if phys else MODEST


def pick_ball(pl, types):
    """ボール（2026-12-12 ユーザー「オシャボとかもいい感じに」）。どれもファイアレッドで手に入る:
    ネット・ネスト（ロケット団の倉庫など）、リピート・タイマー（2の島）、プレミア（モンスターボール 10 個で 1 個）"""
    if pl.get('hatched') or pl['how'] in ('スロットの景品',):
        return POKE_BALL                       # 第 3 世代のタマゴは必ずモンスターボール、景品もモンスターボール
    if pl.get('map') and 'SAFARI_ZONE' in pl['map']:
        return SAFARI_BALL                     # サファリゾーンで捕まえたものはサファリボールしかない
    if pl['how'] in ('固定シンボル', '徘徊'):
        return PREMIER_BALL
    if T_BUG in types or T_WATER in types or 'fishing' in pl['how'] or 'water' in pl['how']:
        return NET_BALL
    if pl['met_level'] <= 19:
        return NEST_BALL
    if set(types) & {T_PSYCHIC, T_GHOST, T_DRAGON, T_DARK}:
        return TIMER_BALL
    if set(types) & {T_STEEL, T_ROCK}:
        return PREMIER_BALL
    return REPEAT_BALL


def shiny_pid(tid, sid, nature, rnd, accept=lambda pid: True):
    """好きな性格の色違いの PID を作る（6V なので乱数の並びには合わせない）"""
    while True:
        lo = rnd.getrandbits(16)
        hi = lo ^ tid ^ sid ^ rnd.getrandbits(3)
        pid = hi << 16 | lo
        if pid % 25 == nature and accept(pid):
            return pid


def unown_letter(pid):
    return (((pid >> 24) & 3) << 6 | ((pid >> 16) & 3) << 4 | ((pid >> 8) & 3) << 2 | (pid & 3)) % 28


def jp_ot(name):
    """日本語版の記録の親の名前（7 バイト）。セーブの名前の欄をそのまま写すので「名前・FF（6 バイト目まで）・00」になる
    （PKHeX MiscVerifierG3.VerifyTrashJPN「Byte 7 & 8 are always zero」）。2026-12-14 PKHeX 本体で確かめて分かった。
    それまでは名前のあとを全部 FF にしていて、PKHeX で「Final terminator missing」と出ていた"""
    b = bytes(name)
    b = b[:b.index(0xFF)] if 0xFF in b else b
    return (b + b'\xff').ljust(6, b'\xff')[:6] + b'\x00'


PIDIV_FILE = GAME / 'data' / 'shiny_dex_pidiv.json'
PIDIV = {}


def use_legal_pidiv(on=True):
    """PKHeX で作った PID・個体値（data/shiny_dex_pidiv.json）を使うか。False なら前と同じ 6V（実機に入れた最初の物）"""
    PIDIV.clear()
    if on:
        PIDIV.update({r['key']: r for r in json.loads(PIDIV_FILE.read_text(encoding='utf-8'))})


def pidiv_requests(tries=400):
    """pkhex_check.exe gen に渡す要求（タマゴ以外の全部）"""
    import dist3 as D
    nat = {v: k for k, v in D.national_to_species().items()}
    out = []
    for batch in ('dex', 'extra'):
        for t in BATCHES[batch]():
            target, _, letter = t.partition('#')
            letter = int(letter or 0)
            pl = plan_one(target, letter)
            if pl.get('hatched') or pl.get('fateful'):
                continue
            stats = SP.base(species_ids()[target])['stats']
            kind = 'slot' if pl['how'].startswith('野生') else 'static'
            out.append(dict(key=t, species=nat[pl['met_species']], location=mapsec_ids()[pl['sec']], level=pl['met_level'],
                            kind=kind, nature=pick_nature(target, stats), form=letter if target == 'SPECIES_UNOWN' else -1,
                            slow=stats[3] <= SLOW, tries=tries, how=pl['how']))
    return out


def build(target, tid, sid, ot_name, rnd):
    key = target                                        # PIDIV の見出し（要求と同じ書き方）
    target, _, letter = target.partition('#')          # アンノーンは 'SPECIES_UNOWN#字の番号'
    letter = int(letter or 0)
    pl = plan_one(target, letter)
    sp = species_ids()[target]
    base = SP.base(sp)
    stats = base['stats']
    ivs = [31] * 6
    if stats[3] <= SLOW:
        ivs[3] = 0
    nature = pick_nature(target, stats)
    accept = lambda pid: True       # noqa: E731
    if target == 'SPECIES_UNOWN':
        accept = lambda pid: unown_letter(pid) == letter      # noqa: E731  字は PID で決まる
    pid = shiny_pid(tid, sid, nature, rnd, accept)
    ov = PIDIV.get(key) if not pl.get('hatched') else None
    if ov:
        # 2026-12-14 ユーザー「作り直して書き直す」: 6V をやめ、PKHeX の生成（野生は Method H、固定シンボルは Method 1）で作った
        # 色違いの PID・個体値を使う（pkhex_check.exe gen。乱数は上の shiny_pid を回したあとなので、タマゴの個体は前と同じ）
        pid, ivs = ov['pid'], list(ov['ivs'])
        assert pid % 25 == nature and P.is_shiny(pid, tid, sid), key
    if target in ('SPECIES_HITMONLEE', 'SPECIES_HITMONCHAN', 'SPECIES_HITMONTOP') and not ov:
        tb = SP.base(species_ids()['SPECIES_TYROGUE'])['stats']
        st = P.stat_values(tb, 20, ivs, [0] * 6, pid)
        want = {'SPECIES_HITMONLEE': 1, 'SPECIES_HITMONCHAN': -1, 'SPECIES_HITMONTOP': 0}[target]
        assert (st[1] > st[2]) - (st[1] < st[2]) == want, target
    if pl.get('fateful') is None:
        pl['ball'] = pick_ball(pl, base['types'])
    mv_names = (wild_moves(target, pl['level']) if not pl['chain'] and not pl.get('hatched') else
                grow_moves(pl['met_species'], 5 if pl.get('hatched') else pl['met_level'], pl['chain'], pl['level']))
    mv, pp = _ids(mv_names)
    friendship = 120 if pl.get('hatched') else base['friendship']
    sec_id = FATEFUL_LOC if pl.get('fateful') else mapsec_ids()[pl['sec']]
    origins = (pl['met_level'] & 0x7F) | (FR << 7) | (pl['ball'] << 11)
    # 特性が 1 つしかない種は番号を立てない（pokefirered CreateBoxMon: abilities[1] があるときだけ personality & 1）
    ability = (pid & 1) if base['abilities'][1] else 0
    raw = P.make(sp, pl['level'], tid, sid, pid=pid, ivs=ivs, ability=ability, moves=mv, pp=pp, curve=base['curve'],
                 friendship=friendship, ot_name=jp_ot(ot_name), nickname=name_bytes(target),
                 met_location=sec_id, origins=origins, fateful=bool(pl.get('fateful') or pl.get('fateful_bit')))
    d = P.decode(raw)
    assert d['ok'] and d['species'] == sp and P.is_shiny(d['pid'], tid, sid)
    pl.update(species=target, species_id=sp, pid=pid, ivs=ivs, nature=P.NATURES[pid % 25],
              moves=mv_names, friendship=friendship, met_location=sec_id)
    return raw, pl


JOHTO_FR = json.loads((HERE / 'shiny_dex_johto.json').read_text(encoding='utf-8'))


def targets():
    """カントー 1〜150（ミュウは 2026-12-12 ユーザー「一旦無し」）＋ファイアレッドだけで手に入る 152 番以降"""
    ids = species_ids()
    kanto = [k for v, k in sorted((v, k) for k, v in ids.items() if 1 <= v <= 150)]
    return kanto + sorted(JOHTO_FR, key=lambda k: ids[k])


def extra_targets():
    """2 回目に足す分（2026-12-13 ユーザー「エンテイとライコウとか、ホウオウ、ルギアとかイベント入手のポケモンも全部」
    「アンノーンも全部の種類作って」）: アンノーン B〜?（A は 1 回目に入れた）、エンテイ・ライコウ、ルギア・ホウオウ・デオキシス"""
    ids = species_ids()
    legends = sorted(['SPECIES_RAIKOU', 'SPECIES_ENTEI', 'SPECIES_LUGIA', 'SPECIES_HO_OH', 'SPECIES_DEOXYS'],
                     key=lambda k: ids[k])
    return [f'SPECIES_UNOWN#{n}' for n in range(1, 28)] + legends


BATCHES = {'dex': targets, 'extra': extra_targets}


def build_all(tid, sid, ot_name, seed=0x20261212, batch='dex'):
    import random
    rnd = random.Random(seed if batch == 'dex' else seed ^ 0x2)
    return [build(t, tid, sid, ot_name, rnd) for t in BATCHES[batch]()]


def main():
    import gametext as T
    ap = argparse.ArgumentParser()
    ap.add_argument('--json')
    a = ap.parse_args()
    res = build_all(36768, 59891, T.encode(me.NAME, end=False))
    rows = []
    for raw, pl in res:
        chain = ' → '.join(jp_name(d) for _, _, d in pl['chain'])
        where = pl.get('map') or pl.get('sec') or 'うんめいてきな であい'
        print(f"{pl['species_id']:3d} {jp_name(pl['species']):6s} Lv{pl['level']:3d}  {pl['how']}  "
              f"{jp_name(pl['met_species'])} を {where} で Lv{pl['met_level']}"
              + (f"  → {chain}" if chain else '') + f"  {pl['nature']}  {'/'.join(pl['moves'])}")
        rows.append({k: v for k, v in pl.items() if k != 'chain'} | {'chain': [d for _, _, d in pl['chain']],
                                                                     'raw': raw.hex()})
    if a.json:
        Path(a.json).write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding='utf-8')
    from collections import Counter
    print(Counter(pl['how'] for _, pl in res))


if __name__ == '__main__':
    main()
