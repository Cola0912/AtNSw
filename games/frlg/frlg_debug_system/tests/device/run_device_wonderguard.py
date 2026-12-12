"""実機: ふしぎなまもりの ヤミラミ Lv100 を手持ちに入れ、戦闘中だけ特性を上書きする。

  python frlg_debug_system/tests/device/run_device_wonderguard.py
  python frlg_debug_system/tests/device/run_device_wonderguard.py --undo

第 3 世代は特性をポケモンのデータに持たず ROM の種族表から引くので、ヤミラミに
ふしぎなまもり は付けられない。そこで戦闘用の作業領域 gBattleMons[0].ability
（0x02023B40+0x20）を毎フレーム上書きする（docs/ability.md）。

常駐コードを丸ごと入れ替えると、v2 が常駐の踏み台から呼ばれている間は戻り先が壊れる。
そこで**常駐の中の「元の VBlank 処理の番地」という 4 バイトの定数だけ**を自前の
32 バイトに向け、そこから元の処理へ抜ける形にした。コードの並びは 1 バイトも動かない。

RAM にしか書かないので、ゲーム内でレポートを書くまではセーブに残らない。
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
import hexpad2_io  # noqa: E402
import install_resident as IR  # noqa: E402
import pokemon as P  # noqa: E402
import ramscript as RS  # noqa: E402
import species as SP  # noqa: E402

TID, SID = 36768, 59891
SABLEYE = 322
MOVES = [89, 157, 247, 19]            # じしん・いわなだれ・シャドーボール・そらをとぶ
PP = [10, 10, 15, 15]
NATURE = 3                            # いじっぱり
IVS = [31] * 6
EVS = [6, 252, 0, 252, 0, 0]          # HP・こうげき・ぼうぎょ・すばやさ・とくこう・とくぼう
AREA = 384                            # 常駐を置いた IWRAM の空き（docs/memory_map.md）
NOTE = GAME / 'data' / 'research' / 'save' / 'ability_hook.json'


def find_slot(h, used, need=36):
    """常駐の後ろの空きから、ずっと 0 のままの所を 32 バイトぶん探す"""
    a = bytes(h.dump(IR.BASE, AREA))
    time.sleep(1.2)
    b = bytes(h.dump(IR.BASE, AREA))
    for off in range(AREA - need, used, -4):
        if a[off:off + need] == b[off:off + need] == bytes(need):
            return IR.BASE + off
    raise SystemExit('常駐の後ろに 32 バイトの空きが見つからない')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--undo', action='store_true', help='特性の上書きを外し、手持ちからも外す')
    ap.add_argument('--no-mon', action='store_true', help='特性の仕掛けだけ')
    a = ap.parse_args()

    io = box_ace.Io(note='ふしぎなまもりの ヤミラミ')
    try:
        try:
            h = hexpad2_io.Hexpad2(io); h.read()
            print('v2 はもう開いていた', flush=True)
        except Exception:
            h = boot.open_v2_module(io)

        code = bytes(h.dump(IR.BASE, AREA))
        if a.undo:
            if not NOTE.exists():
                raise SystemExit(f'控えが無い: {NOTE}')
            w = json.loads(NOTE.read_text(encoding='utf-8'))
            cur = bytes(h.dump(w['literal'], 4))
            if int.from_bytes(cur, 'little') == IR.ORIG_VBLANK:
                print('もう元に戻っている', flush=True)
            else:
                h.write(w['literal'], IR.ORIG_VBLANK.to_bytes(4, 'little'), old=cur)
                print('VBlank の行き先を元に戻した', flush=True)
        else:
            lits = [i for i in range(0, AREA - 4, 4)
                    if int.from_bytes(code[i:i + 4], 'little') == IR.ORIG_VBLANK]
            if len(lits) != 1:
                raise SystemExit(f'元の VBlank 処理を指す定数が {len(lits)} 個。やめる')
            lit = IR.BASE + lits[0]
            used = lits[0] + 4                      # 定数置き場までは常駐が使っている
            slot = find_slot(h, used)
            stub = IR.vblank_stub(slot, SABLEYE, IR.WONDER_GUARD)
            print(f'常駐 {IR.BASE:08X}／定数 {lit:08X}／自前の処理 {slot:08X}（{len(stub)} バイト）', flush=True)
            h.write(slot, stub, old=bytes(len(stub)))
            got = h.hash(slot, len(stub))
            from dump_rom import fnv
            if got != fnv(stub):
                raise SystemExit(f'ハッシュが合わない（実機 {got:08X}／手元 {fnv(stub):08X}）。定数は書き換えない')
            print(f'  ハッシュ一致 {got:08X}', flush=True)
            h.write(lit, (slot | 1).to_bytes(4, 'little'), old=IR.ORIG_VBLANK.to_bytes(4, 'little'))
            NOTE.parent.mkdir(parents=True, exist_ok=True)
            NOTE.write_text(json.dumps({'literal': lit, 'stub': slot, 'species': SABLEYE,
                                        'ability': IR.WONDER_GUARD}, ensure_ascii=False), encoding='utf-8')
            print('VBlank の行き先を自前の処理にした（戦闘中だけ特性が変わる）', flush=True)

        if a.no_mon:
            h.exit(); return 0

        n = h.dump(RS.PARTY_COUNT, 1)[0]
        print(f'いまの手持ち {n} 匹', flush=True)
        if not 1 <= n <= 6:
            raise SystemExit(f'手持ちの数が {n}。おかしいのでやめる')

        if a.undo:
            last = bytes(h.dump(RS.PARTY + (n - 1) * 100, 100))
            if P.decode(last)['species'] != SABLEYE:
                raise SystemExit('最後の 1 匹がヤミラミではない。触らない')
            h.write(RS.PARTY_COUNT, bytes([n - 1]), old=bytes([n]))
            print(f'手持ちを {n - 1} 匹に戻した', flush=True)
            h.exit(); return 0

        if n >= 6:
            raise SystemExit('手持ちが満杯。1 匹ボックスに預けてからもう一度')

        base = SP.base(SABLEYE)
        mon = P.make(SABLEYE, 100, TID, SID, nature=NATURE, ivs=IVS, evs=EVS,
                     moves=MOVES, pp=PP, curve=base['curve'])
        ent = P.party(mon, base['stats'], 100)
        v = P.stat_values(base['stats'], 100, IVS, EVS, P.decode(ent)['pid'])
        print(f'ヤミラミ Lv100 いじっぱり HP{v[0]} こう{v[1]} ぼう{v[2]} すば{v[3]} とくこう{v[4]} とくぼう{v[5]}',
              flush=True)
        addr = RS.PARTY + n * 100
        print(f'{addr:08X} に 100 バイト書く（1 分ほど）…', flush=True)
        h.write(addr, ent, old=bytes(h.dump(addr, 100)))
        if bytes(h.dump(addr, 100)) != ent:
            raise SystemExit('読み直したものが違う。手持ちの数は増やさない')
        h.write(RS.PARTY_COUNT, bytes([n + 1]), old=bytes([n]))
        print(f'手持ちを {n + 1} 匹にした。ゲームの「ポケモン」で確かめること', flush=True)
        h.exit()
    finally:
        io.close()
    return 0


if __name__ == '__main__':
    sys.exit(main())
