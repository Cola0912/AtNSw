"""実機: ゲーム本来の givemon（命令 0x79）で NPC にポケモンを配らせる。

  python frlg_debug_system/tests/device/run_device_givemon.py --obj 4 --species 25 --level 5
  python frlg_debug_system/tests/device/run_device_givemon.py --undo

自前の gift_mon との違い:
  - 手持ちが空いていれば手持ちへ、満杯なら開いているボックスへ（ゲーム任せ）
  - 図鑑の「見た」「捕まえた」も自動で立つ
  - そのかわり性格値はゲームが決めるので、色違い・性格・個体値は選べない
RAM にしか書かないので、レポートを書かなければセーブには残らない。
"""
import argparse
import json
import sys
import time
from pathlib import Path

SYS = Path(__file__).resolve().parents[2]
GAME = SYS.parent
sys.path[:0] = [str(SYS / 'tools' / 'installer'), str(GAME / 'scripts'), str(GAME / 'src')]
import boot  # noqa: E402
import box_ace  # noqa: E402
import device_walk as DW  # noqa: E402
import dex as D  # noqa: E402
import fastio  # noqa: E402
import install_once as ON  # noqa: E402
import objects as OBJ  # noqa: E402
import pokemon as P  # noqa: E402
import ramscript as RS  # noqa: E402
from dump_rom import fnv  # noqa: E402

TID, SID = 36768, 59891
BEFORE = GAME / 'data' / 'research' / 'save' / 'givemon_before.json'


