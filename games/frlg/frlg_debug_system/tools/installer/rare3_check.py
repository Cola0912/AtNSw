"""rare3 で組み立てた色違いを、手元で 1 匹ずつ確かめる（実機に触らない）。

  python frlg_debug_system/tools/installer/rare3_check.py

配信の物（タマゴ・きのみ修正・5 周年）は dist3_check.check_one に任せる。それ以外は、組み立てに使った seed を使わずに
PK3 の PID・個体値から逆向きに乱数の並びを探し直して、作り方どおりの並びが本当にあるかを確かめる:
  Method 1   PID の下 16 ビットから 1 回目の状態を 65536 通り試し、次が PID の上・その次の 2 回が個体値になる物
  CXD        個体値の 1 つ目（15 ビット）から状態を 131072 通り試し、次が 2 つ目の個体値・特性・PID になる物
             （チームの決まりは rare3.lock_ok でもう一度。これは組み立てと同じ移植なので、PKHeX 本体での確かめではない）
  カードe＋  PID から状態を探し、性格・性別の決まりとチームの決まり、個体値 0
  XD イーブイ 始まりの seed から ID・裏 ID・PID・個体値・名前入力画面
ほかに: 検査値・色違い・親・言語・ニックネーム・ボール・出会った場所とレベル・産地・運命的な出会い・ナショナルリボン・技と PP・
経験値・努力値 0・特性の番号。
"""
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import me  # noqa: E402  主人公の名前（手元の data/me.json）
import dist3 as D  # noqa: E402
import dist3_check as DC  # noqa: E402
import rare3 as R  # noqa: E402
from dist3 import P, SD, SP  # noqa: E402


def find_method1(pid, ivs):
    lo, hi = pid & 0xFFFF, pid >> 16
    for x in range(0x10000):
        s1 = (lo << 16) | x
        s2 = D.lc(s1)
        if s2 >> 16 == hi and D.ivs_of(D.ivs_seq(s2)[0]) == ivs:
            return s1
    return None


def find_cxd(pid, ivs, abit, has2):
    iv1 = ivs[0] | (ivs[1] << 5) | (ivs[2] << 10)
    iv2 = ivs[3] | (ivs[4] << 5) | (ivs[5] << 10)
    out = []
    for top in (0, 1):
        for x in range(0x10000):
            s1 = ((iv1 | (top << 15)) << 16) | x
            s2 = R.xnext(s1)
            if R.iv15(s2) != iv2:
                continue
            s3 = R.xnext(s2); s4 = R.xnext(s3); s5 = R.xnext(s4)
            if ((s4 >> 16) << 16 | (s5 >> 16)) != pid:
                continue
            if has2 and ((s3 >> 16) & 1) != abit:
                continue
            out.append(R.xprev(s1))                 # 個体値の前の状態（= ダークの決まりを調べる起点）
    return out


def find_ereader(pid):
    hi, lo = pid >> 16, pid & 0xFFFF
    return [R.xnext((hi << 16) | x, 3) for x in range(0x10000) if R.xnext((hi << 16) | x) >> 16 == lo]


