"""第 3 世代の希少ポケモンの調査結果を、データベース（JSON）と説明書（Markdown）に書き出す。

2026-12-14 ユーザーの調査依頼（「第3世代 希少ポケモン収集・生成仕様調査リスト」）への答え。
根拠は PKHeX のソース（external/ref/PKHeX、kwsch/PKHeX master 86d58ed、2026-12-12）と、
同じ作り方で手元で計算した数（dist3.py の PID の作り方を使う）。推測では埋めず、分からない所は null。

書き出す物（data/ は gitignore、docs/ はコミットしてよい）:
  data/rare_pokemon_gen3.json         調査リストの 1 行ずつ（001〜060）と、見つけた追加・訂正
  data/distribution_events_gen3.json  配信（EncountersWC3・PCJP・PCNY）とコロシアム・XD の贈り物の一覧
  data/pid_generation_methods.json    PID・個体値の作り方
  data/shiny_restrictions_gen3.json   出会い方ごとの色違いの決まりと、色違いの数（有限のものは数えた）
  docs/RARE_POKEMON_GEN3.md / docs/RARE_POKEMON_SOURCES.md

  python frlg_debug_system/tools/analysis/rare_gen3.py
"""
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
GAME = HERE.parents[2]
sys.path[:0] = [str(HERE.parent / 'installer'), str(GAME / 'scripts'), str(GAME / 'src')]
import dist3 as D  # noqa: E402
import shiny_dex as SD  # noqa: E402

PKHEX = 'kwsch/PKHeX@86d58ed'
P_GEN3 = 'PKHeX.Core/Legality/Encounters'
SRC = {
    'wc3': f'{P_GEN3}/Data/Gen3/EncountersWC3.cs',
    'gift3': f'{P_GEN3}/Templates/Gen3/Gifts/EncounterGift3.cs',
    'colo': f'{P_GEN3}/Data/Gen3/Encounters3Colo.cs',
    'colo_shadow_t': f'{P_GEN3}/Templates/Gen3/Colo/EncounterShadow3Colo.cs',
    'colo_lock': f'{P_GEN3}/Data/Gen3/Encounters3ColoShadow.cs',
    'colo_starter': f'{P_GEN3}/Templates/Gen3/Colo/EncounterStarter3Colo.cs',
    'colo_gift_t': f'{P_GEN3}/Templates/Gen3/Colo/EncounterGift3Colo.cs',
    'xd': f'{P_GEN3}/Data/Gen3/Encounters3XD.cs',
    'xd_shadow_t': f'{P_GEN3}/Templates/Gen3/XD/EncounterShadow3XD.cs',
    'xd_static_t': f'{P_GEN3}/Templates/Gen3/XD/EncounterStatic3XD.cs',
    'rse': f'{P_GEN3}/Data/Gen3/Encounters3RSE.cs',
    'frlg': f'{P_GEN3}/Data/Gen3/Encounters3FRLG.cs',
    'static3_t': f'{P_GEN3}/Templates/Gen3/EncounterStatic3.cs',
    'ny': f'{P_GEN3}/Templates/Gen3/Gifts/EncounterGift3NY.cs',
    'jpn': f'{P_GEN3}/Templates/Gen3/Gifts/EncounterGift3JPN.cs',
    'wishmkr': 'PKHeX.Core/Legality/RNG/ClassicEra/Gen3/Wishmkr.cs',
    'channel': 'PKHeX.Core/Legality/RNG/ClassicEra/Gen3/ChannelJirachi.cs',
    'pcjp5': 'PKHeX.Core/Legality/RNG/ClassicEra/Gen3/PCJPFifthAnniversary.cs',
    'mystry': 'PKHeX.Core/Legality/RNG/ClassicEra/Gen3/MystryMew.cs',
    'ribbon_rules': 'PKHeX.Core/Legality/Verifiers/Ribbons/RibbonRules.cs',
    'ribbon_ev3': 'PKHeX.Core/Legality/Verifiers/Ribbons/RibbonVerifierEvent3.cs',
    'cxd': 'PKHeX.Core/Legality/RNG/CXD/MethodCXD.cs',
}
NATURES_JA = ['がんばりや', 'さみしがり', 'ゆうかん', 'いじっぱり', 'やんちゃ', 'ずぶとい', 'すなお', 'のんき', 'わんぱく', 'のうてんき',
              'おくびょう', 'せっかち', 'まじめ', 'ようき', 'むじゃき', 'ひかえめ', 'おっとり', 'れいせい', 'てれや', 'うっかりや',
              'おだやか', 'おとなしい', 'なまいき', 'しんちょう', 'きまぐれ']
