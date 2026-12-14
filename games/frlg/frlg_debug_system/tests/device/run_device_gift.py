"""実機: NPC に話しかけるとポケモンを 1 匹くれる（配布イベントの最小形）。

  python frlg_debug_system/tests/device/run_device_gift.py --obj 4 --box 5
  python frlg_debug_system/tests/device/run_device_gift.py --undo        （入れた 1 匹を消す）

流れ: 80 バイトのポケモンと飛び台を EWRAM へ送る → RamScript に
  「文章 → callasm（箱の空き枠に入れる）→ 文章」を仕込む → 話しかける。
RAM にしか書かないので、レポートを書かなければセーブには残らない。
"""
import argparse
import sys
import time
from pathlib import Path

SYS = Path(__file__).resolve().parents[2]
GAME = SYS.parent
sys.path[:0] = [str(SYS / 'tools' / 'installer'), str(GAME / 'scripts'), str(GAME / 'src')]
import me  # noqa: E402  主人公の名前（手元の data/me.json）
import boot  # noqa: E402
import box_ace  # noqa: E402
import device_walk as DW  # noqa: E402
import dex as D  # noqa: E402
import fastio  # noqa: E402
import gametext as T  # noqa: E402
import install_dex as ID  # noqa: E402
import install_gift as G  # noqa: E402
import install_once as ON  # noqa: E402
import objects as OBJ  # noqa: E402
import pokemon as P  # noqa: E402
import ramscript as RS  # noqa: E402
from dump_rom import fnv  # noqa: E402

TID, SID = 36768, 59891
KEEP_OUT = {1, 3, 12, 13, 14}
BEFORE = Path(__file__).resolve().parents[3] / 'data' / 'research' / 'save' / 'gift_dex_before.json'


