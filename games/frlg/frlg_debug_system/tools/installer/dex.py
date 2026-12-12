"""図鑑（見た・捕まえた）の旗を立てる。

本物のセーブ（switch_jp_fr_74-20.sav）から割り出した置き場所:
  SaveBlock2+0x18  図鑑の構造体（+0 並び順 / +1 表示 / +2 全国図鑑の合図 0xDA）
  SaveBlock2+0x28  捕まえた（52 バイト、種族番号-1 のビット）
  SaveBlock2+0x5C  見た
  SaveBlock1+0x05F8 見た（控え 1）
  SaveBlock1+0x3A18 見た（控え 2）
「見た」は 3 か所が揃っていないとゲームが不正とみなすので、必ず 3 つとも立てる。
"""
SB1PTR, SB2PTR = 0x03004238, 0x0300423C
DEX = 0x18
OWNED, SEEN = DEX + 0x10, DEX + 0x44        # SaveBlock2 から
SEEN1, SEEN2 = 0x05F8, 0x3A18               # SaveBlock1 から
FLAGS = 52


def bit_of(species):
    if not 1 <= species <= FLAGS * 8:
        raise ValueError(f'種族番号が範囲外: {species}')
    return (species - 1) // 8, 1 << ((species - 1) % 8)


def places(sb1, sb2, species, seen=True, owned=True):
    """(番地, ビット) の一覧"""
    off, bit = bit_of(species)
    out = []
    if owned:
        out.append((sb2 + OWNED + off, bit))
    if seen:
        out += [(sb2 + SEEN + off, bit), (sb1 + SEEN1 + off, bit), (sb1 + SEEN2 + off, bit)]
    return out


def register(h, species, seen=True, owned=True, log=print):
    """v2 で旗を立てる（1 バイトずつ、元の値を確かめながら）"""
    sb1 = int.from_bytes(bytes(h.dump(SB1PTR, 4)), 'little')
    sb2 = int.from_bytes(bytes(h.dump(SB2PTR, 4)), 'little')
    done = 0
    for addr, bit in places(sb1, sb2, species, seen, owned):
        old = bytes(h.dump(addr, 1))
        if old[0] & bit:
            continue
        h.write(addr, bytes([old[0] | bit]), old)
        done += 1
    log(f'  図鑑: 種族 {species} の旗を {done} か所立てた')
    return done


def read(h, species):
    sb1 = int.from_bytes(bytes(h.dump(SB1PTR, 4)), 'little')
    sb2 = int.from_bytes(bytes(h.dump(SB2PTR, 4)), 'little')
    off, bit = bit_of(species)
    return {
        'owned': bool(h.dump(sb2 + OWNED + off, 1)[0] & bit),
        'seen': bool(h.dump(sb2 + SEEN + off, 1)[0] & bit),
        'seen1': bool(h.dump(sb1 + SEEN1 + off, 1)[0] & bit),
        'seen2': bool(h.dump(sb1 + SEEN2 + off, 1)[0] & bit),
    }


# ---------------------------------------------------------------- まとめて埋める
def mask(upto=151):
    """1〜upto のビットを立てた並び（先頭から必要なバイト数だけ）"""
    if not 1 <= upto <= FLAGS * 8:
        raise ValueError(f'種族番号が範囲外: {upto}')
    n = (upto + 7) // 8
    out = bytearray(b'\xff' * n)
    r = upto % 8
    if r:
        out[-1] = (1 << r) - 1
    return bytes(out)


def regions(h):
    """図鑑の旗の置き場所 4 つ。(名前, 番地)"""
    sb1 = int.from_bytes(bytes(h.dump(SB1PTR, 4)), 'little')
    sb2 = int.from_bytes(bytes(h.dump(SB2PTR, 4)), 'little')
    return [('捕まえた', sb2 + OWNED), ('見た', sb2 + SEEN),
            ('見た控え1', sb1 + SEEN1), ('見た控え2', sb1 + SEEN2)]


def counts(h, upto=151):
    """4 か所それぞれ、1〜upto のうち何匹分の旗が立っているか"""
    n = (upto + 7) // 8
    m = mask(upto)
    out = {}
    for name, addr in regions(h):
        cur = bytes(h.dump(addr, n))
        out[name] = sum(bin(c & k).count('1') for c, k in zip(cur, m))
    return out


def snapshot(h, upto=151):
    """戻せるように、書く前の生のバイトを控える"""
    n = (upto + 7) // 8
    return {name: bytes(h.dump(addr, n)).hex() for name, addr in regions(h)}


def fill(h, upto=151, log=print):
    """1〜upto を 4 か所すべてで「見た」「捕まえた」にする。立っている旗は触らない。"""
    m = mask(upto)
    total = 0
    for name, addr in regions(h):
        old = bytes(h.dump(addr, len(m)))
        new = bytes(o | k for o, k in zip(old, m))
        if new == old:
            log(f'  {name} {addr:08X}: すでに全部立っている')
            continue
        if not h.write(addr, new, old):
            raise RuntimeError(f'{name} {addr:08X} に書けたか確かめられない')
        add = sum(bin((o ^ n_) & 0xFF).count('1') for o, n_ in zip(old, new))
        log(f'  {name} {addr:08X}: {add} 匹分を足した')
        total += add
    return total


def restore(h, was, upto=151, log=print):
    """snapshot で控えた生のバイトに戻す"""
    n = (upto + 7) // 8
    for name, addr in regions(h):
        want = bytes.fromhex(was[name])
        if len(want) != n:
            raise ValueError(f'{name} の控えの長さが違う: {len(want)}')
        cur = bytes(h.dump(addr, n))
        if cur == want:
            log(f'  {name} {addr:08X}: すでに元のまま')
            continue
        if not h.write(addr, want, cur):
            raise RuntimeError(f'{name} {addr:08X} に書けたか確かめられない')
        log(f'  {name} {addr:08X}: 元に戻した')


# ------------------------------------------------- ゲーム本来の数え上げで確かめる
# switch_jp_fr の ROM から（docs/addresses.md）
GET_KANTO_COUNT = 0x0808C2DC      # GetKantoPokedexCount(caseId) 種族 1〜151 を数える
GET_NATIONAL_COUNT = 0x0808C28C   # GetNationalPokedexCount(caseId)
GET_FLAG = 0x0808C274             # GetSetPokedexFlag(全国図鑑番号, caseId)
F_GET_SEEN, F_GET_CAUGHT, F_SET_SEEN, F_SET_CAUGHT = 0, 1, 2, 3


def kanto_count(h):
    """ゲーム自身に数えさせる。(見た, 捕まえた)

    GetSetPokedexFlag は「捕まえた」を返すとき、SB2 の捕まえた・見たと
    SB1 の控え 2 つが全部そろっていることまで確かめる。つまりこの数が 151 なら
    4 か所が矛盾なく立っている。
    """
    return (h.call(GET_KANTO_COUNT, r0=F_GET_SEEN),
            h.call(GET_KANTO_COUNT, r0=F_GET_CAUGHT))
