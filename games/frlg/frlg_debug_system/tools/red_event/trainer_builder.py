"""初代レッドの手持ち（trainer.json）を、ゲームの手持ちの形（1 匹 100 バイト、暗号・検査値つき）にする。

  python frlg_debug_system/tools/red_event/trainer_builder.py          # 中身を表で見る
  python frlg_debug_system/tools/red_event/trainer_builder.py --classic # 初代の技だけの組み

できたものは gEnemyParty（0x02023F88）にそのまま写せる。実数値は第 3 世代の式で入れる
（戦闘に入るとゲームが同じ式で計算し直すので、ずれても害はないが、合わせておく）。
"""
import argparse
import json
import re
import struct
import sys
from functools import lru_cache
from pathlib import Path

SYS = Path(__file__).resolve().parents[2]
GAME = SYS.parent
PFR = GAME / 'sources' / 'pokefirered'
DATA = SYS / 'data' / 'red_event'
sys.path[:0] = [str(SYS / 'tools' / 'installer')]
import gametext  # noqa: E402
import pokemon as P  # noqa: E402
import species as SP  # noqa: E402

SPECIES_NAMES = 0x081FD5C0        # 種族名（日本語 5 文字＋終わり、6 バイトずつ。shiny_dex.py で確かめた番地）


@lru_cache(None)
def consts(header, prefix):
    txt = (PFR / header).read_text(encoding='utf-8')
    return {k: int(v, 0) for k, v in re.findall(rf'#define ({prefix}\w+)\s+(0x[0-9A-Fa-f]+|\d+)\b', txt)}


@lru_cache(None)
def move_pp():
    txt = (PFR / 'src/data/battle_moves.h').read_text(encoding='utf-8')
    return {m: int(pp) for m, pp in re.findall(r'\[(MOVE_\w+)\]\s*=\s*\{[^}]*?\.pp\s*=\s*(\d+)', txt, re.S)}


def species_id(name):
    return consts('include/constants/species.h', 'SPECIES_')[name]


def move_id(name):
    return consts('include/constants/moves.h', 'MOVE_')[name]


def item_id(name):
    return 0 if not name else consts('include/constants/items.h', 'ITEM_')[name]


def name_bytes(species):
    rom = SP.rom()
    off = SPECIES_NAMES - 0x08000000 + 6 * species
    return rom[off:off + 6].split(bytes([0xFF]))[0]


def ot_bytes(name):
    """日本語版の親の名前（7 バイト）: 名前・FF 埋め（6 バイト目まで）・00（shiny_dex.jp_ot と同じ）"""
    b = gametext.encode(name, end=False)
    return (b + b'\xff').ljust(6, b'\xff')[:6] + b'\x00'


def load(path=None):
    return json.loads(Path(path or DATA / 'trainer.json').read_text(encoding='utf-8'))


def build_mon(m, cfg, move_set):
    sp = species_id(m['species'])
    base = SP.base(sp)
    nature = P.NATURES.index(m['nature'])
    moves = m.get(move_set) or m['moves']
    mv = [move_id(x) for x in moves] + [0] * (4 - len(moves))
    pp = [move_pp()[x] for x in moves] + [0] * (4 - len(moves))
    tid, sid = cfg['ot_id'] & 0xFFFF, cfg['ot_secret_id'] & 0xFFFF
    # 色違いにしない・性格を合わせる PID を、種族ごとに決まった種から探す（毎回同じ物ができる）
    pid = P.find_pid(nature, tid, sid, shiny=False, start=0x52454400 + sp)
    raw80 = P.make(sp, m['level'], tid, sid, ivs=m['ivs'], moves=mv, pp=pp,
                   ot_name=ot_bytes(cfg['name']), nickname=name_bytes(sp), curve=base['curve'],
                   ability=m.get('ability', 0), friendship=255, held_item=item_id(m.get('item')),
                   pid=pid, evs=m['evs'])
    return P.party(raw80, base['stats'], m['level'])


def build(cfg=None, classic=None):
    """6 匹ぶん（cfg の数ぶん）の手持ちを返す。classic=True で初代の技の組"""
    cfg = cfg or load()
    move_set = 'classic_moves' if (classic if classic is not None else cfg.get('move_set') == 'classic_moves') else 'moves'
    out = b''.join(build_mon(m, cfg, move_set) for m in cfg['party'])
    assert 1 <= len(cfg['party']) <= 6
    return out


def header(cfg=None):
    """SB2 の ereaderTrainer の先頭 0x34 バイト（unk0・クラス・連勝数・名前 8・ID 4・EasyChat 18 語）。
    EasyChat は「空の語」0xFFFF で埋める（戦闘のあとに別れの文が gStringVar4 へ作られるが、画面には出さない）"""
    cfg = cfg or load()
    name = gametext.encode(cfg['name'])[:8].ljust(8, b'\xff')
    tid = (cfg['ot_secret_id'] << 16) | cfg['ot_id']
    hdr = struct.pack('<BBH', 0, cfg['facility_class'], 0) + name + struct.pack('<I', tid)
    hdr += b'\xff\xff' * 18
    assert len(hdr) == 0x34, len(hdr)
    return hdr


def show(party):
    for i in range(len(party) // 100):
        raw = party[i * 100:(i + 1) * 100]
        d = P.decode(raw[:80])
        lv, hp, *st = struct.unpack_from('<BxHHHHHHH', raw, 84)
        print(f'{i + 1}. 種族 {d["species"]:3d} Lv{lv} 性格 {P.NATURES[d["pid"] % 25]} 道具 {d["held_item"]} '
              f'技 {d["moves"]} PP {d["pp"]} 個体値 {d["ivs"]} 努力値 {d["evs"]} 特性 {d["ability"]} '
              f'実数値 {st[1:]}（HP {hp}）')


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('--classic', action='store_true', help='初代の技だけの組にする')
    a = ap.parse_args()
    p = build(classic=a.classic or None)
    print(f'{len(p)} バイト')
    show(p)