FIELDS = ['id', 'rank', 'national', 'name_ja', 'name_en', 'condition', 'event', 'period', 'region', 'games', 'language',
          'ot', 'tid', 'sid', 'pid', 'pid_method', 'prng', 'seed_space', 'advances', 'iv_method', 'pid_iv_correlation',
          'shiny_possible', 'shiny_guard', 'shiny_count', 'nature', 'gender', 'ability', 'met_location', 'met_level',
          'fateful', 'ball', 'moves', 'special_moves', 'ribbons', 'game_flag', 'rng_reproducible', 'ace_reproducible',
          'device_reproducible', 'pkhex_legal', 'provenance', 'status', 'sources', 'notes']
# provenance（入手の履歴の種類。ユーザーの依頼の 9 章）
#   legit_original  … 当時の正規の入手経路
#   event_replay    … 当時の入手イベント・生成処理を再現（この FR で配信の台本を動かす、正規の乱数調整など）
#   direct_write    … 個体データを直接作って書き込む（dist3 などで作り、ACE で箱に書く）


def names(national):
    sp = D.national_to_species()[national]
    return SD.jp_name(sp).replace('-', 'ー'), D.english_names()[sp].title()


def E(id_, rank, national, condition, **kw):
    ja, en = names(national)
    d = {k: None for k in FIELDS}
    d.update(id=id_, rank=rank, national=national, name_ja=ja, name_en=en, condition=condition,
             provenance=None, status='UNRESEARCHED', sources=[], notes=[])
    d.update(kw)
    return d


# ---------------------------------------------------------------- 計算で確かめる数
def wishmkr_list():
    out = []
    for u in D.wishmkr_shiny_seeds():
        pid, s = D.pid_regular(u, 20043)
        iv32, _ = D.ivs_seq(s)
        ivs = D.ivs_of(iv32)                                   # HP 攻 防 素早 特攻 特防（内部の並び）
        out.append(dict(seed=f'{u:04X}', pid=f'{pid:08X}', nature=NATURES_JA[pid % 25],
                        ivs_hp_atk_def_spe_spa_spd=list(ivs), iv_total=sum(ivs)))
    return out


def counts():
    lc = D.lc
    fr = 36768 ^ 59891
    ruby = D.RUBY_TRAINER['tid'] ^ D.RUBY_TRAINER['sid']

    def regular(idxor, cands):
        return sum(1 for u in cands if D.shiny3(idxor, D.pid_regular(u, idxor)[0]))
    c = {'wishmkr': len(D.wishmkr_shiny_seeds()),
         'berry_fix_jp': sum(1 for u in range(214) if D.shiny3(21121, D.pid_force_shiny(u, 21121)[0])),
         'berry_fix_en': sum(1 for u in range(214) if D.shiny3(30317, D.pid_force_shiny(u, 30317)[0])),
         'pokepark_ds_eggs_ruby_hatcher': regular(ruby, range(0x10000)),
         'pokepark_ds_eggs_fr_hatcher': regular(fr, range(0x10000))}
    pc = {}
    for sp, wish in ((172, False), (172, True), (280, False), (280, True), (359, False), (359, True), (371, False), (371, True)):
        ts = [lc(u, 2) for u in range(0x10000) if D.pcjp5_match(sp, True, wish, u)]
        ta = [lc(u, 2) for u in range(0x10000) if D.pcjp5_match(sp, False, wish, u)]
        pc[f"{sp}{'_wish' if wish else ''}"] = dict(ts_seeds=len(ts), ta_seeds=len(ta), ta_shiny_ruby_hatcher=regular(ruby, ta))
    c['pcjp5_eggs'] = pc
    return c


def colo_shadow_species():
    t = (GAME.parents[1] / 'external/ref/PKHeX' / SRC['colo']).read_text(encoding='utf-8')
    body = t.split('EncounterShadow3Colo[] Shadow')[1].split('EReader')[0]
    out = []
    for n in re.findall(r'Species = (\d+)', body):
        name = names(int(n))[0]
        if name not in out:
            out.append(name)
    return out


