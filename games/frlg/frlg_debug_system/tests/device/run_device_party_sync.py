"""実機: 手持ちを RAM（SaveBlock1+0x34 の数、+0x38 から 100 バイト × 6）から読んで、自動進行の記録
data/story_replay/party.json に写す。読むだけ（ゲームには書かない）。

  python frlg_debug_system/tests/device/run_device_party_sync.py [--dry]

画面の読み取り（party_tool read）より確か: 種族・レベル・技・PP・HP・持ち物・性格・個体値・努力値・実数値をそのまま写す。
同じ種族の記録があれば role・note・nickname・ot など手で書いた項目を引き継ぐ。
"""
import argparse
import json
import re
import shutil
import sys
import time
from pathlib import Path

SYS = Path(__file__).resolve().parents[2]
GAME = SYS.parent
sys.path[:0] = [str(SYS / 'tools' / 'installer'), str(GAME / 'scripts'), str(GAME / 'src')]

SB1PTR = 0x03004238
PARTY_COUNT, PARTY = 0x34, 0x38
PARTY_JSON = GAME / 'data' / 'story_replay' / 'party.json'
KEYS = ('HP', 'Attack', 'Defense', 'Speed', 'SpAttack', 'SpDefense')   # battle/calc.py の並び（ゲームの並びと同じ）


def item_names():
    t = (GAME / 'sources' / 'pokefirered' / 'include' / 'constants' / 'items.h').read_text(encoding='utf-8')
    return {int(v): k for k, v in re.findall(r'#define (ITEM_[A-Z0-9_]+) (\d+)\b', t)}


def decode_party(raw600, count):
    import pokemon as P
    import shiny_dex as SD
    import species as SP
    sp_names = {v: k for k, v in SD.species_ids().items()}
    mv_names = {v: k for k, v in SD.move_ids().items()}
    items = item_names()
    out = []
    for i in range(count):
        r = raw600[i * 100:(i + 1) * 100]
        d = P.decode(r[:80])
        if not d['ok']:
            raise SystemExit(f'{i + 1} 匹目の検査値が合わない。読み違いかもしれないので写さない')
        level, hp, maxhp = r[84], int.from_bytes(r[86:88], 'little'), int.from_bytes(r[88:90], 'little')
        stats = [int.from_bytes(r[90 + 2 * k:92 + 2 * k], 'little') for k in range(5)]    # 攻撃 防御 素早さ 特攻 特防
        base = SP.base(d['species'])
        g = base.get('gender')
        gender = None
        if isinstance(g, int):
            gender = None if g == 255 else ('F' if g == 254 else 'M' if g == 0 else ('F' if (d['pid'] & 0xFF) < g else 'M'))
        out.append(dict(species=sp_names[d['species']], level=level,
                        moves=[mv_names[m] for m in d['moves'] if m], pp=[p for m, p in zip(d['moves'], d['pp']) if m],
                        hp_seen=dict(cur=hp, max=maxhp, level=level, t=time.strftime('%Y-%m-%d %H:%M:%S')),
                        hp_frac_seen=(hp / maxhp if maxhp else 0), item=items.get(d['held_item']) if d['held_item'] else None,
                        nature=P.NATURES[d['pid'] % 25], ivs=dict(zip(KEYS, d['ivs'])), evs=dict(zip(KEYS, d['evs'])),
                        stats_ram=[maxhp] + stats,
                        shiny=P.is_shiny(d['pid'], d['tid'], d['sid']), gender=gender, status=int.from_bytes(r[80:84], 'little'),
                        ram_synced_at=time.strftime('%Y-%m-%dT%H:%M:%S')))
    return out


def merge(new, old):
    keep = ('role', 'note', 'nickname', 'ot', 'uid')
    pool = list(old)
    for m in new:
        j = next((k for k, o in enumerate(pool) if o.get('species') == m['species']), None)
        if j is not None:
            o = pool.pop(j)
            for k in keep:
                if k in o:
                    m[k] = o[k]
    return new


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--dry', action='store_true')
    a = ap.parse_args()
    import boot
    import box_ace
    from hexpad2_io import Hexpad2
    io = box_ace.Io(note='手持ちを読む')
    try:
        try:
            h = Hexpad2(io); h.read()
        except Exception:
            h = boot.open_v2_module(io)
        sb1 = int.from_bytes(h.dump(SB1PTR, 4), 'little')
        count = h.dump(sb1 + PARTY_COUNT, 1)[0]
        if not 1 <= count <= 6:
            raise SystemExit(f'手持ちの数 {count} がおかしい')
        raw = bytes(h.dump(sb1 + PARTY, 600))
        h.exit()
    finally:
        io.close()
    new = decode_party(raw, count)
    for m in new:
        print(f"{m['species']} Lv{m['level']} HP {m['hp_seen']['cur']}/{m['hp_seen']['max']} {m['moves']} PP {m['pp']} "
              f"持ち物 {m['item']} 性格 {m['nature']} 色違い {m['shiny']}")
    if a.dry:
        return 0
    from battle.brain import load_party, save_party
    old = load_party()
    shutil.copy(PARTY_JSON, PARTY_JSON.with_suffix(f".json.bak_{time.strftime('%Y%m%d_%H%M%S')}_ramsync"))
    save_party(merge(new, old))
    print(f'party.json に {len(new)} 匹を写した')
    return 0


if __name__ == '__main__':
    sys.exit(main())
