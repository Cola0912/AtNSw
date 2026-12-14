"""配布ポケモンをパソコンの箱に入れる（v2 経由、RAM のみ。残すならレポートが要る）。

  python frlg_debug_system/tools/installer/give_mon.py --species 151 --level 5 --box 5 --shiny
  python frlg_debug_system/tools/installer/give_mon.py ... --write      （実際に書く）

守ること（メモリの約束）
  箱 1・3・12・13・14 は編集環境なので触らない。空いている枠にしか書かない。
"""
import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
GAME = ROOT.parent
sys.path[:0] = [str(Path(__file__).parent), str(GAME / 'scripts'), str(GAME / 'src')]
import me  # noqa: E402  主人公の名前（手元の data/me.json）
import pokemon as P  # noqa: E402
from dump_rom import fnv  # noqa: E402

STORAGE_PTR = 0x03004240
SLOT, PER_BOX = 80, 30
KEEP_OUT = {1, 3, 4, 12, 13, 14}        # 1 から数えた箱の番号（4 は汎用コード用フシギダネの箱。2026-12-12 から）
TID, SID = 36768, 59891


def slot_addr(storage, box, slot):
    """box・slot は 1 から数える"""
    return storage + 4 + ((box - 1) * PER_BOX + (slot - 1)) * SLOT


def empty_slots(h, storage, box, count=PER_BOX):
    """空（80 バイトぜんぶ 0）の枠を探す"""
    zero = fnv(bytes(SLOT))
    out = []
    for s in range(1, count + 1):
        if h.hash(slot_addr(storage, box, s), SLOT) == zero:
            out.append(s)
    return out


def put(io, h, raw, box, slot, log=print):
    import fastio
    if box in KEEP_OUT:
        raise SystemExit(f'箱 {box} は編集環境なので触らない')
    storage = int.from_bytes(h.dump(STORAGE_PTR, 4), 'little')
    addr = slot_addr(storage, box, slot)
    if h.hash(addr, SLOT) != fnv(bytes(SLOT)):
        raise SystemExit(f'箱 {box} の {slot} 番目は空ではない')
    log(f'  ボックス置き場 {storage:08X} → 箱 {box} の {slot} 番目 {addr:08X}')
    fastio.ensure(h)
    fastio.send(io, h, addr, raw, log=log)
    ok = h.hash(addr, SLOT) == fnv(raw)
    log('  ハッシュ:' + ('一致' if ok else '不一致'))
    return ok


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--species', type=int, required=True)
    ap.add_argument('--level', type=int, default=5)
    ap.add_argument('--nature', type=int)
    ap.add_argument('--shiny', action='store_true')
    ap.add_argument('--moves', default='')
    ap.add_argument('--box', type=int, default=5)
    ap.add_argument('--slot', type=int, default=0, help='0 なら空いている先頭')
    ap.add_argument('--name', default='', help='ニックネーム（日本語）')
    ap.add_argument('--ot', default=me.NAME)
    ap.add_argument('--write', action='store_true', help='実際に書く（既定は作って見せるだけ）')
    ap.add_argument('--dex', action='store_true', help='図鑑の「見た・捕まえた」も立てる')
    a = ap.parse_args()

    import gametext as T
    moves = [int(x) for x in a.moves.split(',') if x] or [0, 0, 0, 0]
    raw = P.make(a.species, a.level, TID, SID, nature=a.nature, shiny=a.shiny,
                 moves=moves, ot_name=T.encode(a.ot, end=False),
                 nickname=T.encode(a.name, end=False) if a.name else bytes(10))
    d = P.decode(raw)
    print(f"種族 {d['species']}／Lv {a.level}（経験 {d['exp']}）／性格 {P.NATURES[P.nature_of(d['pid'])]}"
          f"／色違い {'はい' if P.is_shiny(d['pid'], TID, SID) else 'いいえ'}／PID {d['pid']:08X}")
    print(f'  80 バイト: {raw[:16].hex(" ")} …')
    if not a.write:
        print('（--write を付けると実機に書く）')
        return 0

    import boot
    import box_ace
    io = box_ace.Io(note='配布ポケモン')
    try:
        h = boot.open_v2_module(io)
        storage = int.from_bytes(h.dump(STORAGE_PTR, 4), 'little')
        slot = a.slot or (empty_slots(h, storage, a.box, 10) or [0])[0]
        if not slot:
            raise SystemExit(f'箱 {a.box} に空きが見つからない')
        ok = put(io, h, raw, a.box, slot)
        if ok and a.dex:
            import dex as D
            D.register(h, a.species)
        h.exit()
        return 0 if ok else 1
    finally:
        io.close()


if __name__ == '__main__':
    sys.exit(main())
