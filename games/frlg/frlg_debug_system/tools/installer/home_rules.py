"""Pokémon HOME（GBA シリーズれんどう）に送れない個体を、80 バイトから前もって見分ける（実機に触らない）。

2026-12-13 ユーザー「ホームに移そうとしたら大半が不正個体の判定だった。ホームに確認しに行く仕組みも作って」。
実機の HOME（Ver.4.1.0）の箱選びの画面で、箱 5〜11 の 210 匹を見て分かった決まり:

  - 画面に出ている決まり: 「どうぐを もっているポケモン・ひでんわざを おぼえているポケモン・タマゴは おくれません」。
    ひでんわざの個体はポケモンの絵のまま、右上に🚫が付く（例: Pichu Egg with Surf）。
  - 画面に出ていない決まり（観察）: 出身のソフト（origins の 7〜10 ビット）が FR(4)・LG(5) でない個体は、
    タマゴの絵に🚫が付いて出る。210 匹のうち出身がルビー・サファイアの 149 匹はすべてこれ（PKHeX では全部合法）。
    FR 出身の 61 匹で送れないのは なみのり を覚えた 1 匹だけだった。210 匹とも、この決まりの見込みと画面が一致した
    （logs/home_check/20261213_122434）。公式の説明は見つけていないので「観察」の扱い。コロシアム/XD 出身はまだ見ていない。

実機で確かめる道具は frlg_debug_system/tools/device/home_check.py。
"""
import pokemon as P

HM_MOVES = {15: 'いあいぎり', 19: 'そらをとぶ', 57: 'なみのり', 70: 'かいりき', 127: 'たきのぼり',
            148: 'フラッシュ', 249: 'いわくだき', 291: 'ダイビング'}
GAMES = {0: 'コロシアム/XD', 1: 'サファイア', 2: 'ルビー', 3: 'エメラルド', 4: 'ファイアレッド', 5: 'リーフグリーン',
         15: 'コロシアム/XD'}
OK_GAMES = {4, 5}


def origin_game(d):
    return (d['origins'] >> 7) & 0xF


def reasons(raw):
    """送れない理由の一覧（空なら送れる見込み）。[(種類, 説明)]。種類は item / hm / egg / origin / broken"""
    d = P.decode(bytes(raw))
    out = []
    if not d['ok']:
        out.append(('broken', '検査値が合わない（悪いタマゴの扱いになる）'))
    if d['is_egg'] or d['flags'] & 0x04:
        out.append(('egg', 'タマゴ'))
    if d['held_item']:
        out.append(('item', f"どうぐを持っている（番号 {d['held_item']}）"))
    hm = [HM_MOVES[m] for m in d['moves'] if m in HM_MOVES]
    if hm:
        out.append(('hm', 'ひでんわざ: ' + '・'.join(hm)))
    g = origin_game(d)
    if g not in OK_GAMES:
        out.append(('origin', f"出身が {GAMES.get(g, g)}（FR/LG 以外。観察した決まり）"))
    return out


def looks(raw):
    """HOME の箱選びで見える姿の見込み: 'ok'（印なし）/ 'mon_badge'（絵のまま🚫）/ 'egg_badge'（タマゴの絵に🚫）"""
    r = {k for k, _ in reasons(raw)}
    if r & {'egg', 'origin', 'broken'}:
        return 'egg_badge'
    if r:
        return 'mon_badge'
    return 'ok'