def check_other(raw, i, teams, colo):
    errs = []
    ok = lambda c, msg: c or errs.append(msg)      # noqa: E731
    d = P.decode(raw)
    sp_name, sp = R.species_of(i['national'])
    base = SP.base(sp)
    has2 = bool(base['abilities'][1])
    ok(d['ok'], '検査値')
    ok(d['species'] == sp and not d['is_egg'] and d['flags'] & 2 and not d['flags'] & 5, '種族・タマゴの印・flags')
    ok(P.is_shiny(d['pid'], d['tid'], d['sid']), '色違いでない')
    ok(d['language'] == 1 and d['nickname'] == D.nickname(i['national'], sp_name, 1), '言語・ニックネーム')
    ok(d['ot_name'] == R.ot_jp(me.NAME), '親の名前')
    o = d['origins']
    met_lv, game, ball, otg = o & 0x7F, (o >> 7) & 0xF, (o >> 11) & 0xF, o >> 15
    ok(ball == SD.POKE_BALL and otg == 0, 'ボール・親の性別')
    lv = i['level']
    ok(P.exp_for(lv, base['curve']) <= d['exp'] < P.exp_for(lv + 1, base['curve']) and met_lv == lv, '経験値・出会ったレベル')
    ok(d['evs'] == [0] * 6 and d['pp_bonus'] == 0 and d['pokerus'] == 0 and d['held_item'] == 0, '努力値など')
    names = {v: k for k, v in SD.move_ids().items()}
    ok(all(d['pp'][k] == (SD.move_pp()[names[m]] if m else 0) for k, m in enumerate(d['moves'])), 'PP')
    fate, nat_rib = bool(d['ribbons'] >> 31), bool(d['ribbons'] & D.RIBBON_NATIONAL)
    other_rib = d['ribbons'] & 0x7FFFFFFF & ~D.RIBBON_NATIONAL
    ok(other_rib == 0, 'ほかのリボン')
    sec = i['section']
    if sec.startswith('固定シンボル'):
        want = {380: (D.VER['R'], 73, False, D.RUBY_TRAINER), 381: (D.VER['E'], 73, True, R.EMERALD_TRAINER),
                151: (D.VER['E'], 201, True, R.EMERALD_TRAINER)}[i['national']]
        ok(game == want[0] and d['met_location'] == want[1] and fate == want[2] and not nat_rib, '産地・場所・運命的な出会い')
        ok((d['tid'], d['sid']) == (want[3]['tid'], want[3]['sid']), '親 ID')
        ok(find_method1(d['pid'], d['ivs']) is not None, 'Method 1 の並びが無い')
        ok(d['ability'] == ((d['pid'] & 1) if has2 else 0), '特性の番号')
        ok(d['moves'] == ([SD.move_ids()[n] for n in SD.wild_moves(sp_name, lv)] + [0] * 4)[:4], '技（そのレベルの野生の技）')
    elif sec.startswith('コロシアムのダーク'):
        enc = next(e for e in colo['Shadow'] if e['species'] == i['national'] and e['location'] == d['met_location'])
        ok(game == R.CXD and nat_rib and not fate and lv == enc['level'], '産地・ナショナルリボン・レベル')
        ok(d['moves'] == enc['moves'], '技')
        ok((d['tid'], d['sid']) == (R.COLO_TRAINER['tid'], R.COLO_TRAINER['sid']), '親 ID')
        origins = find_cxd(d['pid'], d['ivs'], d['ability'], has2)
        ok(origins, 'CXD の並びが無い')
        ok(any(R.lock_ok(teams[enc['team']], s) for s in origins), 'チームの決まりに合わない')
    elif sec.startswith('カードe＋'):
        enc = next(e for e in colo['EReader'] if e['species'] == i['national'])
        ok(game == R.CXD and nat_rib and not fate and d['met_location'] == 128 and d['ivs'] == [0] * 6, '産地・場所・個体値 0')
        ok(d['moves'] == enc['moves'] and d['ability'] == 0, '技・特性')
        team = teams[enc['team']]
        ok(team[0][-1].matches(d['pid']), '性格・性別の決まり')
        ok(any(R.lock_ok(team, s) for s in find_ereader(d['pid'])), 'チームの決まりに合わない')
    elif sec == 'XD のイーブイ':
        s = i['seed']
        ok((d['tid'], d['sid']) == (R.xnext(s) >> 16, R.xnext(s, 2) >> 16), 'ID が始まりの seed と合わない')
        ok(d['pid'] == ((R.xnext(s, 8) >> 16) << 16 | (R.xnext(s, 9) >> 16)), 'PID')
        ok(d['ivs'] == R.ivs_cxd(R.iv15(R.xnext(s, 5)), R.iv15(R.xnext(s, 6))), '個体値')
        ok(R.name_screen_ok(R.xprev1000(s)), '名前入力画面から来られない seed')
        ok(game == R.CXD and fate and d['met_location'] == 0 and d['moves'] == [33, 39, 44, 28], '産地・運命的な出会い・技')
    elif sec == 'XD の贈り物':
        ok(game == R.CXD and fate and d['met_location'] == 16 and lv == 5, '産地・運命的な出会い・場所')
        ok(find_cxd(d['pid'], d['ivs'], d['ability'], has2), 'CXD の並びが無い')
    else:
        ok(False, f'知らない種類 {sec}')
    return errs


def main():
    import gametext as T
    tid, sid, ot = 36768, 59891, T.encode(me.NAME, end=False)
    res, skipped = R.build()
    teams, colo = R.load_locks(), R.load_colo()
    xd_ids = {(i['tid'], i['sid']) for _, i in res if i['section'] == 'XD のイーブイ'}
    bad = 0
    for raw, i in res:
        if 'row' in i:
            e = DC.check_one(raw, i, tid, sid, ot)
            if not P.is_shiny(i['pid'], i['tid'], i['sid']):
                e.append('色違いでない')
        else:
            e = check_other(raw, i, teams, colo)
            if i['section'] == 'XD の贈り物' and (i['tid'], i['sid']) not in xd_ids:
                e.append('親が XD のイーブイの親と違う')
        if e:
            bad += 1
            print(f"× {i['section']} {i['national']} {i.get('comment') or i.get('where') or ''}: " + ' / '.join(e))
    print(f'{len(res)} 匹／問題のある個体: {bad}')
    return 0 if not bad else 1


if __name__ == '__main__':
    sys.exit(main())
