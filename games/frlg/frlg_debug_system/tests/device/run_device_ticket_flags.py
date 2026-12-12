"""実機: ふしぎなおくりもので配られたチケット 2 枚を受け取った状態にする（RAM だけ。残すにはレポート）。

  python frlg_debug_system/tests/device/run_device_ticket_flags.py [--dry]

2026-12-13 ユーザー「配信のフラグも用意して。不思議なおくりもののカードとか」。

立てる旗（pokefirered include/constants/flags.h、SaveBlock1+0x0EE0 からのビット列）:
  0x839 FLAG_SYS_MYSTERY_GIFT_ENABLED   … タイトル画面に「ふしぎなおくりもの」が出る（アンケートで合言葉を入れたのと同じ）
  0x84A FLAG_ENABLE_SHIP_NAVEL_ROCK     … クチバの港でシーギャロップ号が へそのいわ に行く
  0x84B FLAG_ENABLE_SHIP_BIRTH_ISLAND   … 同じく たんじょうのしま
  0x2A7 FLAG_RECEIVED_AURORA_TICKET     … ふしぎなカードの「受け取った」旗
  0x2A8 FLAG_RECEIVED_MYSTIC_TICKET
だいじなもの（SaveBlock1+0x03B8、30 枠 × (道具 u16, 数 u16 ^ 暗号の鍵の下 16 ビット)）に
  370 ITEM_MYSTIC_TICKET（しんぴのチケット）、371 ITEM_AURORA_TICKET（オーロラチケット）を 1 枚ずつ足す。
暗号の鍵（SaveBlock2+0xF20）は読むだけ。書かない（memory: バイナリエディタ環境を死守）。

ふしぎなカード本体（SaveBlock1+0x3120〜）は書かない。ゲームはカードを正しいと認めるのに RamScript（SaveBlock1+0x361C〜）も
正しいことを求める（pokefirered mystery_gift.c ValidateSavedWonderCard → ValidateRamScript）。そこには v2 エディタが
入っていて、正しい形にすると配達員に話しかけたとき v2 を台本として実行してしまう（scrcmd.c trywondercardscript）。

へそのいわ・たんじょうのしまの伝説は FLAG_FOUGHT_* を立てないので、行けば実際に出会える。
"""
import argparse
import sys
from pathlib import Path

SYS = Path(__file__).resolve().parents[2]
GAME = SYS.parent
sys.path[:0] = [str(SYS / 'tools' / 'installer'), str(GAME / 'scripts'), str(GAME / 'src')]

SB1PTR, SB2PTR = 0x03004238, 0x0300423C
FLAGS = 0x0EE0
KEYITEMS, KEY_SLOTS = 0x03B8, 30
ENC_KEY = 0xF20
BADGE1, BADGES_NOW = 0x820, 4
WANT_FLAGS = [0x839, 0x84A, 0x84B, 0x2A7, 0x2A8]
TICKETS = [370, 371]
KEY_ITEM_IDS = range(259, 375)      # だいじなもの（pokefirered items.h ITEM_MACH_BIKE 259 〜 ITEM_SAPPHIRE 374）


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--dry', action='store_true')
    a = ap.parse_args()
    import boot
    import box_ace
    import env_check
    from hexpad2_io import Hexpad2
    io = box_ace.Io(note='チケットの旗')
    try:
        try:
            h = Hexpad2(io); h.read()
        except Exception:
            h = boot.open_v2_module(io)
        if not env_check.check(h):
            print('環境に気になる所があるので書かない'); h.exit(); return 1
        sb1 = int.from_bytes(h.dump(SB1PTR, 4), 'little')
        sb2 = int.from_bytes(h.dump(SB2PTR, 4), 'little')
        base = sb1 + FLAGS
        badge = h.dump(base + (BADGE1 >> 3), 1)[0]
        print(f'SaveBlock1 {sb1:08X}、バッジの旗の 1 バイト = {badge:02X}', flush=True)
        if badge != (1 << BADGES_NOW) - 1:
            print('バッジの旗が合わない。番地が違うかもしれないので書かない'); h.exit(); return 1
        key = int.from_bytes(h.dump(sb2 + ENC_KEY, 4), 'little') & 0xFFFF
        pocket = bytes(h.dump(sb1 + KEYITEMS, KEY_SLOTS * 4))
        slots = [(int.from_bytes(pocket[i:i + 2], 'little'), int.from_bytes(pocket[i + 2:i + 4], 'little') ^ key)
                 for i in range(0, len(pocket), 4)]
        items = [(it, q) for it, q in slots if it]
        print(f'だいじなもの {len(items)} 個: {items}', flush=True)
        if not items or any(it not in KEY_ITEM_IDS or q != 1 for it, q in items) or any(slots[i][0] == 0 and slots[i + 1][0]
                                                                                   for i in range(KEY_SLOTS - 1)):
            print('だいじなものの並びが思っていた形と違う（番地か鍵が違うかもしれない）ので書かない'); h.exit(); return 1
        add = [t for t in TICKETS if t not in [it for it, _ in items]]
        writes = []
        for n, t in enumerate(add):
            i = len(items) + n
            off = sb1 + KEYITEMS + i * 4
            # 空き枠も数の欄は 0 ^ 鍵（2026-12-13 実機で 0000AB63 を見た）
            writes.append((off, t.to_bytes(2, 'little') + (1 ^ key).to_bytes(2, 'little'),
                           bytes(2) + (0 ^ key).to_bytes(2, 'little')))
        flag_bytes = {}
        for f in WANT_FLAGS:
            flag_bytes[f >> 3] = flag_bytes.get(f >> 3, 0) | (1 << (f & 7))
        for idx, bits in sorted(flag_bytes.items()):
            old = h.dump(base + idx, 1)[0]
            if old | bits != old:
                writes.append((base + idx, bytes([old | bits]), bytes([old])))
            print(f'  旗 {idx * 8:03X}〜{idx * 8 + 7:03X}: {old:02X} → {old | bits:02X}', flush=True)
        print(f'足すチケット {add}、書く所 {len(writes)}', flush=True)
        if a.dry:
            h.exit(); return 0
        for addr, new, old in writes:
            cur = bytes(h.dump(addr, len(new)))
            if cur != old:
                raise SystemExit(f'{addr:08X} が書く前と違う（{cur.hex()}）。止める')
            h.write(addr, new, old=old)
            if bytes(h.dump(addr, len(new))) != new:
                raise SystemExit('読み直したものが違う')
        print('チケット 2 枚と旗を入れた。残すにはレポートを書く', flush=True)
        h.exit()
    finally:
        io.close()
    return 0


if __name__ == '__main__':
    sys.exit(main())
