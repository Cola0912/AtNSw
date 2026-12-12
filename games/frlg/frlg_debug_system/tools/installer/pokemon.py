"""第 3 世代のポケモン 1 匹ぶんのデータ（80 バイト／手持ちは 100 バイト）を読み書きする。

  0x00 u32 個性値（PID）     0x04 u32 おやの ID（表 16 ＋ 裏 16）
  0x08 10 バイト ニックネーム  0x12 u8 言語  0x13 u8 しるし（たまご・種族あり など）
  0x14 7 バイト おやの名前     0x1B u8 マーキング  0x1C u16 検査値  0x1E u16 予備
  0x20 48 バイト 本体（12 バイト × 4 を PID % 24 の順で並べ、PID ^ OTID で XOR してある）

本体の 4 つ: G（種族・道具・経験値・なつき）A（技 4 つと PP）E（努力値・コンディション）
M（ポケルス・出会った場所・個体値・特性・リボン）
検査値 = ほどいた 48 バイトを 16 ビットずつ足した下 16 ビット。
"""
import struct

ORDER = [  # PID % 24 → 本体の並び
    'GAEM', 'GAME', 'GEAM', 'GEMA', 'GMAE', 'GMEA',
    'AGEM', 'AGME', 'AEGM', 'AEMG', 'AMGE', 'AMEG',
    'EGAM', 'EGMA', 'EAGM', 'EAMG', 'EMGA', 'EMAG',
    'MGAE', 'MGEA', 'MAGE', 'MAEG', 'MEGA', 'MEAG',
]
SIZE_BOX, SIZE_PARTY = 80, 100


def _crypt(buf, key):
    out = bytearray(len(buf))
    for i in range(0, len(buf), 4):
        v = struct.unpack_from('<I', buf, i)[0] ^ key
        struct.pack_into('<I', out, i, v)
    return bytes(out)


def checksum(plain48):
    s = 0
    for i in range(0, 48, 2):
        s = (s + struct.unpack_from('<H', plain48, i)[0]) & 0xFFFF
    return s


def decode(raw):
    """80（または 100）バイト → 中身の辞書。検査値が合わなければ ok=False"""
    pid, otid = struct.unpack_from('<II', raw, 0)
    stored = struct.unpack_from('<H', raw, 0x1C)[0]
    plain = _crypt(raw[0x20:0x50], pid ^ otid)
    parts = {c: plain[i * 12:(i + 1) * 12] for i, c in enumerate(ORDER[pid % 24])}
    g, a, e, m = parts['G'], parts['A'], parts['E'], parts['M']
    iv_word = struct.unpack_from('<I', m, 4)[0]
    return {
        'pid': pid, 'otid': otid, 'tid': otid & 0xFFFF, 'sid': otid >> 16,
        'nickname': raw[0x08:0x12], 'language': raw[0x12], 'flags': raw[0x13],
        'ot_name': raw[0x14:0x1B], 'markings': raw[0x1B],
        'checksum': stored, 'ok': stored == checksum(plain),
        'species': struct.unpack_from('<H', g, 0)[0],
        'held_item': struct.unpack_from('<H', g, 2)[0],
        'exp': struct.unpack_from('<I', g, 4)[0],
        'pp_bonus': g[8], 'friendship': g[9], 'g_pad': g[10:12],
        'unknown': struct.unpack_from('<H', raw, 0x1E)[0],
        'moves': list(struct.unpack_from('<4H', a, 0)), 'pp': list(a[8:12]),
        'evs': list(e[0:6]), 'contest': list(e[6:12]),
        'pokerus': m[0], 'met_location': m[1],
        'origins': struct.unpack_from('<H', m, 2)[0],
        'ivs': [(iv_word >> (5 * i)) & 31 for i in range(6)],
        'is_egg': (iv_word >> 30) & 1, 'ability': (iv_word >> 31) & 1,
        'ribbons': struct.unpack_from('<I', m, 8)[0],
        'plain': plain,
    }