def shot(io, name):
    import cv2
    p = GAME / 'logs' / 'npc'
    p.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(p / f'{name}.png'), io.src.frame())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--obj', type=int, default=4)
    ap.add_argument('--box', type=int, default=5)
    ap.add_argument('--species', type=int, default=151)
    ap.add_argument('--level', type=int, default=5)
    ap.add_argument('--nature', type=int, default=11)
    ap.add_argument('--text', default='うけとって\nくれるかい')
    ap.add_argument('--walk', action='store_true', help='その NPC のとなりまで歩く')
    ap.add_argument('--order', default='vh', choices=('vh', 'hv'))
    ap.add_argument('--dex', action='store_true', help='図鑑の旗も NPC のスクリプトから立てる')
    ap.add_argument('--repeat', action='store_true',
                    help='話しかけるたびに配る（既定は 1 回配ったら RamScript を消す）')
    ap.add_argument('--undo', action='store_true', help='入れた 1 匹を消して RamScript も戻す')
    a = ap.parse_args()
    if a.box in KEEP_OUT:
        raise SystemExit(f'箱 {a.box} は編集環境なので使わない')

    mon = P.make(a.species, a.level, TID, SID, nature=a.nature, shiny=True,
                 moves=[1, 0, 0, 0], pp=[35, 0, 0, 0], ot_name=T.encode(me.NAME, end=False))
    mod = G.build(box=a.box)
    io = box_ace.Io(note='配布イベント')
    try:
        h = boot.open_v2_module(io)
        storage = int.from_bytes(bytes(h.dump(G.STORAGE_PTR, 4)), 'little')
        print(f'ボックス置き場 {storage:08X}', flush=True)
        objs = OBJ.read_all(h)
        OBJ.show(objs)
        me = OBJ.player(objs)
        tgt = next((o for o in OBJ.npcs(objs) if o['id'] == a.obj), None)
        if a.undo:
            slot = int.from_bytes(bytes(h.dump(G.MARK, 4)), 'little')
            if 1 <= slot <= 30:
                addr = storage + 4 + ((a.box - 1) * 30 + slot - 1) * 80
                fastio.ensure(h)
                fastio.send(io, h, addr, bytes(80))
                print(f'  箱 {a.box} の {slot} 番目を空に戻した', flush=True)
            fastio.send(io, h, int.from_bytes(bytes(h.dump(RS.SB1PTR, 4)), 'little') + RS.OFF_SUM, bytes(8))
            print('  RamScript も消した', flush=True)
            if BEFORE.exists():
                import json
                was = json.loads(BEFORE.read_text(encoding='utf-8'))
                sb1 = int.from_bytes(bytes(h.dump(D.SB1PTR, 4)), 'little')
                sb2 = int.from_bytes(bytes(h.dump(D.SB2PTR, 4)), 'little')
                off, bit = D.bit_of(was['species'])
                spots = [('owned', sb2 + D.OWNED + off), ('seen', sb2 + D.SEEN + off),
                         ('seen1', sb1 + D.SEEN1 + off), ('seen2', sb1 + D.SEEN2 + off)]
                back = 0
                for key, addr in spots:
                    old_b = bytes(h.dump(addr, 1))
                    want = (old_b[0] | bit) if was[key] else (old_b[0] & ~bit & 0xFF)
                    if want != old_b[0]:
                        h.write(addr, bytes([want]), old_b)
                        back += 1
                print(f'  図鑑の旗を {back} か所もとに戻した', flush=True)
                BEFORE.unlink()
            h.exit()
            return 0

        fastio.ensure(h)
        fastio.send(io, h, G.BASE, mod)
        fastio.send(io, h, G.MON, mon)
        h.write(G.MARK, bytes(4), bytes(h.dump(G.MARK, 4)))
        asms = [G.BASE | 1]
        if a.dex:
            import json
            was = D.read(h, a.species)
            was['species'] = a.species
            BEFORE.parent.mkdir(parents=True, exist_ok=True)
            BEFORE.write_text(json.dumps(was, ensure_ascii=False), encoding='utf-8')
            print(f'  図鑑の前の状態 {was}（{BEFORE.name} に控えた）', flush=True)
            dmod = ID.build(a.species)
            fastio.send(io, h, ID.BASE, dmod)
            h.write(ID.MARK, bytes(4), bytes(h.dump(ID.MARK, 4)))
            if h.hash(ID.BASE, len(dmod)) != fnv(dmod):
                print('不合格: 図鑑の飛び台が合わない'); h.exit(); return 1
            asms.append(ID.BASE | 1)
        if not a.repeat:
            omod = ON.build()
            fastio.send(io, h, ON.BASE, omod)
            if h.hash(ON.BASE, len(omod)) != fnv(omod):
                print('不合格: 1 回きりの飛び台が合わない'); h.exit(); return 1
            asms.append(ON.BASE | 1)        # 配り終わったら RamScript を消す
        ok = (h.hash(G.BASE, len(mod)) == fnv(mod)) and (h.hash(G.MON, 80) == fnv(mon))
        print(f'飛び台 {len(mod)} バイトとポケモン 80 バイト: {"一致" if ok else "不一致"}', flush=True)
        if not ok:
            h.exit(); return 1
        sb1 = int.from_bytes(bytes(h.dump(RS.SB1PTR, 4)), 'little')
        script = RS.talk(sb1, text=a.text, asm=asms)
        ok, _ = RS.install(io, h, script, a.obj)
        if not ok:
            h.exit(); return 1
        h.exit(); time.sleep(1.0)
        boot.to_field(io, n=4)

        if a.walk:
            if me is None or tgt is None:
                print('歩けない（NPC か主人公が見つからない）', flush=True)
            else:
                here, pos = DW.approach(io, me, tgt, order=a.order)
                shot(io, 'gift0')
                if not here:
                    print(f'  立ち位置 {pos} が合っていないが、そのまま話しかけてみる', flush=True)
        io.pad.d.press('A', ms=120, wait=True); time.sleep(1.8)
        shot(io, 'gift1')
        for _ in range(3):
            io.pad.d.press('A', ms=120, wait=True); time.sleep(1.2)
        shot(io, 'gift2')

        h = boot.open_v2_module(io)
        slot = int.from_bytes(bytes(h.dump(G.MARK, 4)), 'little')
        print(f'入れた枠 {slot}', flush=True)
        if a.dex:
            n = int.from_bytes(bytes(h.dump(ID.MARK, 4)), 'little')
            print(f'図鑑: 旗を {n} か所立てた → {D.read(h, a.species)}', flush=True)
        if 1 <= slot <= 30:
            got = bytes(h.dump(storage + 4 + ((a.box - 1) * 30 + slot - 1) * 80, 80))
            d = P.decode(got)
            print(f'  種族 {d["species"]}／検査値 {"合う" if d["ok"] else "合わない"}'
                  f'／色違い {P.is_shiny(d["pid"], TID, SID)}', flush=True)
            good = (got == mon)
        else:
            good = False
        h.exit()
        print('合格' if good else '不合格')
        return 0 if good else 1
    finally:
        io.close()


if __name__ == '__main__':
    sys.exit(main())
