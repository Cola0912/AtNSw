"""dist3 で組み立てた配信ポケモンを、手元で 1 匹ずつ確かめる（実機に触らない）。

  python frlg_debug_system/tools/installer/dist3_check.py

見ること: 検査値・種族・タマゴの印なし・悪いタマゴでない・覚えた seed から作り方どおりに PID と個体値をもう一度作って一致・
色違いが配信の決まりどおり（Never なら色違いでない、Always なら色違い）・親 ID / 名前 / 性別・言語・ニックネームが種族名・
ボールがモンスターボール・出会った場所（配信 255、孵化 146 / 32）・出会ったレベル・産地・運命的な出会いの印・技と PP・
経験値がレベルの範囲・持ち物（チャンネルのジラーチだけ）・努力値 0・リボン（フェスタ / ROCKS のメタングだけナショナルリボン）。
"""
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[2] / 'scripts'), str(HERE.parents[2] / 'src')]
import me  # noqa: E402  主人公の名前（手元の data/me.json）
import dist3 as D  # noqa: E402
import pokemon as P  # noqa: E402
import shiny_dex as SD  # noqa: E402
import species as SP  # noqa: E402


def regen(i, idxor):
    m, sh = i['method'], i['row']['shiny']
    s0 = i['seed']
    if m == 'BACD_U_AX' and sh == 'Never':
        gen = D.pid_antishiny
    elif sh == 'Never':
        gen = D.pid_regular_antishiny
    elif sh == 'Always':
        gen = D.pid_force_shiny
    elif m == 'Method_2':
        gen = D.pid_method2
    else:
        gen = D.pid_regular
    pid, s = gen(s0, idxor)
    iv, _ = D.ivs_seq(s)
    return pid, D.ivs_of(iv)


def seed_ok(i):
    m, s0, nat = i['method'], i['seed'], i['national']
    if m in ('BACD_R', 'BACD_R_A'):
        return s0 < 0x10000
    if m == 'BACD_RBCD':
        return s0 <= 213
    if m == 'BACD_M':
        return s0 in set(D.mystry_mew_seeds())
    if m in ('BACD_TA', 'BACD_TS'):
        us = [u for u in range(0x10000) if D.lc(u, 2) == s0]
        if nat == 385:
            return bool(us)
        wish = D.WISH in i['moves']
        return any(D.pcjp5_match(nat, m == 'BACD_TS', wish, u) for u in us)
    return True


def check_one(raw, i, tid, sid, ot_name):
    errs = []
    ok = lambda c, msg: c or errs.append(msg)      # noqa: E731
    d = P.decode(raw)
    base = SP.base(i['species_id'])
    r = i['row']
    ok(d['ok'], '検査値')
    ok(d['species'] == i['species_id'], '種族')
    ok(d['flags'] & 2 and not d['flags'] & 5, 'flags')
    ok(not d['is_egg'], 'タマゴの印')
    ok(d['tid'] == i['tid'] and d['sid'] == i['sid'], '親 ID')
    idxor = i['tid'] ^ i['sid']
    if i['method'] != 'Channel':
        pid, ivs = regen(i, idxor)
        ok(d['pid'] == pid and d['ivs'] == ivs, 'seed から作り直した PID・個体値と違う')
        ok(seed_ok(i), 'seed が配信の範囲の外')
        ok(D.fixed_gender_ok(r['ot_gender'], i['seed']), '親の性別が seed と合わない（RandD3_0/1）')
    shiny = P.is_shiny(d['pid'], d['tid'], d['sid'])
    if r['shiny'] == 'Never':
        ok(not shiny, '色違いになっている（配信は色違いなし）')
    if r['shiny'] == 'Always':
        ok(shiny, '色違いでない（配信は必ず色違い）')
    ok(d['language'] == i['lang'], '言語')
    ok(d['nickname'] == D.nickname(i['national'], i['species'], i['lang']), 'ニックネーム')
    o = d['origins']
    met_lv, game, ball, otg = o & 0x7F, (o >> 7) & 0xF, (o >> 11) & 0xF, o >> 15
    ok(ball == SD.POKE_BALL, 'ボール')
    ok(game == i['game'], '産地')
    ok(otg == i['ot_gender'], '親の性別')
    if i['egg']:
        ok(d['met_location'] == (D.HATCH_RSE if r['version'] == 'R' else D.HATCH_FRLG), '孵した場所')
        ok(met_lv == 0 and P.exp_for(5, base['curve']) <= d['exp'] < P.exp_for(6, base['curve']), '孵化のレベル')
        ok(d['friendship'] == 120, 'なつき度')
        want_ot = SD.jp_ot(D.enc_jp(D.RUBY_TRAINER['name'], 7) if r['version'] == 'R' else ot_name)
        ok(d['ot_name'] == want_ot, '親の名前（孵した人）')
        if r['version'] != 'R':
            ok((d['tid'], d['sid']) == (tid, sid), '孵した人の ID')
    else:
        ok(d['met_location'] == D.EVENT_LOC, '出会った場所（配信は 255）')
        lv = int(r['level'])
        ok(met_lv == (int(r['met_level']) if r['met_level'] != '' else lv), '出会ったレベル')
        ok(P.exp_for(lv, base['curve']) <= d['exp'] < (P.exp_for(lv + 1, base['curve']) if lv < 100 else 1 << 31), '経験値')
        if r['ot_name']:
            ok(d['ot_name'] == D.ot_bytes(r['ot_name'], i['lang']), '親の名前')
        else:
            ok(any(d['ot_name'] == D.ot_bytes(n, 1) for n in D.PCJP_NAMES[:5 if r['section'] == 'PCJP Sixth' else 6]), '親の名前（PCJP）')
    ok(bool(d['ribbons'] >> 31) == (r['fateful'] == 'true'), '運命的な出会い')
    ok((d['ribbons'] & 0x7FFFFFFF) == (D.RIBBON_NATIONAL if 'RibbonNational' in r['flags'] else 0), 'リボン')
    ok(d['moves'] == i['moves'], '技')
    names = {v: k for k, v in SD.move_ids().items()}
    ok(all(d['pp'][k] == (SD.move_pp()[names[m]] if m else 0) for k, m in enumerate(d['moves'])), 'PP')
    ok(d['evs'] == [0] * 6 and d['pp_bonus'] == 0 and d['pokerus'] == 0, '努力値など')
    ok(d['held_item'] == (i['held'] if i['method'] == 'Channel' else 0), '持ち物')
    ok(d['ability'] == ((d['pid'] & 1) if base['abilities'][1] else 0), '特性の番号')
    return errs


def main():
    import gametext as T
    tid, sid, ot = 36768, 59891, T.encode(me.NAME, end=False)
    res = (D.build_shiny_events if "--shiny" in sys.argv else D.build_all)(tid, sid, ot)
    bad = 0
    for raw, i in res:
        e = check_one(raw, i, tid, sid, ot)
        if e:
            bad += 1
            print(f"× {i['section']} {i['national']} {i['comment']}: " + ' / '.join(e))
    n = len(D.load())
    print(f'{len(res)} 匹（一覧 {n} 行）／問題のある個体: {bad}')
    return 0 if not bad and len(res) == n else 1


if __name__ == '__main__':
    sys.exit(main())