def shot(io, name):
    import cv2
    p = GAME / 'logs' / 'npc'
    p.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(p / f'{name}.png'), io.src.frame())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--obj', type=int, default=4)
    ap.add_argument('--species', type=int, default=25)
    ap.add_argument('--level', type=int, default=5)
    ap.add_argument('--text', default='ポケモンを\nあげよう')
    ap.add_argument('--walk', action='store_true')
    ap.add_argument('--order', default='vh', choices=('vh', 'hv'))
    ap.add_argument('--undo', action='store_true', help='増えた 1 匹と図鑑を元に戻す')
    a = ap.parse_args()

    io = box_ace.Io(note='ゲーム本来の givemon')
    try:
        h = boot.open_v2_module(io)
        if a.undo:
            if not BEFORE.exists():
                print('控えが無いので何もしない'); h.exit(); return 0
            was = json.loads(BEFORE.read_text(encoding='utf-8'))
            now = h.dump(RS.PARTY_COUNT, 1)[0]
            print(f'手持ち {now} → {was["count"]} に戻す', flush=True)
            fastio.ensure(h)
            for i in range(was['count'], now):
                fastio.send(io, h, RS.PARTY + i * 100, bytes(100))
            if now != was['count']:
                h.write(RS.PARTY_COUNT, bytes([was['count']]), bytes([now]))
            sb1 = int.from_bytes(bytes(h.dump(D.SB1PTR, 4)), 'little')
            sb2 = int.from_bytes(bytes(h.dump(D.SB2PTR, 4)), 'little')
            off, bit = D.bit_of(was['species'])
            back = 0
            for key, addr in (('owned', sb2 + D.OWNED + off), ('seen', sb2 + D.SEEN + off),
                              ('seen1', sb1 + D.SEEN1 + off), ('seen2', sb1 + D.SEEN2 + off)):
                old = bytes(h.dump(addr, 1))
                want = (old[0] | bit) if was[key] else (old[0] & ~bit & 0xFF)
                if want != old[0]:
                    h.write(addr, bytes([want]), old); back += 1
            print(f'  図鑑の旗を {back} か所もとに戻した', flush=True)
            fastio.send(io, h, int.from_bytes(bytes(h.dump(RS.SB1PTR, 4)), 'little') + RS.OFF_SUM, bytes(8))
            BEFORE.unlink()
            h.exit(); return 0

        objs = OBJ.read_all(h)
        OBJ.show(objs)
        me = OBJ.player(objs)
        tgt = next((o for o in OBJ.npcs(objs) if o['id'] == a.obj), None)
        n0 = h.dump(RS.PARTY_COUNT, 1)[0]
        was = D.read(h, a.species)
        was.update(count=n0, species=a.species)
        print(f'手持ち {n0} 匹／図鑑 {D.read(h, a.species)}', flush=True)
        if n0 >= 6:
            print('手持ちが満杯なのでボックスに入る。この試験は手持ちが空いているときに行う')
            h.exit(); return 1
        BEFORE.parent.mkdir(parents=True, exist_ok=True)
        BEFORE.write_text(json.dumps(was, ensure_ascii=False), encoding='utf-8')

        fastio.ensure(h)
        omod = ON.build()
        fastio.send(io, h, ON.BASE, omod)
        if h.hash(ON.BASE, len(omod)) != fnv(omod):
            print('不合格: 1 回きりの飛び台が合わない'); h.exit(); return 1
        h.write(RS.SPECIAL_VAR_RESULT, bytes(2), bytes(h.dump(RS.SPECIAL_VAR_RESULT, 2)))
        sb1 = int.from_bytes(bytes(h.dump(RS.SB1PTR, 4)), 'little')
        script = RS.talk(sb1, text=a.text, asm=[RS.givemon(a.species, a.level), ON.BASE | 1])
        ok, _ = RS.install(io, h, script, a.obj)
        if not ok:
            h.exit(); return 1
        h.exit(); time.sleep(1.0)
        boot.to_field(io, n=4)

        if a.walk and me is not None and tgt is not None:
            here, pos = DW.approach(io, me, tgt, order=a.order)
            if not here:
                print(f'  立ち位置 {pos} が合っていないが、そのまま話しかけてみる', flush=True)
        io.pad.d.press('A', ms=120, wait=True); time.sleep(1.8)
        shot(io, 'give1')
        for _ in range(4):
            io.pad.d.press('A', ms=120, wait=True); time.sleep(1.2)
        shot(io, 'give2')

        h = boot.open_v2_module(io)
        res = int.from_bytes(bytes(h.dump(RS.SPECIAL_VAR_RESULT, 2)), 'little')
        n1 = h.dump(RS.PARTY_COUNT, 1)[0]
        where = {0: '手持ち', 1: 'ボックス', 2: '入らなかった'}.get(res, f'不明 {res}')
        print(f'結果 {res}（{where}）／手持ち {n0} → {n1}', flush=True)
        errs = []
        if n1 != n0 + 1:
            errs.append(f'手持ちが 1 匹だけ増えていない（{n0} → {n1}）')
        if n1 > n0:
            got = bytes(h.dump(RS.PARTY + (n1 - 1) * 100, 80))
            d = P.decode(got)
            print(f'  入った 1 匹: 種族 {d["species"]}／経験値 {d["exp"]}／性格 {P.NATURES[d["pid"] % 25]}'
                  f'／検査値 {"合う" if d["ok"] else "合わない"}', flush=True)
            if d['species'] != a.species or not d['ok']:
                errs.append('入った中身がおかしい')
        now = D.read(h, a.species)
        print(f'図鑑 {now}', flush=True)
        if not all(now.values()):
            errs.append('図鑑の旗が 4 か所そろっていない')
        sb1b = int.from_bytes(bytes(h.dump(RS.SB1PTR, 4)), 'little')
        hdr = bytes(h.dump(sb1b + RS.OFF_HDR, 4))
        print(f'RamScript の見出し {hdr.hex(" ")}（00 なら 1 回きりが効いた）', flush=True)
        if hdr[0] == 0x33:
            errs.append('RamScript が消えていない')
        h.exit()
        print('合格' if not errs else '不合格:\n  ' + '\n  '.join(errs))
        return 1 if errs else 0
    finally:
        io.close()


if __name__ == '__main__':
    sys.exit(main())
