"""shiny_dex で組み立てた 151 匹を、手元で 1 匹ずつ確かめる（実機に触らない）。

  python frlg_debug_system/tools/installer/shiny_dex_check.py

見ること: 検査値・種族・色違い・親（名前と ID）・言語・ニックネーム無し・タマゴでない・持ち物なし・努力値 0・
経験値がそのレベルの範囲・出会ったレベル ≦ レベル・出会った場所が組み立ての決まりどおり・ファイアレッド産・ボール・
技がその系統の覚える技にあり重複なし・PP が最大値・特性の番号が使える・運命的な出会いはミュウだけ。
"""
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[2] / 'scripts'), str(HERE.parents[2] / 'src')]
import me  # noqa: E402  主人公の名前（手元の data/me.json）
import pokemon as P  # noqa: E402
import shiny_dex as SD  # noqa: E402
import species as SP  # noqa: E402


def check_one(raw, pl, tid, sid, ot_name):
    errs = []
    d = P.decode(raw)
    sp = pl['species_id']
    base = SP.base(sp)
    lv = pl['level']
    ok = lambda c, m: c or errs.append(m)   # noqa: E731
    ok(len(raw) == 80, '80 バイトでない')
    ok(d['ok'], '検査値が合わない')
    ok(d['species'] == sp, '種族が違う')
    ok(d['flags'] & 2 and not d['flags'] & 5, f"flags {d['flags']:02X}（種族あり・悪いタマゴでない を期待）")
    ok(not d['is_egg'], 'タマゴの印が立っている')
    ok(P.is_shiny(d['pid'], tid, sid), '色違いでない')
    ok(d['tid'] == tid and d['sid'] == sid, '親の ID が違う')
    ok(d['ot_name'][:len(ot_name)] == ot_name[:7], '親の名前が違う')
    ok(d['language'] == 1, '言語が日本語でない')
    ok(d['nickname'].split(bytes([0xFF]))[0] == SD.name_bytes(pl['species']), 'ニックネームが種族名でない')
    ok(d['held_item'] == 0, '持ち物がある')
    ok(d['evs'] == [0] * 6 and d['contest'] == [0] * 6, '努力値・コンディションが 0 でない')
    ok(d['pokerus'] == 0, 'ポケルス')
    want_iv = [31] * 6
    if base['stats'][3] <= SD.SLOW:
        want_iv[3] = 0
    key = pl['species'] + (f"#{pl['letter']}" if pl.get('letter') else '')
    if key in SD.PIDIV and not pl.get('hatched'):          # --legal: PKHeX で作った PID・個体値（6V ではない）
        ok(d['pid'] == SD.PIDIV[key]['pid'] and d['ivs'] == SD.PIDIV[key]['ivs'], 'PKHeX で作った PID・個体値と違う')
    else:
        ok(d['ivs'] == want_iv, f"個体値 {d['ivs']}（6V、遅い種は素早さ 0 を期待）")
    ok(d['pid'] % 25 == SD.pick_nature(pl['species'], base['stats']), '性格が決まりと違う')
    if pl['species'] == 'SPECIES_UNOWN':
        ok(SD.unown_letter(d['pid']) == pl['letter'] and pl['sec'] == f"MAPSEC_{SD.unown_chamber(pl['letter'])}_CHAMBER",
           'アンノーンの字と部屋が合わない')
    ball = (d['origins'] >> 11) & 0xF
    ok(ball != SD.SAFARI_BALL or 'SAFARI_ZONE' in (pl.get('map') or ''), 'サファリの外でサファリボール')
    ok(not ('SAFARI_ZONE' in (pl.get('map') or '')) or ball == SD.SAFARI_BALL, 'サファリで捕まえたのにサファリボールでない')
    ok(not pl.get('hatched') or ball == SD.POKE_BALL, 'タマゴなのにモンスターボールでない')
    lo, hi = P.exp_for(lv, base['curve']), P.exp_for(lv + 1, base['curve']) if lv < 100 else None
    ok(d['exp'] >= lo and (hi is None or d['exp'] < hi), f"経験値 {d['exp']} が Lv{lv} の範囲外")
    o = d['origins']
    met_lv, game, ball = o & 0x7F, (o >> 7) & 0xF, (o >> 11) & 0xF
    ok(game == SD.FR, f'産地が FR でない（{game}）')
    ok(ball == pl['ball'], 'ボールが違う')
    ok(met_lv == pl['met_level'] and met_lv <= lv, f'出会ったレベル {met_lv}')
    ok(not pl.get('hatched') or (met_lv == 0 and lv >= 5 and pl['met_location'] == SD.mapsec_ids()[SD.HATCH_SEC]),
       'タマゴなのに出会った所・レベルが合わない')
    ok(d['met_location'] == pl['met_location'], '出会った場所が違う')
    fam = [pl['met_species']] + [c[2] for c in pl['chain']]
    allowed = {m for s in fam for _, m in SD.learnsets()[s]}
    mv = [m for m in d['moves'] if m]
    names = {v: k for k, v in SD.move_ids().items()}
    ok(len(mv) >= 1 and len(set(mv)) == len(mv), '技が無いか重複')
    ok(all(names[m] in allowed for m in mv), f"覚えない技がある {[names[m] for m in mv]}")
    ok(all(d['pp'][i] == SD.move_pp()[names[m]] for i, m in enumerate(d['moves']) if m), 'PP が最大値でない')
    ok(d['pp_bonus'] == 0, 'ポイントアップが使われている')
    abil = base.get('abilities')
    if abil:
        ok(d['ability'] == 0 or abil[1], '2 つ目の特性が無いのに 1 になっている')
    want_fate = pl['species'] in SD.EVENT_FR          # チケットの島の伝説だけ（CreateEventMon）
    ok(bool(d['ribbons'] >> 31) == want_fate, '運命的な出会いの印が決まりと違う')
    ok(not want_fate or (pl['met_location'] == SD.mapsec_ids()[pl['sec']] and pl['met_location'] != SD.FATEFUL_LOC),
       'チケットの島の伝説なのに出会った場所が島でない')
    ok(pl['species'] not in SD.ROAMER_SEC or (lv == 50 and met_lv == 50), '徘徊のレベルが 50 でない')
    ok(sp != 151, 'ミュウは入れない')
    ok(d['ribbons'] & 0x7FFFFFFF == 0, 'リボンがある')
    if pl['chain'] and pl['chain'][0][2] in ('SPECIES_HITMONLEE', 'SPECIES_HITMONCHAN'):
        st = P.stat_values(SP.base(SD.species_ids()['SPECIES_TYROGUE'])['stats'], 20, d['ivs'], [0] * 6, d['pid'])
        want = st[1] > st[2] if sp == 106 else st[1] < st[2]
        ok(want, 'バルキーの攻撃・防御の比べと進化先が合わない')
    return errs


def main():
    import gametext as T
    tid, sid, ot = 36768, 59891, T.encode(me.NAME, end=False)
    args = [x for x in sys.argv[1:] if not x.startswith('--')]
    batch = args[0] if args else 'dex'
    SD.use_legal_pidiv('--legal' in sys.argv)     # 2026-12-14 から: タマゴ以外は PKHeX で作った PID・個体値
    mons = SD.build_all(tid, sid, ot, batch=batch)
    bad = 0
    seen = set()
    for raw, pl in mons:
        e = check_one(raw, pl, tid, sid, ot)
        if e:
            bad += 1
            print(f"× No.{pl['species_id']} {SD.jp_name(pl['species'])}: " + ' / '.join(e))
    want = SD.BATCHES[batch]()
    got = [pl['species'] + (f"#{pl['letter']}" if 'letter' in pl and pl['letter'] else '') for _, pl in mons]
    ok_all = got == want and len({r for r, _ in mons}) == len(mons)
    seen = got
    print(f"{len(want)} 匹そろっている: {'はい' if ok_all else 'いいえ'}／問題のある個体: {bad}")
    return 0 if ok_all and not bad else 1


if __name__ == '__main__':
    sys.exit(main())