# ---------------------------------------------------------------- 調査リスト（ユーザーの 001〜060）
def entries(cnt, wish):
    s = SRC
    INF = '無数（32 ビットの seed。全部は集められない）'
    L = []
    L.append(E('001', 'SSS', 385, '色違い・WISHMKR', event='WISHMKR（ポケモンコロシアム 予約特典ディスク・北米）', region='北米',
               games=['R', 'S'], language='English', ot='WISHMKR', tid=20043, sid=0, pid_method='BACD_R', prng='LCRNG（GBA）',
               seed_space='16 ビット（0x0000〜0xFFFF）', iv_method='PID の直後の 2 回（C, D）', pid_iv_correlation='あり（BACD_R）',
               shiny_possible=True, shiny_guard='なし（Shiny.Random）', shiny_count=cnt['wishmkr'], met_level=5,
               moves=['ねがいごと', 'ねんりき', 'ねむる'], fateful=False, ball='モンスターボール',
               rng_reproducible=True, ace_reproducible=True, device_reproducible=None, pkhex_legal=True,
               provenance='direct_write', status='REPRODUCIBLE', sources=[s['wc3'], s['gift3'], s['wishmkr']],
               notes=['9 通りを全部作った（dist3.build_shiny_events）。ネットの情報と数が合い、PID C90E8744・7B053548 が一致',
                      '9 通り: ' + ', '.join(f"{w['pid']}({w['nature']})" for w in wish)]))
    L.append(E('002', 'SSS', 385, '色違い・CHANNEL', event='ポケモンチャンネル（GC）', region='北米・欧州', games=['R', 'S'],
               ot='CHANNEL', tid=40122, sid='乱数で決まる', pid_method='Channel（XDRNG）', prng='XDRNG（GC）', seed_space='32 ビット',
               shiny_possible=True, shiny_guard='なし（Shiny.Random）', shiny_count=INF, met_level=5,
               moves=['ねがいごと', 'ねんりき', 'ねむる'], rng_reproducible=True, ace_reproducible=True, pkhex_legal=True,
               provenance='direct_write', status='REPRODUCIBLE', sources=[s['wc3'], s['channel']],
               notes=['色違いの中で個体値の良い 1 匹を作った。持ち物（ヤタピ/カムラ）・産地（R/S）・親の性別も乱数で決まる']))
    for i, (n, ja) in enumerate(((212, 'ハッサム'), (175, 'トゲピー'), (179, 'メリープ'))):
        L.append(E(f'{3 + i:03d}', 'SSS', n, '色違い・日本版コロシアム・カードe＋', event='カードe＋の部屋（日本版コロシアムのみ）',
                   region='日本', games=['COLO'], language='Japanese', pid_method='相関なし（PIDType.None）。性格・性別はチームの決まりで固定',
                   prng='XDRNG（GC）', shiny_possible=True, shiny_guard='なし（Shiny.Random。持ち主の ID と比べる）', shiny_count=INF,
                   iv_method='個体値はすべて 0', met_location='カードe＋の部屋（128）', rng_reproducible=None, ace_reproducible=None,
                   device_reproducible=False, pkhex_legal=True, provenance='direct_write', status='VERIFIED',
                   ribbons=['ナショナルリボン（リライブ後、必須）'], sources=[s['colo'], s['colo_shadow_t'], s['colo_lock']],
                   notes=['PKHeX は色違いを作れる（SetPINGA_EReader）。日本版コロシアムとカードe＋が要るので、この FR の実機では再現できない',
                          'レベル: トゲピー 20・メリープ 37・ハッサム 50']))
    L.append(E('006', 'SSS', 151, '色違い・さいはてのことう・日本語版エメラルド', event='ふるびたかいず（日本のみ配信）',
               region='日本', games=['E'], pid_method='Method 1', prng='LCRNG（GBA）', seed_space='32 ビット', met_level=30,
               met_location='さいはてのことう（201）', fateful=True, shiny_possible=True, shiny_guard='なし', shiny_count=INF,
               rng_reproducible=True, device_reproducible=False, pkhex_legal=True, status='VERIFIED',
               sources=[s['rse'], s['static3_t']], notes=['エメラルドだけ。ファイアレッドでは出会えない']))
    pcny = ((113, 'あまいかおり'), (115, 'あくび'), (83, 'あくび'), (108, 'いやしのすず'), (102, 'あまいかおり'), (96, 'はらだいこ'))
    for i, (n, mv) in enumerate(pcny):
        L.append(E(f'{7 + i:03d}', 'SSS', n, '色違い・PCNY配布・ねがいごと', event='PCNY Wish Eggs（ふしぎなカード、2004/12/16〜2005/01/02）',
                   period='2004-12-16〜2005-01-02', region='北米（PCNY）', games=['FR', 'LG'], pid_method='Method 2（タマゴ）',
                   prng='LCRNG（GBA）', seed_space='32 ビット', shiny_possible=True, shiny_guard='なし（孵した人の ID と比べる）',
                   shiny_count=INF, met_level=0, fateful=True, moves=['ねがいごと', mv], game_flag='ふしぎなカードのタマゴ',
                   rng_reproducible=True, ace_reproducible=True, device_reproducible=True, pkhex_legal=True,
                   provenance='event_replay', status='VERIFIED', sources=[s['wc3'], s['gift3']],
                   notes=['ポケモンセンターの配信機（Distribution3NY・色違いにならない）とは別物。ふしぎなカードで FRLG に届くタマゴ',
                          'FRLG のタマゴなので、この FR で配信の台本（RamScript）を動かして受け取れば「当時の生成処理の再現」になる',
                          '色違いの数は孵す人の ID ごとに 2^32/8192 ほどあり、全部は集められない。1 種類 1 匹が現実的']))
    L.append(E('013', 'SS', 386, '色違い・たんじょうのしま', event='オーロラチケット', games=['FR', 'LG', 'E'],
               pid_method='Method 1', prng='LCRNG（GBA）', seed_space='32 ビット', met_level=30, fateful=True,
               shiny_possible=True, shiny_guard='なし', shiny_count=INF, rng_reproducible=True, device_reproducible=True,
               pkhex_legal=True, provenance='event_replay', status='VERIFIED', sources=[s['frlg'], s['rse'], s['static3_t']],
               notes=['FR ではアタックフォルム（Form 1）。この FR はオーロラチケットの旗を立て済みなので、乱数調整で正規に狙える',
                      'メモリの計画「マスターボール 99 個 → 伝説を乱数で」の対象']))
    L.append(E('014', 'SS', 172, '色違い・なみのり・ポケモンボックスRS', event='ポケモンボックス ルビー＆サファイア（ＡＺＵＳＡ）',
               games=['R', 'S', 'E', 'FR', 'LG'], ot='ＡＺＵＳＡ（受け取りはタマゴ。孵した人が親）', pid_method='BACD_U（タマゴ）',
               prng='LCRNG（GBA）', seed_space='32 ビット', shiny_possible=True, shiny_guard='なし', shiny_count=INF,
               moves=['でんきショック', 'あまえる', 'なみのり'], special_moves=['なみのり'], rng_reproducible=True, pkhex_legal=True,
               provenance='direct_write', status='VERIFIED', sources=[s['wc3']]))
    for i, n in enumerate((243, 244, 245)):
        L.append(E(f'{15 + i:03d}', 'SS', n, '色違い・コロシアム・ダークポケモン由来', event='ポケモンコロシアム（ダーク）', games=['COLO'],
                   pid_method='CXD（XDRNG・チームの決まり First）', prng='XDRNG（GC）', seed_space='32 ビット', met_level=40,
                   shiny_possible=True, shiny_guard='なし（コロシアムは Shiny.Random。XD とは違う）', shiny_count=INF,
                   ribbons=['ナショナルリボン（リライブ後、必須）'], device_reproducible=False, pkhex_legal=True,
                   provenance='direct_write', status='VERIFIED', sources=[s['colo'], s['colo_shadow_t'], s['ribbon_rules']]))
    for id_, n, mv in (('018', 300, 'ネコにこばん'), ('019', 263, 'しんそく'), ('024', 333, 'みねうち')):
        L.append(E(id_, 'SS', n, f'色違い・{mv}・ポケモンボックスRS', event='ポケモンボックス ルビー＆サファイア（ＡＺＵＳＡ）',
                   pid_method='BACD_U（タマゴ）', prng='LCRNG（GBA）', seed_space='32 ビット', shiny_possible=True,
                   shiny_guard='なし', shiny_count=INF, special_moves=[mv], rng_reproducible=True, pkhex_legal=True,
                   provenance='direct_write', status='VERIFIED', sources=[s['wc3']]))
    L.append(E('020', 'SS', 263, '色違い・きのみ問題修正配布・RUBY', event='きのみの問題を直すプログラム', games=['S'],
               ot='ルビー（日本）／RUBY（英語）', tid='21121（日本）／30317（英語）', sid=0, pid_method='BACD_RBCD（必ず色違い）',
               seed_space='214 通り', shiny_possible=True, shiny_guard='必ず色違い（Shiny.Always）',
               shiny_count=f"日本 {cnt['berry_fix_jp']}・英語 {cnt['berry_fix_en']}", met_level=5, pkhex_legal=True,
               rng_reproducible=True, provenance='direct_write', status='REPRODUCIBLE', sources=[s['wc3'], s['gift3']],
               notes=['すでに配信の組み立て（dist3）に入っていて、色違いで作れる']))
    L.append(E('021', 'SS', 263, '色違い・きのみ問題修正配布・SAPHIRE', event='きのみの問題を直すプログラム', games=['S'],
               ot='サファイア（日本）／SAPHIRE（英語。綴りは配信どおり）', tid='21121（日本）／30317（英語）', sid=0,
               pid_method='BACD_RBCD（必ず色違い）', seed_space='214 通り', shiny_possible=True, shiny_guard='必ず色違い',
               shiny_count=f"日本 {cnt['berry_fix_jp']}・英語 {cnt['berry_fix_en']}", pkhex_legal=True,
               provenance='direct_write', status='REPRODUCIBLE', sources=[s['wc3']]))
    for id_, n in (('022', 249), ('023', 250)):
        L.append(E(id_, 'SS', n, '色違い・へそのいわ', event='しんぴのチケット', games=['FR', 'LG', 'E'], pid_method='Method 1',
                   prng='LCRNG（GBA）', seed_space='32 ビット', met_level=70, fateful=True, shiny_possible=True,
                   shiny_guard='なし', shiny_count=INF, rng_reproducible=True, device_reproducible=True, pkhex_legal=True,
                   provenance='event_replay', status='VERIFIED', sources=[s['frlg'], s['static3_t']],
                   notes=['この FR はしんぴのチケットの旗を立て済み。乱数調整で正規に狙える']))
    for id_, n in (('025', 380), ('026', 381)):
        L.append(E(id_, 'SS', n, '色違い・みなみのことう', event='むげんのチケット', games=['R', 'S', 'E'], pid_method='Method 1',
                   met_level=50, shiny_possible=True, shiny_guard='なし', shiny_count=INF, device_reproducible=False,
                   pkhex_legal=True, status='VERIFIED', sources=[s['rse']],
                   notes=['ルビー・サファイア・エメラルドだけ。ファイアレッドには みなみのことう が無い']))
    colo = [('027', 296), ('028', 153), ('029', 156), ('030', 159)]
    for id_, n in colo:
        L.append(E(id_, 'S', n, '色違い・コロシアム・ダーク（リライブ済み）', games=['COLO'], pid_method='CXD',
                   shiny_possible=True, shiny_guard='なし', shiny_count=INF, ribbons=['ナショナルリボン（必須）'],
                   pkhex_legal=True, provenance='direct_write', status='VERIFIED', sources=[s['colo']]))
    L.append(E('031', 'S', 296, 'ブラッキー以外の入手可能なダークポケモン全種', status='VERIFIED', sources=[s['colo']],
               notes=[f'コロシアムのダークは PKHeX の Encounters3Colo.Shadow に {len(colo_shadow_species())} 種（重複を除く）: ' + '・'.join(colo_shadow_species()),
                      'ブラッキー・エーフィは最初のパートナーでダークではない（色違いにならない: Shiny.Never）']))
    L[-1]['name_ja'] = '（一覧）'
    L[-1]['name_en'] = '(list)'
    L[-1]['national'] = None
    for id_, n in (('032', 248), ('033', 376), ('035', 214), ('036', 241), ('037', 200), ('038', 198), ('039', 225),
                   ('040', 235), ('041', 359)):
        L.append(E(id_, 'S', n, '色違い・コロシアム・ダーク（リライブ済み）', games=['COLO'], pid_method='CXD',
                   shiny_possible=True, shiny_guard='なし', shiny_count=INF, ribbons=['ナショナルリボン（必須）'],
                   pkhex_legal=True, provenance='direct_write', status='VERIFIED', sources=[s['colo']]))
    L.append(E('034', 'S', 373, 'ボーマンダ（コロシアムでの入手可否）', status='IMPOSSIBLE', sources=[s['colo'], s['xd'], s['xd_shadow_t']],
               shiny_possible=False, notes=['コロシアムのダークにはいない。XD のダーク（エルデス、Lv50）で、XD のダークは色違いにならない（Shiny.Never）']))
    L.append(E('042', 'S', 208, 'ハガネール（ダーク）', status='IMPOSSIBLE', sources=[s['colo'], s['xd']], shiny_possible=False,
               notes=['コロシアム・XD のどちらのダーク一覧にもいない']))
    # 5. 色違い以外
    nev = 'BACD_R_A（色違いなら PID を直す。Shiny.Never）'
    for id_, n, cond, ot, tid, extra in (
            ('043', 251, 'アゲト', 'アゲト', 31121, 'コロシアムのおまけ（日本のみ）。EncounterGift3Colo は Shiny.Never'),
            ('044', 251, '10 ANIV', '10 ANIV', 10, 'Journey Across America（英語）'),
            ('045', 385, 'ネガイボシ', 'ネガイボシ', 30719, 'BACD_TA と BACD_U_AX（受け取った人の性別）の 2 通り'),
            ('046', 385, 'タナバタ・年度別', 'タナバタ', '40707（2004）／50707（2005）／60707（2006）', '年ごとに ID と親の性別の決まりが違う'),
            ('047', 151, 'ハドウ', 'ハドウ', 50716, ''), ('048', 151, 'Aura', 'Aura', 20078, '言語は 5 か国語'),
            ('049', 151, 'MYSTRY', 'MYSTRY', 6930, 'BACD_M（決まった 86 個の seed とその兄弟だけ）'),
            ('050', 386, 'SPACE C', 'SPACE C', 10, ''), ('051', 386, 'DOEL', 'DOEL', 28606, ''),
            ('053', 375, 'フェスタ・ROCKS', 'フェスタ／ROCKS', 2005, 'ナショナルリボン付き（配信の決まり）'),
            ('054', 25, 'そらをとぶ・限定配布', '10 ANIV', 6808, 'Party of the Decade（英語）。技 なみのり なし')):
        L.append(E(id_, 'A', n, cond, ot=ot, tid=tid, pid_method=nev if id_ not in ('043', '049') else ('CXD（Shiny.Never）' if id_ == '043' else 'BACD_M（Shiny.Never）'),
                   shiny_possible=False, shiny_guard='色違いにならない', pkhex_legal=True, provenance='direct_write',
                   status='REPRODUCIBLE', sources=[s['wc3'] if id_ != '043' else s['rse'], s['gift3'] if id_ != '043' else s['colo_gift_t']],
                   notes=[extra] if extra else []))
    L.append(E('052', 'A', 249, 'XD001由来', event='ポケモンXD（ダーク、グリーザ）', games=['XD'], pid_method='CXD（XD のダークは色違い禁止）',
               shiny_possible=False, shiny_guard='Shiny.Never', ribbons=['ナショナルリボン（必須）'], pkhex_legal=True,
               status='VERIFIED', sources=[s['xd'], s['xd_shadow_t']], notes=['Lv50。技 エアロブラスト・ちょうはつ・じしん・ハイドロポンプ']))
    L.append(E('055', 'A', 25, 'なみのり・限定配布', status='IMPOSSIBLE', shiny_possible=None,
               sources=[s['wc3']], notes=['PKHeX の第 3 世代の配信に、なみのりを覚えたピカチュウはいない',
                                          'なみのりのピカチュウ系は ポケモンボックスのピチュー（014）から進化させる形だけ']))
    L.append(E('056', 'A', 359, 'PCNY配布・ねがいごと', event='PCNY Box', ot='PCNYc', tid='1〜2999', pid_method='BACD_U_AX（色違い禁止）',
               shiny_possible=False, shiny_guard='Shiny.Never', moves=['かまいたち', 'にらみつける', 'つるぎのまい', 'ねがいごと'],
               pkhex_legal=True, provenance='direct_write', status='REPRODUCIBLE', sources=[s['ny']]))
    for id_, n, cond in (('057', 333, 'XD由来・うたう以外の特殊技'), ('058', 111, 'XD由来・てだすけ'), ('059', 143, 'XD由来・じばく')):
        L.append(E(id_, 'A', n, cond, status='IMPOSSIBLE', sources=[s['xd']],
                   notes=['PKHeX の XD のダーク一覧・贈り物・交換に該当なし' + (
                       '（XD のダークのカビゴンは じわれ・リフレッシュ・のろい・のしかかり。じばく なし）' if n == 143 else
                       '（XD のダークにいるのはサイドン。サイホーンはいない）' if n == 111 else
                       '（XD のダークにいるのはチルタリス。チルットはいない）')]))
    L.append(E('060', 'A', 151, 'その他・第3世代限定の特殊技・配布個体', status='RESEARCHING', sources=[s['wc3']],
               notes=['配信 285 件は distribution_events_gen3.json に全部ある。特殊技の洗い出しは未']))
    L[-1]['name_ja'] = '（その他）'
    L[-1]['name_en'] = '(others)'
    L[-1]['national'] = None
    return L


