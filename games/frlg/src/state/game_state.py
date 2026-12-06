"""ゲーム状態の統合管理（改修計画の 3、第1版）

値ごとに「確認済み / 推定 / 不明」、取得方法、最終確認時刻、信頼度を持つ。
- confirmed: 画面で読んだ（手持ち画面・技の画面・戦闘の HP バーなど）
- estimated: 記録や計算から出した（倒した数から数えた努力値、使うたびに減らした PP、投げるたびに減らしたボール）
- unknown:   分からない（推測で埋めない）

いまは手元の記録（party.json・ev_tally.json・last_pos.json）から組み立て、手持ち画面の結果で上書きできる。
実行部（runner）にはまだ組み込んでいない（実機で動いているコードを置き換えないため）。
"""
import json
from dataclasses import dataclass, field, asdict
from datetime import datetime

from common.paths import DATA, ROOT

CONFIRMED, ESTIMATED, UNKNOWN = "confirmed", "estimated", "unknown"
STATE_PATH = DATA / "story_replay" / "game_state.json"
PARTY_PATH = DATA / "story_replay" / "party.json"
TALLY_PATH = DATA / "story_replay" / "ev_tally.json"
POS_PATH = ROOT / "logs" / "last_pos.json"

TIME_FMT = "%Y-%m-%dT%H:%M:%S"


def _now():
    return datetime.now().strftime(TIME_FMT)


def _parse_time(t):
    if not t:
        return None
    for fmt in (TIME_FMT, "%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(t, fmt)
        except ValueError:
            pass
    return None


@dataclass
class Fact:
    value: object = None
    status: str = UNKNOWN
    source: str = ""          # 例: screen:party / text:level_up / record:party.json / count:defeated
    at: str = ""              # 最後に確かめた（または記録した）時刻
    confidence: float = 0.0   # 0..1。confirmed でも古くなれば下げて扱う（age_s で判断する）

    def age_s(self, now=None):
        t = _parse_time(self.at)
        if t is None:
            return None
        now = _parse_time(now) if isinstance(now, str) else (now or datetime.now())
        return (now - t).total_seconds()

    def known(self):
        return self.status != UNKNOWN and self.value is not None

    def fresh(self, max_age_s, now=None):
        """確認済みで、max_age_s 秒以内に確かめた値か"""
        a = self.age_s(now)
        return self.status == CONFIRMED and a is not None and a <= max_age_s


def unknown(reason=""):
    return Fact(None, UNKNOWN, reason, "", 0.0)


def confirmed(value, source, at=None, confidence=1.0):
    return Fact(value, CONFIRMED, source, at or _now(), confidence)


def estimated(value, source, at=None, confidence=0.6):
    return Fact(value, ESTIMATED, source, at or "", confidence)     # 時刻が分からない推定は空のまま（今と偽らない）


@dataclass
class Mon:
    species: Fact = field(default_factory=unknown)
    level: Fact = field(default_factory=unknown)
    gender: Fact = field(default_factory=unknown)
    hp_frac: Fact = field(default_factory=unknown)
    status: Fact = field(default_factory=unknown)    # 状態異常（None=なし）
    moves: Fact = field(default_factory=unknown)
    pp: Fact = field(default_factory=unknown)
    evs: Fact = field(default_factory=unknown)
    shiny: Fact = field(default_factory=unknown)


@dataclass
class GameState:
    party: list = field(default_factory=list)         # Mon の並び（先頭が戦闘に出る）
    position: Fact = field(default_factory=unknown)    # (map, x, y)
    balls: Fact = field(default_factory=unknown)       # モンスターボールの数
    money: Fact = field(default_factory=unknown)
    badges: Fact = field(default_factory=unknown)
    saved: Fact = field(default_factory=unknown)       # 最後にレポートを書いた時刻（書くのはユーザーの許可があるときだけ）

    # ---------- 組み立て ----------
    @classmethod
    def from_records(cls, party_path=PARTY_PATH, tally_path=TALLY_PATH, pos_path=POS_PATH):
        st = cls()
        party = _load(party_path) or []
        tally = _load(tally_path) or {}
        pos = _load(pos_path)
        for p in party:
            st.party.append(_mon_from_record(p, tally))
        if pos and pos.get("map"):
            st.position = estimated((pos["map"], pos.get("x"), pos.get("y")), "record:last_pos.json",
                                    _iso(pos.get("t")), 0.5)
        if tally.get("balls") is not None:
            # 投げるたびに減らした数。バッグの画面ではまだ確かめていない
            st.balls = estimated(tally["balls"], "count:ev_tally.balls", None, 0.6)
        return st

    def observe_party_screen(self, screen, at=None):
        """menus.party_screen の結果で、並び・種類・レベル・性別・HP を確認済みにする。
        画面の並びと記録の並びが種類で合わないときは、画面の並びに作り直す（技・PP は種類で引き継ぐ）"""
        at = at or _now()
        slots = [s for s in screen.get("slots", []) if s.get("present")]
        old = list(self.party)              # 同じ種類が何匹もいる（ピカチュウ4匹）ので、前から順に引き継ぐ
        new = []
        for s in slots:
            m = next((o for o in old if o.species.value == s.get("species")
                      and (not o.gender.known() or o.gender.value == s.get("gender"))), None)
            if m is not None:
                old.remove(m)
            else:
                m = Mon()
            if s.get("species"):
                m.species = confirmed(s["species"], "screen:party", at)
            else:
                m.species = unknown("screen:party で読めない")
            m.level = confirmed(s["level"], "screen:party", at) if s.get("level") else unknown("screen:party で読めない")
            if s.get("gender") in ("M", "F"):
                m.gender = confirmed(s["gender"], "screen:party", at)
            if s.get("hp_frac") is not None:
                m.hp_frac = confirmed(s["hp_frac"], "screen:party", at)
            new.append(m)
        self.party = new

    def set(self, path, fact):
        """path 例: 'balls' / 'position' / 'party.0.hp_frac'"""
        parts = path.split(".")
        obj = self
        for p in parts[:-1]:
            obj = obj[int(p)] if p.isdigit() else getattr(obj, p)
        setattr(obj, parts[-1], fact)

    def get(self, path):
        obj = self
        for p in path.split("."):
            obj = obj[int(p)] if p.isdigit() else getattr(obj, p)
        return obj

    # ---------- 判断に使う ----------
    def unknowns(self):
        """判断に要るのに分からない値の一覧（path）"""
        out = []
        for k in ("position", "balls"):
            if not getattr(self, k).known():
                out.append(k)
        if not self.party:
            out.append("party")
        for i, m in enumerate(self.party):
            for k in ("species", "level", "hp_frac"):
                if not getattr(m, k).known():
                    out.append(f"party.{i}.{k}")
        return out

    def summary(self, now=None):
        """止まったときに Claude へ渡す文（値と、その確かさ）。［確］確認済み ［推］推定 ［?］不明"""
        def tag(x):
            return {"confirmed": "確", "estimated": "推"}.get(x.status, "?")

        def short(x):
            return f"{_fmt(x.value)}［{tag(x)}］" if x.known() else "不明［?］"

        def full(x):
            if not x.known():
                return f"不明（{x.source}）" if x.source else "不明"
            age = x.age_s(now)
            a = f"、{int(age // 60)}分前" if age is not None else ""
            return f"{_fmt(x.value)}［{tag(x)}:{x.source}{a}］"
        lines = [f"位置: {full(self.position)}", f"ボール: {full(self.balls)}"]
        for i, m in enumerate(self.party):
            lines.append(f"手持ち{i + 1}: {short(m.species)} Lv{short(m.level)} {short(m.gender)} HP{short(m.hp_frac)} "
                         f"状態{short(m.status)} PP{short(m.pp)}  出典 {m.species.source or '-'}")
        return "\n".join(lines)

    # ---------- 保存 ----------
    def to_dict(self):
        return asdict(self)

    @classmethod
    def from_dict(cls, d):
        st = cls()
        for k in ("position", "balls", "money", "badges", "saved"):
            if k in d:
                setattr(st, k, Fact(**d[k]))
        for md in d.get("party", []):
            st.party.append(Mon(**{k: Fact(**v) for k, v in md.items()}))
        return st

    def save(self, path=STATE_PATH):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(self.to_dict(), ensure_ascii=False, indent=1), encoding="utf-8")

    @classmethod
    def load(cls, path=STATE_PATH):
        d = _load(path)
        return cls.from_dict(d) if d else cls()


