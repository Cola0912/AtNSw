"""読んだ文の文脈による補正（2026-12-06、次期開発指示 1.4）。

文字ごとの照合（ocr.py）だけでは区別しにくい字（や/ヤ、!/1、フ/ノ など）を、文の中の位置と名前の辞書で直す。
- 補正前の文（raw）と補正後の文（text）を両方残す。補正の一つ一つを fixes に記録する
- 名前の辞書は names.py（ポケモン・技の日本語名）。辞書に無い名前を、辞書の中で1字違いの名前がちょうど1つだけ
  あるときに限って直す（2つ以上あれば直さない）。直した字が照合の候補（cands）に入っていたかも記録する
- 推測で文を足したり消したりはしない。消すのは送りの矢印（▼、「1」と読まれることがある）だけ
"""
import re
from functools import lru_cache

from recognition import names

KATA = r"ァ-ヶー"
MARGIN_FIX = 0.1        # 言い回しの補正で直してよい字: 第1候補と第2候補の一致度の差がこれ未満
_TOKEN = re.compile(rf"[{KATA}]{{2,}}")
# 名前の後ろに来る字（「〜は」「〜の」「〜を」「〜が」「〜に」「〜!」、行末）
_AFTER = ("は", "の", "を", "が", "に", "!", " ", "\n", "")


@lru_cache(None)
def _dict_by_len():
    out = {}
    for n in list(names.species_by_jp()) + list(names.moves_by_jp()):
        if re.fullmatch(rf"[{KATA}]+", n):
            out.setdefault(len(n), set()).add(n)
    return out


def _near(word):
    """辞書の中で word と1字違いの名前（同じ長さ）。ちょうど1つなら (名前, 違う位置)、それ以外は None"""
    hits = []
    for n in _dict_by_len().get(len(word), ()):
        d = [i for i, (a, b) in enumerate(zip(word, n)) if a != b]
        if len(d) == 1:
            hits.append((n, d[0]))
    return hits[0] if len(hits) == 1 else None


# 実機の文に決まって出る言い回し（scripts/ocr_eval.py の調整用の画像で、読み違いが多かったもの）
PHRASES = ("けいけんちを", "もらった", "やせいの", "たおれた", "あがった", "さがった", "レベル", "こうかは",
           "ばつぐんだ", "とびだしてきた", "もういい", "もどれ", "ゆけっ", "ダメージを", "うけている",
           "すばやさが", "ぼうぎょりょくが", "こうげきが", "おぼえた", "わすれた")


@lru_cache(None)
def _phrases():
    out = set(PHRASES)
    for n in names.moves_by_jp():        # ひらがなの技の名前（いとをはく・たいあたり など）
        if len(n) >= 4 and re.fullmatch(r"[ぁ-ゖー]+", n):
            out.add(n)
    return sorted(out, key=len, reverse=True)


def _fix_phrases(raw, chars):
    """言い回しの辞書: 同じ長さで、違う字が1つ（7字以上なら2つ）まで、違う字は「?」か照合の候補に辞書の字が
    入っているときだけ直す。候補に無い字には手を付けない（推測で直さない）"""
    if chars is None or len(chars) != len(raw):
        return raw, []
    text = list(raw)
    fixes = []
    known = set(_phrases()) | set(names.moves_by_jp()) | set(names.species_by_jp())

    def unsure(c, want):
        # 「?」（一致度が足りない字）か、第1候補と第2候補の差が小さく、辞書の字が候補に入っている字
        return c is not None and (c.get("ch") == "?" or (c.get("margin") is not None and c["margin"] < MARGIN_FIX)) \
            and (c.get("ch") == "?" or want in [x for x, _ in c.get("cands", [])])

    for p in _phrases():
        L = len(p)
        lim = 2 if L >= 7 else 1
        i = 0
        while i + L <= len(text):
            w = text[i:i + L]
            if "".join(w) in known:
                i += L            # 別の言い回し・名前として正しく読めている（さがった を あがった にしない）
                continue
            diff = [k for k in range(L) if w[k] != p[k]]
            if 0 < len(diff) <= lim and all(unsure(chars[i + k], p[k]) for k in diff):
                fixes.append({"kind": "phrase", "from": "".join(w), "to": p, "at": i, "in_cands": True})
                text[i:i + L] = list(p)
                i += L
                continue
            i += 1
    return "".join(text), fixes


def correct(raw, chars=None):
    """(補正後の文, [補正 {"kind", "from", "to", "at", "in_cands"}])。chars は ocr.line_chars の結果（無くてもよい）"""
    # 言い回しの補正は字の位置が読み取りと揃っているうち（ほかの補正の前）に行う
    text, fixes = _fix_phrases(raw, chars)
    chars = chars if text == raw else None

    def sub(pat, rep, kind):
        nonlocal text
        new = re.sub(pat, rep, text)
        if new != text:
            fixes.append({"kind": kind, "from": text, "to": new})
            text = new

    # 送りの矢印は文ではない（字形の表に ▼ がある。読み落としで「1」になることもあるが、それは下で文末だけ扱う）
    sub(r"\s*▼", "", "arrow")          # 2行目の行頭に読まれた ▼ の前の改行も消す
    # 「やせいの」の や/ヤ（字形が似ていて読み分けにくい）
    sub(r"[ヤや]せいの", "やせいの", "ya")
    # 「!」を 1・l・| と読み違える: 仮名の直後で、空白・行末・「?」の前にあるとき（数字の後ろは数字のままにする）
    sub(r"(?<=[ぁ-ゖァ-ヶー])[1lI|](?=[\s?]|$)", "!", "excl")
    # 文末の「!」の後ろの「1」は送りの矢印の読み違い（実機の「もらった!1」）
    sub(r"!1$", "!", "arrow1")
    # 名前の辞書（カタカナ2字以上で、辞書に無いもの）
    known = set().union(*_dict_by_len().values()) if _dict_by_len() else set()
    pos_map = None
    if chars is not None and len(chars) == len(raw):
        pos_map = chars
    out, last = [], 0
    for m in _TOKEN.finditer(text):
        w = m.group(0)
        nxt = text[m.end():m.end() + 1]
        if w in known or nxt not in _AFTER:
            continue
        hit = _near(w)
        if not hit:
            continue
        n, i = hit
        at = m.start() + i
        in_cands = None
        if pos_map is not None and text == raw and pos_map[at]:
            in_cands = n[i] in [c for c, _ in pos_map[at].get("cands", [])]
        fixes.append({"kind": "name", "from": w, "to": n, "at": at, "in_cands": in_cands})
        out.append(text[last:m.start()] + n)
        last = m.end()
    if out:
        text = "".join(out) + text[last:]
    return text, fixes
