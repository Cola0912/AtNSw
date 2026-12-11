"""いまのマップに出ている NPC（gObjectEvents）を読む。

エミュレーターで確かめた並び（1 個 0x24 バイト、16 個）:
  +0  はたらいているか（bit0）
  +5  見た目  +6 動き方  +8 NPC 番号（local id、主人公は 0xFF）
  +9  マップ番号  +10 マップ組
  +0x0C 置かれた場所  +0x10 いまの場所  +0x14 ひとつ前の場所（どれも実際の位置 +7）
  gObjectEvents = 0x02036D68（switch_jp_fr）
"""
import struct

BASE = 0x02036D68
SIZE = 0x24
COUNT = 16
PLAYER = 0xFF


def parse(raw, i=0):
    o = i * SIZE
    return {
        'active': raw[o] & 1,
        'graphics': raw[o + 5],
        'movement': raw[o + 6],
        'id': raw[o + 8],
        'map_num': raw[o + 9],
        'map_group': raw[o + 10],
        'x': struct.unpack_from('<h', raw, o + 0x10)[0] - 7,
        'y': struct.unpack_from('<h', raw, o + 0x12)[0] - 7,
    }


def read_all(h, count=8):
    """v2 で gObjectEvents を読む（1 個につき 16 バイトだけ読む）"""
    out = []
    for i in range(count):
        raw = bytes(h.dump(BASE + i * SIZE, 20))
        out.append(parse(raw))
    return out


def player(objs):
    for o in objs:
        if o['active'] and o['id'] == PLAYER:
            return o
    return None


def npcs(objs):
    return [o for o in objs if o['active'] and o['id'] != PLAYER]


def nearest(objs):
    """主人公のとなりにいちばん近い NPC"""
    p = player(objs)
    if p is None:
        return None
    cs = npcs(objs)
    if not cs:
        return None
    return min(cs, key=lambda o: abs(o['x'] - p['x']) + abs(o['y'] - p['y']))


def show(objs, log=print):
    p = player(objs)
    if p:
        log(f'  主人公 ({p["x"]},{p["y"]}) マップ {p["map_group"]}-{p["map_num"]}')
    for o in npcs(objs):
        d = (abs(o['x'] - p['x']) + abs(o['y'] - p['y'])) if p else -1
        log(f'  NPC {o["id"]:2d} 見た目 {o["graphics"]:02X} ({o["x"]},{o["y"]}) 距離 {d}')
