"""道具を 999 個にする（v2 経由、RAM のみ。残すならレポートが要る）。

2026-12-14 ユーザー「全アイテムを 999 にして。わざマシンも」。

FRLG の袋は 1 つの欄に 999 個まで入る（item.c AddBagItem の上限 999、袋の画面も 3 けた）。
ただし欄の数は決まっている（global.h）:
  どうぐ 42・たいせつなもの 30・ボール 13・わざマシン 58・きのみ 43・パソコン 30
ふつうの道具（どうぐのポケットに入る物）は 139 種類あり、袋 42 ＋ パソコン 30 = 72 欄に入りきらない。
そこで ITEMS_BAG（袋）と ITEMS_PC（パソコン）に入れる物を決めて、残りは入れない。

  ボール      … 12 種類ぜんぶ 999
  きのみ      … 43 種類ぜんぶ 999
  わざマシン  … 01〜50 を 999。ひでんマシンは持っている物をそのまま（個数の無い大事な道具）
  たいせつなもの … 触らない（ストーリーの進み方が変わるため）
  どうぐ      … ITEMS_BAG の 42 種類を 999
  パソコン    … いま袋・パソコンにあって ITEMS_BAG に無い物を先に（999 にして）、空いた欄に ITEMS_PC を 999

場所（ROM 0x0809D058 SetBagPocketsPointers を読んで確かめた。英語版と同じ）:
  gSaveBlock1Ptr 0x03004238。SB1+0x298 パソコン、+0x310 どうぐ、+0x3B8 たいせつ、+0x430 ボール、+0x464 わざマシン、+0x54C きのみ
  1 欄 4 バイト（道具の番号 u16・個数 u16）。袋の個数は SB2+0xF20（暗号の鍵）の下 16 ビットと XOR。パソコンは XOR しない。
  暗号の鍵は読むだけ（書かない）。

書く前に、いまの中身を読んで「番号がそのポケットの道具か・個数が 999 以下か」を確かめ、合わなければ書かずに止まる。

  python frlg_debug_system/tools/installer/give_items.py            # 入れる物の一覧（実機に触らない）
  python frlg_debug_system/tools/installer/give_items.py --read     # 実機の袋を読んで、書いた後の形を見せる
  python frlg_debug_system/tools/installer/give_items.py --write    # 実際に書く（パソコンの前で。先にレポート）
"""
import argparse
import json
import struct
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
GAME = HERE.parents[2]
sys.path[:0] = [str(HERE), str(GAME / 'scripts'), str(GAME / 'src')]

SB1_PTR, SB2_PTR = 0x03004238, 0x0300423C
KEY_OFF = 0xF20
POCKETS = {  # 名前: (SB1 からの位置, 欄の数, 個数を XOR するか, items.json のポケット)
    'pc':      (0x298, 30, False, None),
    'items':   (0x310, 42, True, 'POCKET_ITEMS'),
    'key':     (0x3B8, 30, True, 'POCKET_KEY_ITEMS'),
    'balls':   (0x430, 13, True, 'POCKET_POKE_BALLS'),
    'tm':      (0x464, 58, True, 'POCKET_TM_CASE'),
    'berries': (0x54C, 43, True, 'POCKET_BERRY_POUCH'),
}
SPAN = (0x298, 0x54C + 43 * 4)          # 読み書きする範囲（パソコン〜きのみ）
MAX = 999