def additions(cnt):
    """リストに無かったが、条件（色違いになり、数が決まっている／希少）に当たる物"""
    s = SRC
    pc = cnt['pcjp5_eggs']
    A = []
    A.append(E('X01', 'SSS', 172, '色違い・ポケモンセンター5周年タマゴ（BACD_TS・必ず色違い）',
               event='ポケセン5周年タマゴ（2003/04/25〜05/18、日本）', region='日本', games=['R'], pid_method='BACD_TS',
               seed_space='16 ビット（重み付きの表で絞る）', shiny_possible=True, shiny_guard='必ず色違い',
               shiny_count=f"フラフラダンス {pc['172']['ts_seeds']}・ねがいごと {pc['172_wish']['ts_seeds']}",
               moves=['でんきショック', 'あまえる', 'フラフラダンス or ねがいごと'], pkhex_legal=True, provenance='direct_write',
               status='VERIFIED', sources=[s['wc3'], s['pcjp5']],
               notes=['すでに dist3 に入っている（色違いで作れる）']))
    A.append(E('X02', 'SS', 54, '色違い・ポケパーク DS のタマゴ（BACD_R、16 ビット）', event='ポケパーク DS ダウンロードプレイ（2005）',
               region='日本', games=['R'], pid_method='BACD_R（タマゴ）', seed_space='16 ビット', shiny_possible=True,
               shiny_guard='なし（孵した人の ID と比べる）',
               shiny_count=f"孵す人ごとに有限。dist3 のルビーの親 {cnt['pokepark_ds_eggs_ruby_hatcher']}・この FR の ID {cnt['pokepark_ds_eggs_fr_hatcher']}",
               pkhex_legal=True, provenance='direct_write', status='VERIFIED', sources=[s['wc3']],
               notes=['15 種類（コダック・ピチュー…ソーナノ）。ルビーで孵す体なので、親は dist3 の架空のルビーの主人公になる（=直接書き込み）']))
    A.append(E('X03', 'S', 133, '色違い・XD のイーブイ／ジョウトの御三家（贈り物）', games=['XD'], pid_method='CXD',
               shiny_possible=True, shiny_guard='なし（EncounterStatic3XD は Shiny.Random）', shiny_count='無数',
               pkhex_legal=True, status='VERIFIED', sources=[s['xd'], s['xd_static_t']],
               notes=['XD のダークは色違い禁止だが、最初のイーブイと御三家（チコリータ・ヒノアラシ・ワニノコ Lv5）は色違いになれる']))
    return A


