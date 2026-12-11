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