# 袋（どうぐのポケット 42 欄）
ITEMS_BAG = [
    'FULL_RESTORE', 'MAX_POTION', 'HYPER_POTION', 'FULL_HEAL', 'MAX_REVIVE', 'REVIVE', 'MAX_ELIXIR', 'ELIXIR',
    'MAX_ETHER', 'SACRED_ASH',
    'RARE_CANDY', 'PP_MAX', 'PP_UP', 'HP_UP', 'PROTEIN', 'IRON', 'CALCIUM', 'ZINC', 'CARBOS',
    'MAX_REPEL', 'ESCAPE_ROPE',
    'FIRE_STONE', 'WATER_STONE', 'THUNDER_STONE', 'LEAF_STONE', 'MOON_STONE', 'SUN_STONE',
    'KINGS_ROCK', 'METAL_COAT', 'DRAGON_SCALE', 'UP_GRADE', 'DEEP_SEA_TOOTH', 'DEEP_SEA_SCALE',
    'LEFTOVERS', 'LUCKY_EGG', 'EXP_SHARE', 'AMULET_COIN', 'EVERSTONE', 'SOOTHE_BELL', 'CHOICE_BAND',
    'FOCUS_BAND', 'SCOPE_LENS',
]
# パソコン（30 欄。いま持っていて袋に入らない物を先に入れ、空いた所へこの順で）
ITEMS_PC = [
    'POTION', 'SUPER_POTION', 'ANTIDOTE', 'PARALYZE_HEAL', 'AWAKENING', 'BURN_HEAL', 'ICE_HEAL', 'ETHER',
    'SUPER_REPEL', 'REPEL',
    'X_ATTACK', 'X_DEFEND', 'X_SPEED', 'X_SPECIAL', 'X_ACCURACY', 'DIRE_HIT', 'GUARD_SPEC',
    'QUICK_CLAW', 'SHELL_BELL', 'LIGHT_BALL', 'THICK_CLUB', 'METAL_POWDER', 'LUCKY_PUNCH', 'STICK',
    'MENTAL_HERB', 'WHITE_HERB', 'MACHO_BRACE', 'BRIGHT_POWDER', 'HEART_SCALE', 'POKE_DOLL',
]


def item_table():
    items = json.load(open(GAME / 'sources/pokefirered/src/data/items.json', encoding='utf-8'))['items']
    by_id = {i: it for i, it in enumerate(items)}
    by_name = {it['itemId'][5:]: i for i, it in enumerate(items) if it['itemId'] != 'ITEM_NONE'}
    return by_id, by_name


def decode(span, key):
    """読んだ範囲 → {ポケット: [(番号, 個数), …]}（空き欄も 0,0 で残す）"""
    out = {}
    for name, (off, n, enc, _) in POCKETS.items():
        rows = []
        for k in range(n):
            iid, q = struct.unpack_from('<HH', span, off - SPAN[0] + 4 * k)
            if enc and iid:
                q ^= key & 0xFFFF
            rows.append((iid, q if iid else 0))
        out[name] = rows
    return out


def check(pockets, by_id):
    errs = []
    for name, rows in pockets.items():
        want = POCKETS[name][3]
        for k, (iid, q) in enumerate(rows):
            if not iid:
                continue
            it = by_id.get(iid)
            if it is None or it['itemId'] == 'ITEM_NONE':
                errs.append(f'{name}[{k}] 番号 {iid} は道具ではない')
            elif want and it['pocket'] != want:
                errs.append(f"{name}[{k}] {it['itemId']} は {want} の道具ではない")
            if q == 0 or q > MAX:
                errs.append(f'{name}[{k}] 個数 {q} がおかしい（暗号の鍵か場所が違う？）')
    return errs


