"""読んだ文（戦闘・会話のメッセージ）から、起きたことを取り出す。

FRLG の日本語の文は pokefirered（英語版）に無いので、言い回しの決まった部分（「にげきれた」「たおれた」など）の
キーワードで判定する。実機で確かめたもの: 「あいての ゼニガメの たいあたり!」「ヒトカゲは どうする?」
「ここでは ポケモンの たいりょく かいふくを いたします」。それ以外の言い回しは実機で確かめながら直す。
分からない文は種類 "text" のまま記録に残す（判断はしない）。
"""
import re

from recognition import names

_SP = r"\s*"
NAME = r"([ァ-ヶーぁ-ゖ゛゜♂♀A-Za-z0-9・.]+?)"


def normalize(text):
    t = text.replace("\n", " ")
    t = t.replace("！", "!").replace("？", "?").replace("▼", "").replace("▶", "")
    t = re.sub(r"\s+", " ", t).strip()
    # 字形の似た読み違いを直す（「やせいの」の や/ヤ は読み分けにくい）
    t = re.sub(r"[ヤや]せいの", "やせいの", t)
    return t


# (種類, 正規表現, 取り出す名前の役割)。上から順に当てる（同じ文で複数当たってもよい）
PATTERNS = [
    ("wild_appear", rf"やせいの{_SP}{NAME}が{_SP}とびだしてきた", ("species",)),
    ("trainer_challenge", rf"{NAME}が{_SP}しょうぶを{_SP}しかけてきた", ("trainer",)),
    ("trainer_send", rf"{NAME}は{_SP}{NAME}を{_SP}くりだした", ("trainer", "species")),
    ("send_out", rf"ゆけっ!?{_SP}{NAME}!", ("species",)),
    ("what_do", rf"{NAME}は{_SP}どうする", ("species",)),
    ("fled", r"にげきれた", ()),
    ("cant_flee", r"にげられない", ()),
    ("caught", r"つかまえた", ()),
    ("ball_broke", r"でてしまった|おしい|あと すこし", ()),
    ("nickname_q", r"ニックネーム", ()),
    ("opp_fainted", rf"(?:あいての|やせいの){_SP}{NAME}は{_SP}たおれた", ("species",)),
    ("fainted", rf"(?<![のい] ){NAME}は{_SP}たおれた", ("species",)),
    ("exp", rf"{NAME}は{_SP}(\d+){_SP}けいけんちを{_SP}もらった", ("species", "num")),
    # 「レベル」の ベ・ル は1字読み違えることがある（数字は欧文の字形）
    ("level_up", rf"{NAME}は{_SP}レ..?{_SP}(\d+){_SP}に{_SP}あがった", ("species", "num")),
    ("learned", rf"{NAME}は{_SP}あたらしく{_SP}{NAME}を{_SP}おぼえた", ("species", "move")),
    ("want_learn", r"おぼえたい", ()),
    ("forget_q", r"わすれさせ", ()),
    ("not_learned", r"おぼえずに", ()),
    ("evolving", rf"(?:{NAME}の{_SP})?ようすが", ("species",)),
    # 「......おや!? キャタピーの ようすが……!」の頭だけ読めて、名前・「ようすが」まで読む前に B で送ると進化が止まる
    # （2026-12-06 実機でキャタピー Lv7 の進化を止めた）。「おや!?」だけでも進化の始まりの印として使う
    # 「!」は「1」「l」「|」と読み違えることがある（実機で「……おや1? キャ」）
    ("evo_hint", rf"おや{_SP}[!1lI|]{_SP}\?", ()),
    ("evolved", rf"(?:{NAME}に{_SP})?しんかした", ("species",)),
    # 進化の「おめでとう! 〜は 〜に しんかした」は、名前まで読む前に送ってしまうことがある（実機で2回）。
    # 「おめでとう」だけでも、進化が最後まで進んだ印として使う
    ("congrats", r"おめでとう", ()),
    ("evo_stopped", r"へんかが とまった|しんかが とまった", ()),
    ("super_effective", r"ばつぐん", ()),
    ("not_very_effective", r"いまひとつ", ()),
    ("no_effect", r"こうかが ない|こうかは ない", ()),
    ("critical", r"きゅうしょ", ()),
    ("missed", r"はずれた|あたらなかった", ()),
    ("poisoned", r"どくを うけた|どくに なった", ()),
    # 状態異常。相手（あいての・やせいの 〜は）なら opp_status、それ以外は自分のポケモン（status_me）。
    # ピカチュウの特性 せいでんき（触れる技で3割 まひ）に気づくため。まひ・どく・やけど・ねむり・こおり
    ("opp_status", rf"(?:あいての|やせいの){_SP}{NAME}は{_SP}(?:まひ|どく|もうどく|やけど|ねむって|こおり)", ("species",)),
    ("status_me", r"まひして|まひで|どくを うけた|どくに なった|もうどくを|やけどを おった|ねむって しまった|こおりついた", ()),
    ("blackout", r"めのまえが まっくら", ()),
    ("move_used", rf"^(あいての |やせいの )?{NAME}の {NAME}!$", ("side", "species", "move")),
]


def parse(text):
    """文 → [{"type": ..., ...}]。何にも当たらなければ []"""
    t = normalize(text)
    out = []
    for kind, pat, roles in PATTERNS:
        m = re.search(pat, t)
        if not m:
            continue
        ev = {"type": kind}
        for role, val in zip(roles, m.groups()):
            if val is None:
                continue
            if role == "num":
                ev["num"] = int(val)
            elif role == "side":
                ev["side"] = "opp" if val.strip() else "me"
            elif role == "species":
                ev["name"] = val
                ev["species"] = names.species_id(val)
            elif role == "move":
                ev["move_name"] = val
                ev["move"] = names.move_id(val)
            else:
                ev[role] = val
        if kind == "move_used" and "side" not in ev:
            ev["side"] = "me"
        out.append(ev)
    if any(e["type"] == "opp_status" for e in out):
        out = [e for e in out if e["type"] not in ("status_me", "poisoned")]
    # 「あいての 〜は たおれた」は相手。同じ文で fainted（自分）とは数えない
    if any(e["type"] == "opp_fainted" for e in out):
        out = [e for e in out if e["type"] != "fainted"]
    return out