def encode(d):
    """辞書 → 80 バイト（暗号も検査値も入れる）"""
    pid, otid = d['pid'], d['otid']
    g = struct.pack('<HHIBB', d['species'], d.get('held_item', 0), d.get('exp', 0),
                    d.get('pp_bonus', 0), d.get('friendship', 70)) + bytes(d.get('g_pad', bytes(2)))
    mv = list(d.get('moves', [0, 0, 0, 0])) + [0] * 4
    pp = list(d.get('pp', [0, 0, 0, 0])) + [0] * 4
    a = struct.pack('<4H4B', *mv[:4], *pp[:4])
    e = bytes(list(d.get('evs', [0] * 6))[:6] + list(d.get('contest', [0] * 6))[:6])
    iv_word = 0
    for i, v in enumerate(list(d.get('ivs', [0] * 6))[:6]):
        iv_word |= (v & 31) << (5 * i)
    iv_word |= (d.get('is_egg', 0) & 1) << 30
    iv_word |= (d.get('ability', 0) & 1) << 31
    m = struct.pack('<BBHII', d.get('pokerus', 0), d.get('met_location', 0),
                    d.get('origins', 0), iv_word, d.get('ribbons', 0))
    parts = {'G': g, 'A': a, 'E': e, 'M': m}
    plain = b''.join(parts[c] for c in ORDER[pid % 24])
    assert len(plain) == 48
    head = bytearray(0x20)
    struct.pack_into('<II', head, 0, pid, otid)
    head[0x08:0x12] = bytes(d.get('nickname', bytes(10)))[:10].ljust(10, b'\xff')
    head[0x12] = d.get('language', 1)
    head[0x13] = d.get('flags', 2)              # bit1 = 種族が入っている
    head[0x14:0x1B] = bytes(d.get('ot_name', bytes(7)))[:7].ljust(7, b'\xff')
    head[0x1B] = d.get('markings', 0)
    struct.pack_into('<HH', head, 0x1C, checksum(plain), d.get('unknown', 0))
    return bytes(head) + _crypt(plain, pid ^ otid)


# ---------------------------------------------------------------- 作る側
NATURES = ['がんばりや', 'さみしがり', 'ゆうかん', 'いじっぱり', 'やんちゃ',
           'ずぶとい', 'すなお', 'のんき', 'わんぱく', 'のうてんき',
           'おくびょう', 'せっかち', 'まじめ', 'ようき', 'むじゃき',
           'ひかえめ', 'おっとり', 'れいせい', 'てれや', 'うっかりや',
           'おだやか', 'おとなしい', 'なまいき', 'しんちょう', 'きまぐれ']


def nature_of(pid):
    return pid % 25


def is_shiny(pid, tid, sid):
    return ((tid ^ sid ^ (pid & 0xFFFF) ^ (pid >> 16)) & 0xFFF8) == 0


