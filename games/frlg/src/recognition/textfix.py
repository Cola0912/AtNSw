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


def correct(raw, chars=None):
    """(補正後の文, [補正 {"kind", "from", "to", "at", "in_cands"}])。chars は ocr.line_chars の結果（無くてもよい）"""
    text = raw
    fixes = []

    def sub(pat, rep, kind):
        nonlocal text
        new = re.sub(pat, rep, text)
        if new != text:
            fixes.append({"kind": kind, "from": text, "to": new})
            text = new

    # 送りの矢印は文ではない（字形の表に ▼ がある。読み落としで「1」になることもあるが、それは下で文末だけ扱う）
    sub(r"▼", "", "arrow")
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
