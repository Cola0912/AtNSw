"""性格（ポケモンの情報の画面「トレーナーメモ」の「〜な せいかく。」）を文字から決める。

日本語の性格の名前は、ゲームの表記（ひらがな）。並びは pokefirered include/constants/pokemon.h の NATURE_* の番号順。
補正（上がる能力 / 下がる能力）は性格の番号から決まる（番号 // 5 が上がる能力、番号 % 5 が下がる能力。
能力の順は こうげき・ぼうぎょ・すばやさ・とくこう・とくぼう。同じなら補正なし）。
"""
import difflib
import re

NATURES = ["がんばりや", "さみしがり", "ゆうかん", "いじっぱり", "やんちゃ",
           "ずぶとい", "すなお", "のんき", "わんぱく", "のうてんき",
           "おくびょう", "せっかち", "まじめ", "ようき", "むじゃき",
           "ひかえめ", "おっとり", "れいせい", "てれや", "うっかりや",
           "おだやか", "おとなしい", "なまいき", "しんちょう", "きまぐれ"]
STATS = ["Attack", "Defense", "Speed", "SpAttack", "SpDefense"]


def effect(nature):
    """(上がる能力, 下がる能力)。補正なしは (None, None)"""
    i = NATURES.index(nature)
    up, down = i // 5, i % 5
    return (None, None) if up == down else (STATS[up], STATS[down])


def parse(text, min_ratio=0.75):
    """文から性格を探す。「さみしがりなせいかく」（実機は間が空かない）や「ひかえめな せいかく」の 〜 を、名前の一覧と照らす。
    見つからなければ None"""
    if not text:
        return None
    t = text.replace("\n", " ")
    words = []
    m = re.search(r"(\S+?)な ?せ.?かく", t)
    if m:
        words.append(m.group(1))
    m = re.search(r"(\S+?) ?せ.?かく", t)       # 「おとなしいせいかく」は な を挟まない
    if m:
        words.append(m.group(1))
    for part in t.replace("。", " ").split():
        words.append(part[:-1] if part.endswith("な") else part)
    cands = [(difflib.SequenceMatcher(None, w, n).ratio(), n) for w in words for n in NATURES]
    if not cands:
        return None
    r, n = max(cands)
    return n if r >= min_ratio else None
