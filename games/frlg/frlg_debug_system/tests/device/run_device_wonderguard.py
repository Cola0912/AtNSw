"""実機: ふしぎなまもりの ヤミラミ Lv100 を手持ちに入れ、戦闘中だけ特性を上書きする。

  python frlg_debug_system/tests/device/run_device_wonderguard.py                 # 入れる（いれば作り直す）
  python frlg_debug_system/tests/device/run_device_wonderguard.py --stats 999     # 実数値をぜんぶ 999 に
  python frlg_debug_system/tests/device/run_device_wonderguard.py --undo

第 3 世代は特性をポケモンのデータに持たず ROM の種族表から引くので、ヤミラミに
ふしぎなまもり は付けられない。そこで戦闘用の作業領域 gBattleMons[0].ability
（0x02023B40+0x20）を毎フレーム上書きする（docs/ability.md）。

常駐コードを丸ごと入れ替えると、v2 が常駐の踏み台から呼ばれている間は戻り先が壊れる。
そこで**常駐の中の「元の VBlank 処理の番地」という 4 バイトの定数だけ**を自前の
32 バイトに向け、そこから元の処理へ抜ける形にした。コードの並びは 1 バイトも動かない。

言うことを聞かせるには、親の ID（表 16 ビット＋裏 16 ビット）と親の名前の両方が
主人公と同じである必要がある（pokefirered の IsOtherTrainer）。どちらもセーブ
（SaveBlock2 の +0x00 名前・+0x0A ID）から読んで写す。

最初に env_check で ACE の環境が壊れていないかを読むだけで確かめる。
RAM にしか書かないので、ゲーム内でレポートを書くまではセーブに残らない。
"""
import argparse
import json
import struct
import sys
import time
from pathlib import Path

SYS = Path(__file__).resolve().parents[2]
GAME = SYS.parent
sys.path[:0] = [str(SYS / 'tools' / 'installer'), str(GAME / 'scripts'), str(GAME / 'src')]
import boot  # noqa: E402
import box_ace  # noqa: E402
import env_check  # noqa: E402
import gametext as T  # noqa: E402
import hexpad2_io  # noqa: E402
import install_resident as IR  # noqa: E402
import pokemon as P  # noqa: E402
import ramscript as RS  # noqa: E402
import species as SP  # noqa: E402
from dump_rom import fnv  # noqa: E402

SABLEYE = 322
NAME = 'ヤミラミ'
MOVES = [89, 157, 247, 19]            # じしん・いわなだれ・シャドーボール・そらをとぶ
PP = [10, 10, 15, 15]
NATURE = 3                            # いじっぱり
IVS = [31] * 6
EVS = [6, 252, 0, 252, 0, 0]          # HP・こうげき・ぼうぎょ・すばやさ・とくこう・とくぼう
AREA = 384                            # 常駐を置いた IWRAM の空き（docs/memory_map.md）
NOTE = GAME / 'data' / 'research' / 'save' / 'ability_hook.json'
SB2PTR = 0x0300423C


# 32 バイトの置き場所。常駐（SB2 版 172 バイト、0x03004864〜0x0300490F）と
# fastin（0x03004940〜0x030049E7。fastio.ensure が必要なときに書く）の間にある 48 バイト。
# ここは種の記録つきの常駐（216 バイト、〜0x0300493B）だけが使う所なので、その版を入れるときは先に外すこと。
# 2026-12-12、最初は常駐の後ろの「0 のままの所」（0x030049C0）に置いたが、そこは fastin の中だった
# （まだ書かれていなかっただけ）。fastin が書かれた瞬間に VBlank が壊れたコードへ飛ぶので移した。
GAP = (0x03004910, 0x03004940)
FASTIN = (0x03004940, 0x030049E8)
VARS = 0x03004904                     # SB2 版の常駐の変数: saved(+0) state(+4) held(+8)


def find_slot(h, need=32):
    """常駐が SB2 版そのままで、隙間が 2 回読んで 0 のときだけ隙間の頭を返す"""
    code = IR.build(sb2=True)
    fixed = VARS - IR.BASE            # 末尾 12 バイトは変数（saved・state・held）なので比べない
    if bytes(h.dump(IR.BASE, fixed)) != code[:fixed]:
        raise SystemExit('常駐が SB2 版（172 バイト）と違う。隙間が空いているとは言えないので置かない')
    a = bytes(h.dump(GAP[0], GAP[1] - GAP[0]))
    time.sleep(1.2)
    b = bytes(h.dump(GAP[0], GAP[1] - GAP[0]))
    if a != bytes(len(a)) or b != a:
        raise SystemExit(f'{GAP[0]:08X}〜{GAP[1] - 1:08X} が 0 のままではない。置かない')
    assert GAP[0] + need <= GAP[1] <= FASTIN[0]
    return GAP[0]


