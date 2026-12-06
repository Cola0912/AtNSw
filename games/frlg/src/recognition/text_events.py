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
    # 実機の文は「バタフリーは ねんりきを おぼえ…」（2行目が「ねんりきを」）で「あたらしく」が無い（2026-12-06 記録の「〜を おぼえ」2件。
    # それまでは「あたらしく」を必須にしていて一度も当たらなかった）。表示の途中（「〜を おぼえ」で文が終わる）でも当てる:
    # 記録の2件はどちらも「おぼえ」で切れていて、続きは送りで消えて読めていない。
    # 「おぼえたい」（want_learn）・「おぼえずに」（not_learned）には当てない。記録の更新は同じ技を二重に足さないので、
    # 途中と最後の2回当たっても害は無い
    ("learned", rf"{NAME}は{_SP}(?:あたらしく{_SP})?{NAME}を{_SP}おぼえ(?:た(?!い)|$)", ("species", "move")),
    # 技が4つあるとき: 「〜は あたらしく 〜を おぼえたい……」→「〜の かわりに ほかの わざを わすれさせますか?」（はい/いいえ）
    # → いいえ なら「それでは …… 〜を おぼえるのを あきらめますか?」（はい/いいえ）→「〜は 〜を おぼえずに おわった!」
    # （言い回しは実機で未確認。キーワードだけで当てる）
    ("want_learn", rf"(?:{NAME}は{_SP}あたらしく{_SP}{NAME}を{_SP})?おぼえたい", ("species", "move")),
    ("forget_q", r"わすれさせ", ()),
    ("giveup_q", r"あきらめ", ()),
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
    # 実機で「リザードは どくを あびた!」（2026-12-06 ビードルの どくばり）
    ("poisoned", r"どくを ?うけた|どくに なった|どくを ?あびた", ()),
    # 状態異常。相手（あいての・やせいの 〜は）なら opp_status、それ以外は自分のポケモン（status_me）。
    # ピカチュウの特性 せいでんき（触れる技で3割 まひ）に気づくため。まひ・どく・やけど・ねむり・こおり
    ("opp_status", rf"(?:あいての|やせいの){_SP}{NAME}は{_SP}(?:まひ|どく|もうどく|やけど|ねむって|こおり)", ("species",)),
    ("status_me", r"まひして|まひで|どくを ?うけた|どくに なった|どくを ?あびた|もうどくを|やけどを おった|ねむって しまった|こおりついた", ()),
    ("blackout", r"めのまえが まっくら", ()),
    ("move_used", rf"^(あいての |やせいの )?{NAME}の {NAME}!$", ("side", "species", "move")),
]


# 状態異常・混乱・メロメロ（UI に出す。2026-12-06 ユーザーの指示）。(表示名, キーワード)。上から順に当て、最初の1つだけ使う。
# 日本語の言い回しは pokefirered（英語版）に無いので、キーワードは実機の文で確かめながら直す（まひ・どく 以外は未確認）。
# 「もうどく」は「どく」より先に当てる（「もうどくを うけた」は「どくを うけた」を含む）
COND_CURED = [
    ("ねむり", r"めを さました|めを さます"),
    ("こおり", r"こおりが とけた|こおりが とける"),
    ("こんらん", r"こんらんが とけた|われに かえった"),
    ("まひ", r"まひが なおった"),
    ("どく", r"どくが なおった|どくが きえた"),
    ("やけど", r"やけどが なおった"),
    ("メロメロ", r"メロメロが とけた|メロメロ じょうたいが なおった"),
]
COND_SET = [
    ("こんらん", r"こんらんした|こんらん して|こんらん している|わけも わからず"),
    ("メロメロ", r"メロメロに なった|メロメロで|メロメロ だ|メロメロだ"),
    ("もうどく", r"もうどくを ?うけた|もうどくを ?あびた|もうどくに なった"),
    ("どく", r"どくを ?うけた|どくを ?あびた|どくに なった|どくの ?ダメージ|どくで ダメージ"),
    ("まひ", r"まひして|まひで|からだが しびれて"),
    ("やけど", r"やけどを おった|やけどの ダメージ|やけどで ダメージ"),
    ("ねむり", r"ねむって しまった|ねむってしまった|ぐうぐう|ねむっている"),
    ("こおり", r"こおりついた|こおって しまって|こおっている"),
]
MAJOR_CONDS = {"どく", "もうどく", "まひ", "やけど", "ねむり", "こおり"}     # 戦闘が終わっても残る（回復するまで）
_COND_NAME = re.compile(rf"(?:(あいての|やせいの){_SP})?{NAME}(?:は|の){_SP}")


def _cond_events(t):
    """状態異常の文 → [{"type": "cond" | "cond_cured", "cond": 表示名, "side": "me" | "opp", "name", "species"}]"""
    for kind, table in (("cond_cured", COND_CURED), ("cond", COND_SET)):
        for label, pat in table:
            k = re.search(pat, t)
            if not k:
                continue
            # キーワードの直前の「(あいての|やせいの) 〜は」がかかる相手（「やせいの ピカチュウの せいでんき! リザードは まひして」は自分）
            ms = list(_COND_NAME.finditer(t[:k.start()]))
            m = ms[-1] if ms else None
            if m is None and not re.search(r"あいての|やせいの", t[:k.start()]):
                side = None            # だれの文か分からない（「わけも わからず じぶんを こうげきした!」だけ）。記録には使わない
            else:
                side = "opp" if (m.group(1) if m else True) else "me"
            ev = {"type": kind, "cond": label, "side": side}
            if m:
                ev["name"] = m.group(2)
                ev["species"] = names.species_id(m.group(2))
            return [ev]
    return []


# 能力の段階が変わった文（2026-12-06 追加。戦闘AIのダメージ計算に使う）。実機で読めたもの:
#   「やせいの トランセルの ぼうぎょりょくが あがった!」「リザードの すばやさが さがった!」「リザードの こうげきりょくが さがった!」
# とくこう・とくぼう・めいちゅうりつ・かいひりつ の名前と、2段の「ぐーんと」「がくっと」は実機で未確認（言い回しが違えば当たらないだけ）
STAGE_STATS = {"こうげきりょく": "Attack", "ぼうぎょりょく": "Defense", "すばやさ": "Speed", "とくこう": "SpAttack",
               "とくぼう": "SpDefense", "めいちゅうりつ": "Accuracy", "かいひりつ": "Evasion"}
_STAGE = re.compile(rf"(?:(あいての|やせいの){_SP})?{NAME}の{_SP}({'|'.join(STAGE_STATS)}){_SP}が{_SP}"
                    rf"(ぐーんと{_SP}|がくっと{_SP})?(あがった|さがった)")


def _stage_events(t):
    """能力の段階の文 → [{"type": "stage", "side": "me" | "opp", "stat", "delta", "name", "species"}]"""
    out = []
    for m in _STAGE.finditer(t):
        n = 2 if m.group(4) else 1
        out.append({"type": "stage", "side": "opp" if m.group(1) else "me", "stat": STAGE_STATS[m.group(3)],
                    "delta": n if m.group(5) == "あがった" else -n, "name": m.group(2),
                    "species": names.species_id(m.group(2))})
    return out


def parse(text):
    """文 → [{"type": ..., ...}]。何にも当たらなければ []"""
    t = normalize(text)
    out = _cond_events(t) + _stage_events(t)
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