def restrictions(cnt):
    s = SRC
    return [
        dict(kind='WC3 配信（BACD_R・Shiny.Random）', example='WISHMKR ジラーチ', shiny='可', count=cnt['wishmkr'], source=s['wc3']),
        dict(kind='WC3 配信（BACD_R_A / BACD_U_AX・Shiny.Never）', example='10ANIV・Aura・ハドウ・タナバタ・ネガイボシ・フェスタ',
             shiny='不可（PID を直す）', count=0, source=s['gift3']),
        dict(kind='BACD_RBCD（Shiny.Always）', example='きのみ修正のジグザグマ', shiny='必ず', count=dict(jp=cnt['berry_fix_jp'], en=cnt['berry_fix_en']),
             source=s['gift3']),
        dict(kind='BACD_M（Shiny.Never）', example='MYSTRY ミュウ', shiny='不可', count=0, source=s['mystry']),
        dict(kind='Channel', example='CHANNEL ジラーチ', shiny='可', count='無数', source=s['channel']),
        dict(kind='PCJP 配信機（Distribution3JPN）', example='ポケセンのピカチュウなど', shiny='不可', count=0, source=s['jpn']),
        dict(kind='PCNY 配信機（Distribution3NY）', example='PCNY の 50 件', shiny='不可', count=0, source=s['ny']),
        dict(kind='ふしぎなカードのタマゴ（Method 2）', example='PCNY Wish Eggs・PCJP Egg Present・ポケパーク', shiny='可（孵した人と比べる）',
             count='無数', source=s['wc3']),
        dict(kind='ポケモンボックスのタマゴ（BACD_U）', example='なみのりピチュー', shiny='可', count='無数', source=s['wc3']),
        dict(kind='ポケセン5周年タマゴ', example='ピチュー（TS は必ず色違い）・ラルトス・アブソル・タツベイ（TA）', shiny='TS 必ず／TA 偶然',
             count=cnt['pcjp5_eggs'], source=s['pcjp5']),
        dict(kind='GBA の固定シンボル（Method 1）', example='デオキシス・ルギア・ホウオウ・ラティ・さいはてのミュウ', shiny='可', count='無数',
             source=s['static3_t']),
        dict(kind='コロシアムのダーク（CXD）', example='ライコウ・エンテイ・スイクンほか', shiny='可', count='無数', source=s['colo_shadow_t']),
        dict(kind='コロシアムのカードe＋（日本）', example='トゲピー・メリープ・ハッサム', shiny='可（性格・性別固定、個体値 0）', count='無数',
             source=s['colo_shadow_t']),
        dict(kind='コロシアムの最初のパートナー', example='エーフィ・ブラッキー', shiny='不可（Shiny.Never）', count=0, source=s['colo_starter']),
        dict(kind='コロシアムの贈り物（EncounterGift3Colo）', example='アゲトセレビィ・コロシアムピカチュウ・バトルやまホウオウ・ギンザルのプラスル',
             shiny='不可（Shiny.Never）', count=0, source=s['colo_gift_t']),
        dict(kind='XD のダーク', example='XD001 ルギア・ボーマンダほか 90 件', shiny='不可（Shiny.Never）', count=0, source=s['xd_shadow_t']),
        dict(kind='XD の贈り物（EncounterStatic3XD）', example='イーブイ・御三家', shiny='可', count='無数', source=s['xd_static_t']),
    ]