def install_hook(h, log=print):
    """常駐の VBlank の行き先を、特性を書き換える 32 バイトに向ける（何度呼んでもよい）"""
    code = bytes(h.dump(IR.BASE, AREA))
    lits = [i for i in range(0, 172, 4)
            if int.from_bytes(code[i:i + 4], 'little') == IR.ORIG_VBLANK]
    if not lits:
        if NOTE.exists():
            w = json.loads(NOTE.read_text(encoding='utf-8'))
            if int.from_bytes(h.dump(w['literal'], 4), 'little') == w['stub'] | 1:
                log('  特性の仕掛けはもう入っている'); return
        raise SystemExit('元の VBlank 処理を指す定数が見つからない。やめる')
    if len(lits) != 1:
        raise SystemExit(f'元の VBlank 処理を指す定数が {len(lits)} 個。やめる')
    lit = IR.BASE + lits[0]
    slot = None
    if NOTE.exists():                         # 前に置いた 32 バイトが残っていれば使い回す
        w = json.loads(NOTE.read_text(encoding='utf-8'))
        want = IR.vblank_stub(w['stub'], SABLEYE, IR.WONDER_GUARD)
        if GAP[0] <= w['stub'] < GAP[1] and bytes(h.dump(w['stub'], len(want))) == want:
            slot = w['stub']
            log(f'  前に置いた処理（{slot:08X}）が残っていたので使い回す')
    if slot is None:
        slot = find_slot(h)
        stub = IR.vblank_stub(slot, SABLEYE, IR.WONDER_GUARD)
        h.write(slot, stub, old=bytes(len(stub)))
    stub = IR.vblank_stub(slot, SABLEYE, IR.WONDER_GUARD)
    got = h.hash(slot, len(stub))
    if got != fnv(stub):
        raise SystemExit(f'ハッシュが合わない（実機 {got:08X}／手元 {fnv(stub):08X}）。定数は書き換えない')
    h.write(lit, (slot | 1).to_bytes(4, 'little'), old=IR.ORIG_VBLANK.to_bytes(4, 'little'))
    NOTE.parent.mkdir(parents=True, exist_ok=True)
    NOTE.write_text(json.dumps({'literal': lit, 'stub': slot, 'species': SABLEYE,
                                'ability': IR.WONDER_GUARD}, ensure_ascii=False), encoding='utf-8')
    log(f'  VBlank の行き先 {lit:08X} を {slot | 1:08X} にした（戦闘中だけ特性が変わる）')


def player(h):
    """セーブの主人公: (名前 7 バイト, 親 ID 32 ビット)"""
    sb2 = int.from_bytes(h.dump(SB2PTR, 4), 'little')
    head = bytes(h.dump(sb2, 0x10))
    return head[0:7], int.from_bytes(head[0x0A:0x0E], 'little')