def _load(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _iso(t):
    d = _parse_time(t)
    return d.strftime(TIME_FMT) if d else ""


def _fmt(v):
    if isinstance(v, float):
        return f"{v:.0%}"
    if isinstance(v, (list, tuple)):
        return ",".join(str(x) for x in v)
    return str(v)


def _mon_from_record(p, tally):
    """記録（party.json）は手元の写しなので、読み込んだ値はすべて推定として扱う。
    画面で確かめた時刻（screen_seen_at）があれば取得方法に添えて、信頼度を上げる。
    （画面で読んだあと、レベル・種類は文から更新しているので、確認済みとは言えない）"""
    m = Mon()
    seen = _iso(p.get("screen_seen_at"))
    src = "record:party.json" + (f"（画面 {seen}）" if seen else "")
    hi = 0.9 if seen else 0.7
    if p.get("species"):
        m.species = estimated(p["species"], src, seen or None, hi)
    if p.get("level"):
        m.level = estimated(p["level"], src, seen or None, hi)
    if p.get("gender"):
        m.gender = estimated(p["gender"], src, seen or None, hi)
    if p.get("hp_frac_seen") is not None and seen:
        m.hp_frac = estimated(p["hp_frac_seen"], src, seen, 0.5)     # その後の戦闘で減っているかもしれない
    if p.get("moves"):
        m.moves = estimated(list(p["moves"]), "record:party.json", None, 0.7)
    if p.get("pp") is not None:
        m.pp = estimated(list(p["pp"]), "count:pp", None, 0.6)       # 使うたびに減らした数（実際より少なめ）
    if p.get("shiny") is not None:
        m.shiny = estimated(bool(p["shiny"]), "record:party.json", None, 0.9)
    if tally.get("mon") and tally.get("mon") == p.get("species") and tally.get("ev"):
        m.evs = estimated(dict(tally["ev"]), "count:defeated", None, 0.6)  # 倒した相手から数えた値
    return m