def plan(pockets, by_id, by_name):
    """書いた後の形を作る"""
    new = {}
    have = {name: [iid for iid, _ in rows if iid] for name, rows in pockets.items()}
    new['key'] = pockets['key']                                      # 触らない
    balls = sorted(i for i, it in by_id.items() if it['pocket'] == 'POCKET_POKE_BALLS' and it['itemId'] != 'ITEM_NONE')
    berries = sorted(i for i, it in by_id.items() if it['pocket'] == 'POCKET_BERRY_POUCH' and it['itemId'] != 'ITEM_NONE')
    tms = sorted(i for i, it in by_id.items() if it['itemId'][5:7] == 'TM' and it['itemId'][7:].isdigit())
    hms = sorted(i for i in have['tm'] if by_id[i]['itemId'][5:7] == 'HM')
    new['balls'] = [(i, MAX) for i in balls]
    new['berries'] = [(i, MAX) for i in berries]
    new['tm'] = [(i, MAX) for i in tms] + [(i, 1) for i in hms]
    bag = [by_name[n] for n in ITEMS_BAG]
    assert len(bag) <= 42 and len(set(bag)) == len(bag)
    new['items'] = [(i, MAX) for i in bag]
    left = [i for i in dict.fromkeys(have['items'] + have['pc']) if i not in bag]   # いま持っていて袋に入らない物
    pc = left + [by_name[n] for n in ITEMS_PC if by_name[n] not in bag and by_name[n] not in left]
    if len(left) > 30:
        raise SystemExit(f'いま持っている物だけでパソコンの 30 欄を超える（{len(left)}）')
    new['pc'] = [(i, MAX) for i in pc[:30]]
    for name, (off, n, enc, _) in POCKETS.items():
        rows = new[name]
        assert len(rows) <= n, name
        new[name] = rows + [(0, 0)] * (n - len(rows))
    return new


def encode(pockets, key, old_span):
    span = bytearray(old_span)
    for name, (off, n, enc, _) in POCKETS.items():
        for k, (iid, q) in enumerate(pockets[name]):
            if iid and enc:
                q ^= key & 0xFFFF
            elif not iid:
                q = 0
            struct.pack_into('<HH', span, off - SPAN[0] + 4 * k, iid, q)
    return bytes(span)


def show(pockets, by_id, title):
    print(title)
    for name, rows in pockets.items():
        xs = [f"{by_id[i]['english']}×{q}" for i, q in rows if i]
        print(f'  {name:8s} {len(xs):2d} 種類: ' + ', '.join(xs))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--read', action='store_true', help='実機の袋を読んで、書いた後の形を見せる')
    ap.add_argument('--write', action='store_true', help='実際に書く（パソコンの前で、レポートを書いてから）')
    a = ap.parse_args()
    by_id, by_name = item_table()
    if not (a.read or a.write):
        empty = {name: [(0, 0)] * n for name, (_, n, _, _) in POCKETS.items()}
        show(plan(empty, by_id, by_name), by_id, '入れる物（いま持っている物は読まないので、実機ではパソコンの中身が変わる）')
        return 0

    import boot
    import box_ace
    import fastio
    io = box_ace.Io(note='道具 999')
    try:
        h = boot.open_v2_module(io)
        sb1 = int.from_bytes(h.dump(SB1_PTR, 4), 'little')
        sb2 = int.from_bytes(h.dump(SB2_PTR, 4), 'little')
        key = int.from_bytes(h.dump(sb2 + KEY_OFF, 4), 'little')     # 読むだけ
        addr = sb1 + SPAN[0]
        old = h.dump(addr, SPAN[1] - SPAN[0])
        cur = decode(old, key)
        errs = check(cur, by_id)
        show(cur, by_id, f'いまの中身（SB1 {sb1:08X}）')
        if errs:
            print('読んだ中身が袋の形になっていないので書かない:\n  ' + '\n  '.join(errs[:20]))
            h.exit()
            return 1
        new = plan(cur, by_id, by_name)
        show(new, by_id, '書いた後')
        data = encode(new, key, old)
        assert decode(data, key)['key'] == cur['key']
        if not a.write:
            print('（--write を付けると実機に書く）')
            h.exit()
            return 0
        backup = GAME / 'logs' / f'bag_before_{sb1:08X}.bin'
        backup.write_bytes(old)
        print(f'元の中身を {backup} に残した（戻すときはこれを同じ場所へ書く）')
        ok = fastio.send_sparse(io, h, addr, data, old)
        print('ハッシュ:' + ('一致' if ok else '不一致'))
        h.exit()
        return 0 if ok else 1
    finally:
        io.close()


if __name__ == '__main__':
    sys.exit(main())
