"""戦闘で使った技の記録（当たったか・急所・相性・相手の HP がどれだけ減ったか・倒したか）。

2026-12-09 ユーザー「戦闘時のログを残して、技が有用だったかどうかを記録しよう。メガトンキックとかは、威力が高いから
決まれば相手を倒しやすいけど、命中が低くて決まらないパターンが多い気がする」。

2 つの記録から集める:
- logs/move_log.jsonl: 実機で技を選ぶたびに Runner が書く（見積もり・相手の HP の前後つき）
- logs/ocr_stream.jsonl: 画面の文の記録（「リザードの メガトンキック!」「しかし リザードの こうげきは はずれた!」）。
  move_log より前の戦闘もここから当たり外れだけは数えられる
"""
import json
import time
from pathlib import Path

ATTACKER_OPP = ("やせいの", "あいての")


def _side_of_text(text):
    """「しかし やせいの スリープの こうげきは はずれた!」→ opp、「しかし リザードの …」→ me"""
    t = (text or "").replace("\n", " ")
    return "opp" if any(w in t for w in ATTACKER_OPP) else "me"


class Use:
    """1 回の技の使用。文の出来事を順に入れて、当たり外れなどを決める"""

    def __init__(self, species, move, **kw):
        self.d = {"species": species, "move": move, "used": False, "hit": None, "crit": False, "eff": None,
                  "ko": False, **kw}
        self.phase = "wait"          # wait: まだ自分の技の文が出ていない / mine: 自分の技の文のあと / after: 相手の技に移った

    def event(self, e, text=""):
        t = e.get("type")
        if t == "move_used":
            side = "opp" if (e.get("side") or "me") != "me" else "me"
            if side == "me" and self.phase == "wait" and (e.get("move") in (None, self.d["move"])):
                self.phase = "mine"
                self.d["used"] = True
            elif self.phase == "mine":
                self.phase = "after"
            return
        if self.phase != "mine":
            if t == "opp_fainted" and self.d["used"]:
                self.d["ko"] = True        # 相手の技のあと（どく・反動など）でも、このターンに倒れた
            return
        if t == "missed":
            if _side_of_text(text) == "me":
                self.d["hit"] = False
        elif t == "critical":
            self.d["crit"] = True
        elif t == "super_effective":
            self.d["eff"] = 2
        elif t == "not_very_effective":
            self.d["eff"] = 0.5
        elif t == "no_effect":
            self.d["eff"] = 0
            self.d["hit"] = False
        elif t == "opp_fainted":
            self.d["ko"] = True

    def finish(self, opp_hp_after=None):
        d = self.d
        if d["used"] and d["hit"] is None:
            d["hit"] = True
        if d["ko"]:
            opp_hp_after = 0.0
        if opp_hp_after is not None:
            d["opp_hp_after"] = round(float(opp_hp_after), 3)
            b = d.get("opp_hp_before")
            if b is not None and d["used"]:
                d["damage_frac"] = round(max(0.0, b - opp_hp_after), 3)
        return d


class MoveLog:
    """Runner が使う。start（技を選んだ）→ event（文の出来事）→ turn_end（次のターンの技選び）/ battle_end"""

    def __init__(self, path, enabled=True):
        self.path, self.enabled = Path(path), enabled
        self.cur = None

    def start(self, species, move, **kw):
        if self.cur is not None:
            self._write(self.cur.finish(None))
        self.cur = Use(species, move, t=time.strftime("%Y-%m-%d %H:%M:%S"), **kw)

    def event(self, e, text=""):
        if self.cur is None:
            return
        if e.get("type") in ("trainer_send", "wild_appear") and self.cur.d["used"]:
            self.cur.d["opp_switched"] = True      # 相手が入れ替わった: 次に読む HP は別のポケモンのもの
        self.cur.event(e, text or e.get("text", ""))

    def turn_end(self, opp_hp_now):
        if self.cur is None:
            return
        hp = None if self.cur.d.get("opp_switched") else opp_hp_now
        self._write(self.cur.finish(hp))
        self.cur = None

    def battle_end(self, result=None):
        if self.cur is None:
            return
        if result in ("defeated",) and self.cur.d["used"] and not self.cur.d.get("opp_switched"):
            self.cur.d["ko"] = True
        self.cur.d["battle_result"] = result
        self._write(self.cur.finish(None))
        self.cur = None

    def _write(self, d):
        if not self.enabled:
            return
        try:
            with self.path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(d, ensure_ascii=False) + "\n")
        except Exception:
            pass


def from_stream(lines):
    """ocr_stream.jsonl の行から、自分の技の使用 [dict] を作る（当たり外れ・急所・相性・倒したか。HP は無い）"""
    out, cur, last = [], None, None
    for ln in lines:
        try:
            r = json.loads(ln)
        except Exception:
            continue
        if r.get("screen") != "battle":
            continue
        key = (r.get("text"), r.get("t", "")[:19])
        if key == last:
            continue
        last = key
        for e in r.get("events") or []:
            t = e.get("type")
            if t == "move_used" and e.get("side") == "me":
                if cur is not None:
                    out.append(cur.finish(None))
                cur = Use(e.get("species"), e.get("move"), t=r.get("t"), battle=r.get("battle"), src="ocr_stream")
                cur.event(e, r.get("text"))
            elif t in ("what_do", "fled", "caught") and cur is not None:
                out.append(cur.finish(None))
                cur = None
            elif cur is not None:
                cur.event(e, r.get("text"))
    if cur is not None:
        out.append(cur.finish(None))
    return [u for u in out if u["used"] and u.get("move")]


def summarize(uses):
    """{(species, move): {...}} 使った回数・当たった割合・急所・倒した割合・削った HP の平均"""
    from battle.data import moves
    md = moves()
    agg = {}
    for u in uses:
        k = (u.get("species"), u.get("move"))
        a = agg.setdefault(k, {"n": 0, "hit": 0, "crit": 0, "ko": 0, "dmg": [], "est_mid": []})
        a["n"] += 1
        a["hit"] += 1 if u.get("hit") else 0
        a["crit"] += 1 if u.get("crit") else 0
        a["ko"] += 1 if u.get("ko") else 0
        if u.get("damage_frac") is not None and u.get("hit"):
            a["dmg"].append(u["damage_frac"])
    for (sp, mv), a in agg.items():
        acc = (md.get(mv) or {}).get("accuracy")
        a["acc_table"] = acc / 100 if acc else None
        a["hit_rate"] = round(a["hit"] / a["n"], 3) if a["n"] else None
        a["ko_rate"] = round(a["ko"] / a["n"], 3) if a["n"] else None
        a["dmg_mean"] = round(sum(a["dmg"]) / len(a["dmg"]), 3) if a["dmg"] else None
        a["power"] = (md.get(mv) or {}).get("power")
    return agg