def exp_for(level, curve='MEDIUM_FAST'):
    n = level
    if curve == 'MEDIUM_FAST':
        return n ** 3
    if curve == 'FAST':
        return 4 * n ** 3 // 5
    if curve == 'SLOW':
        return 5 * n ** 3 // 4
    if curve == 'MEDIUM_SLOW':
        return max(0, 6 * n ** 3 // 5 - 15 * n * n + 100 * n - 140)
    if curve == 'ERRATIC':
        if n <= 50:
            return n ** 3 * (100 - n) // 50
        if n <= 68:
            return n ** 3 * (150 - n) // 100
        if n <= 98:
            return n ** 3 * ((1911 - 10 * n) // 3) // 500
        return n ** 3 * (160 - n) // 100
    if curve == 'FLUCTUATING':
        if n <= 15:
            return n ** 3 * ((n + 1) // 3 + 24) // 50
        if n <= 36:
            return n ** 3 * (n + 14) // 50
        return n ** 3 * (n // 2 + 32) // 50
    raise ValueError(curve)


def find_pid(nature, tid, sid, shiny=False, ability=None, start=0, limit=1 << 22):
    """望みの性格・色違い・特性になる PID を探す（配布用なので乱数調整ではなく総当たり）"""
    import random
    rnd = random.Random(start or 20261212)
    for _ in range(limit):
        pid = rnd.getrandbits(32)
        if nature is not None and pid % 25 != nature:
            continue
        if shiny and not is_shiny(pid, tid, sid):
            continue
        if ability is not None and (pid & 1) != ability:
            continue
        return pid
    raise RuntimeError('条件に合う PID が見つからない')


def make(species, level, tid, sid, nature=None, shiny=False, ivs=None, moves=None, pp=None,
         ot_name=None, nickname=None, curve='MEDIUM_FAST', ability=None, friendship=70,
         met_location=0, origins=None, held_item=0, pid=None, evs=None, fateful=False):
    """配布用の 1 匹を組み立てて 80 バイトで返す。

    fateful=True で リボンの語の最上位（modernFatefulEncounter）を立てる。ミュウとデオキシスは
    これが無いと戦闘で言うことを聞かない（pokefirered の IsBattlerModernFatefulEncounter）。

    origins を省くと「Lv.<level>・ファイアレッド・モンスターボール」になる。
    """
    pid = pid if pid is not None else find_pid(nature, tid, sid, shiny=shiny, ability=ability)
    if origins is None:
        origins = (min(level, 127) & 0x7F) | (1 << 7) | (4 << 11)   # 出会ったレベル・FR・モンスターボール
    d = {
        'pid': pid, 'otid': (sid << 16) | tid,
        'species': species, 'held_item': held_item, 'exp': exp_for(level, curve),
        'friendship': friendship, 'moves': list(moves or [0, 0, 0, 0]), 'pp': list(pp or [0, 0, 0, 0]),
        'evs': list(evs or [0] * 6), 'contest': [0] * 6, 'ivs': list(ivs or [31] * 6),
        'met_location': met_location, 'origins': origins,
        'ability': (pid & 1) if ability is None else ability,
        'nickname': nickname if nickname is not None else bytes(10),
        'ot_name': ot_name if ot_name is not None else bytes(7),
        'language': 1, 'flags': 2,
        'ribbons': (1 << 31) if fateful else 0,
    }
    return encode(d)


# ---------------------------------------------------------------- 手持ちの 100 バイト
NATURES = ('がんばりや', 'さみしがり', 'ゆうかん', 'いじっぱり', 'やんちゃ',
           'ずぶとい', 'すなお', 'のんき', 'わんぱく', 'のうてんき',
           'おくびょう', 'せっかち', 'まじめ', 'ようき', 'むじゃき',
           'ひかえめ', 'おっとり', 'れいせい', 'てれや', 'うっかりや',
           'おだやか', 'おとなしい', 'なまいき', 'しんちょう', 'きまぐれ')
# 性格の補正: (上がる, 下がる) は 攻撃1 防御2 素早さ3 特攻4 特防5
_UP = lambda n: 1 + n // 5
_DOWN = lambda n: 1 + n % 5


def stat_values(base_stats, level, ivs, evs, pid):
    """第 3 世代の実数値。base_stats は [HP, 攻撃, 防御, 素早さ, 特攻, 特防]。"""
    n = pid % 25
    up, down = _UP(n), _DOWN(n)
    out = []
    for i in range(6):
        b, iv, ev = base_stats[i], ivs[i], evs[i]
        if i == 0:
            v = (2 * b + iv + ev // 4) * level // 100 + level + 10
        else:
            v = (2 * b + iv + ev // 4) * level // 100 + 5
            if up != down:
                if i == up:
                    v = v * 110 // 100
                elif i == down:
                    v = v * 90 // 100
        out.append(v)
    return out


def party(mon80, base_stats, level, hp=None, status=0):
    """80 バイトの 1 匹を、手持ちの 100 バイトにする（残り 20 バイトの実数値も入れる）。"""
    d = decode(mon80)
    v = stat_values(base_stats, level, d['ivs'], d['evs'], d['pid'])
    hp = v[0] if hp is None else hp
    tail = struct.pack('<IBBHHHHHHH', status, level, 0, hp, v[0], v[1], v[2], v[3], v[4], v[5])
    assert len(tail) == 20, len(tail)
    return bytes(mon80[:SIZE_BOX]) + tail