METHODS = [
    dict(name='Method 1', prng='LCRNG', pid='1 回目の上 16 ビット＝PID の下、2 回目＝PID の上', ivs='続く 2 回（C, D）', used_by='GBA の固定シンボル・野生'),
    dict(name='Method 2', prng='LCRNG', pid='Method 1 と同じ', ivs='1 回とばして次の 2 回', used_by='ふしぎなカードのタマゴ'),
    dict(name='Method 4', prng='LCRNG', pid='Method 1 と同じ', ivs='1 つ目はすぐ次、2 つ目は 1 回とばして', used_by='VBlank が挟まった時（トゲピーの贈り物など）'),
    dict(name='Method H1/H2/H4', prng='LCRNG', pid='性格を先に決めて合う PID を探す', ivs='', used_by='GBA の野生'),
    dict(name='BACD_R', prng='LCRNG（seed 16 ビット）', pid='PID 上＝1 回目の上 16、下＝2 回目の上 16', ivs='続く 2 回', used_by='WISHMKR・ポケパーク DS'),
    dict(name='BACD_R_A', prng='同上', pid='色違いなら (PID+8)&~7', ivs='続く 2 回', used_by='日本・海外の多くの配信'),
    dict(name='BACD_U / BACD_U_AX', prng='LCRNG（seed 32 ビット）', pid='U は BACD_R と同じ、AX は色違いにならない式', ivs='続く 2 回', used_by='ポケモンボックス・PCNY'),
    dict(name='BACD_RBCD', prng='LCRNG（seed 0〜213）', pid='必ず色違いになる式', ivs='', used_by='きのみ修正'),
    dict(name='BACD_M', prng='LCRNG（決まった seed）', pid='', ivs='', used_by='MYSTRY ミュウ'),
    dict(name='BACD_TA / BACD_TS', prng='LCRNG（16 ビット＋重み付き表）', pid='TS は必ず色違い', ivs='', used_by='ポケセン5周年タマゴ'),
    dict(name='Channel', prng='XDRNG', pid='SID も乱数、色違いの扱いは独自', ivs='5 ビットずつ 6 回', used_by='CHANNEL ジラーチ'),
    dict(name='CXD', prng='XDRNG', pid='チームの決まり（NPCLock）を満たすまで回す', ivs='', used_by='コロシアム・XD'),
    dict(name='CXD_ColoStarter', prng='XDRNG', pid='男で色違いでない', ivs='', used_by='コロシアムのエーフィ・ブラッキー'),
]