def build_entry(h, stats=None, log=print):
    ot_name, otid = player(h)
    log(f'  主人公: 名前 {ot_name.hex()} ID {otid & 0xFFFF:05d}（裏 {otid >> 16:05d}）')
    base = SP.base(SABLEYE)
    mon = P.make(SABLEYE, 100, otid & 0xFFFF, otid >> 16, nature=NATURE, ivs=IVS, evs=EVS,
                 moves=MOVES, pp=PP, curve=base['curve'],
                 ot_name=ot_name, nickname=T.encode(NAME, end=False))
    ent = bytearray(P.party(mon, base['stats'], 100))
    ent[0x55] = 0xFF                          # メール無し（MAIL_NONE）
    if stats is not None:
        struct.pack_into('<7H', ent, 0x56, *([stats] * 7))   # いまの HP・最大 HP・攻撃・防御・素早さ・特攻・特防
    d = P.decode(bytes(ent))
    assert d['ok'] and d['species'] == SABLEYE
    v = struct.unpack_from('<7H', ent, 0x56)
    log(f'  ヤミラミ Lv100 いじっぱり HP {v[0]}/{v[1]} こう{v[2]} ぼう{v[3]} すば{v[4]} とくこう{v[5]} とくぼう{v[6]}')
    return bytes(ent)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--undo', action='store_true', help='特性の上書きを外し、手持ちからも外す')
    ap.add_argument('--hook', action='store_true',
                    help='特性の仕掛け（VBlank の 32 バイト）も入れる。2026-12-12 に 2 回落ちたので既定では入れない')
    ap.add_argument('--no-mon', action='store_true', help='特性の仕掛けだけ')
    ap.add_argument('--attach', action='store_true',
                    help='v2 がもう開いているときに使う（画面を読むだけ。読めなければ何も押さずに止まる）')
    ap.add_argument('--stats', type=int, help='実数値（HP も含めて）をぜんぶこの値にする（例 999）')
    a = ap.parse_args()
    if a.stats is not None and not 1 <= a.stats <= 0xFFFF:
        raise SystemExit('--stats は 1〜65535')

    io = box_ace.Io(note='ふしぎなまもりの ヤミラミ')
    try:
        # 必ずフィールドで、ポケモンセンターのパソコンの真下・上向きから始める。
        # （v2 が開いているかを画面から確かめる手段が無いまま「開いていない」側の手順に入ると、
        #   B や A の連打が v2 のコマンドとして届く。2026-12-12 はこの経路の途中でゲームがリセットされた）
        if a.attach:
            h = hexpad2_io.Hexpad2(io); h.read()
            print('開いている v2 を使う', flush=True)
        else:
            h = boot.open_v2_module(io)

        print('ACE の環境を確かめる（読むだけ）…', flush=True)
        if not env_check.check(h):
            print('環境に気になる所があるので、書き込まずに止める', flush=True)
            h.exit(); return 1

        if a.undo:
            w = json.loads(NOTE.read_text(encoding='utf-8'))
            cur = bytes(h.dump(w['literal'], 4))
            if int.from_bytes(cur, 'little') != IR.ORIG_VBLANK:
                h.write(w['literal'], IR.ORIG_VBLANK.to_bytes(4, 'little'), old=cur)
            print('VBlank の行き先を元に戻した', flush=True)
        elif a.hook:
            print('特性の仕掛け…', flush=True)
            install_hook(h)
        else:
            print('特性の仕掛けは入れない（--hook で入れる。docs/ability.md の「落ちた記録」を読んでから）', flush=True)
        if a.no_mon:
            h.exit(); return 0

        n = h.dump(RS.PARTY_COUNT, 1)[0]
        if not 1 <= n <= 6:
            raise SystemExit(f'手持ちの数が {n}。おかしいのでやめる')
        mine = [i for i in range(n)
                if P.decode(bytes(h.dump(RS.PARTY + i * 100, 100)))['species'] == SABLEYE]
        print(f'いまの手持ち {n} 匹、ヤミラミは {[i + 1 for i in mine]} 番目', flush=True)

        if a.undo:
            if mine != [n - 1]:
                raise SystemExit('ヤミラミが最後にいないので数を減らせない。触らない')
            h.write(RS.PARTY_COUNT, bytes([n - 1]), old=bytes([n]))
            print(f'手持ちを {n - 1} 匹に戻した', flush=True)
            h.exit(); return 0

        ent = build_entry(h, a.stats)
        if mine:
            i = mine[0]
        elif n < 6:
            i = n
        else:
            raise SystemExit('手持ちが満杯。1 匹ボックスに預けてからもう一度')
        addr = RS.PARTY + i * 100
        old = bytes(h.dump(addr, 100))
        diff = [k for k in range(100) if old[k] != ent[k]]
        print(f'{i + 1} 番目（{addr:08X}）に書く: 違うのは {len(diff)} バイト', flush=True)
        if diff:
            h.write(addr + diff[0], ent[diff[0]:diff[-1] + 1], old=old[diff[0]:diff[-1] + 1])
        if bytes(h.dump(addr, 100)) != ent:
            raise SystemExit('読み直したものが違う')
        if i == n:
            h.write(RS.PARTY_COUNT, bytes([n + 1]), old=bytes([n]))
        print('書いた。ゲームの「ポケモン」で名前とステータスを確かめること', flush=True)
        h.exit()
    finally:
        io.close()
    return 0


if __name__ == '__main__':
    sys.exit(main())