def main():
    data, docs = GAME / 'data', GAME / 'docs'
    cnt = counts()
    wish = wishmkr_list()
    L = entries(cnt, wish)
    A = additions(cnt)
    (data / 'rare_pokemon_gen3.json').write_text(json.dumps(dict(
        generated='2026-12-14', basis=PKHEX, statuses=['UNRESEARCHED', 'RESEARCHING', 'VERIFIED', 'REPRODUCIBLE', 'OBTAINED', 'IMPOSSIBLE'],
        provenance_kinds=dict(legit_original='当時の正規の入手経路', event_replay='当時の入手イベント・生成処理の再現',
                              direct_write='個体データを直接作って書き込む'),
        wishmkr_shiny=wish, list=L, additions=A), ensure_ascii=False, indent=1), encoding='utf-8')
    rows = D.load()
    ev = [dict(src=r['src'], section=r['section'], national=int(r['species_number']), level=r['level'], method=r['method'],
               shiny=r['shiny'] or 'Random', tid=r['tid'] or None, sid=r['sid'] or None, ot=r['ot_name'] or None,
               language=r['language'] or None, version=r['version'], egg=r['is_egg'] == 'true', moves=r['moves'] or None,
               fateful=r['fateful'] == 'true', comment=r['comment']) for r in rows]
    (data / 'distribution_events_gen3.json').write_text(json.dumps(dict(basis=PKHEX, count=len(ev), events=ev),
                                                                    ensure_ascii=False, indent=1), encoding='utf-8')
    (data / 'pid_generation_methods.json').write_text(json.dumps(dict(basis=PKHEX, methods=METHODS), ensure_ascii=False, indent=1),
                                                      encoding='utf-8')
    (data / 'shiny_restrictions_gen3.json').write_text(json.dumps(dict(basis=PKHEX, counts=cnt, rules=restrictions(cnt)),
                                                                   ensure_ascii=False, indent=1), encoding='utf-8')
    print('書いた: data/rare_pokemon_gen3.json ほか 3 つ', len(L), '行＋追加', len(A), '／配信', len(ev))
    st = {}
    for e in L + A:
        st[e['status']] = st.get(e['status'], 0) + 1
    print('状態:', st)
    return L, A, cnt, wish


if __name__ == '__main__':
    main()
