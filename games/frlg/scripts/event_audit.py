"""実機検証: 戦闘ごとに、自動操作のログ・確定した文・出来事・台帳・文の時系列を突き合わせる（2026-12-06 Phase 1 の実機検証）。

自動操作の判断（ログ）から「起きたはずの出来事」を数え、文字認識が出した出来事と照らす。
文字認識だけを唯一の情報源にしないための照合。ログの判断の一部は画面（HP の枠・戦闘の終わり）から決めている。

  python scripts/event_audit.py                    最新の育成のログと、その見張りの記録で照合する
  python scripts/event_audit.py --battles 10       最初の 10 戦だけ
  python scripts/event_audit.py --detail 3         3 戦目の文の時系列を全部出す

照合の対応:
  ログの「戦闘開始（野生）」              → wild_appear（あ! やせいの 〜が とびだしてきた!）
  ログの「倒した:」                       → opp_fainted（やせいの 〜は たおれた!）と exp（〜は 〜 けいけんちを もらった!）
  ログの「技:」（自分の技を選んだ）       → move_used（自分の側）
  戦闘の始まりとログの「入れ替える」      → send_out（ゆけっ! 〜!）
  ログの「逃げ」                          → fled
  ログの「捕まえた:」                     → caught
  ログの「文: 〜 が レベル」              → level_up（ログ自体が文から出ているので、これは画面のレベルと照らす。未実装）
"""
import argparse
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOGS = ROOT / "logs"


def _jsonl(path):
    """壊れた行（強制終了で末尾が途中まで）は飛ばす"""
    out = []
    if not path.exists():
        return out
    for x in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if x.strip():
            try:
                out.append(json.loads(x))
            except ValueError:
                pass
    return out


def parse_runner_log(path):
    """育成のログ → 戦闘ごとの判断"""
    battles = []
    cur = None
    for ln in path.read_text(encoding="utf-8", errors="replace").splitlines():
        s = ln.strip()
        if s.startswith("戦闘開始"):
            cur = {"n": len(battles) + 1, "kind": "wild" if "野生" in s else "trainer", "lines": [s], "moves": 0,
                   "defeated": None, "switch": 0, "fled": False, "caught": None, "species": None, "level_text": []}
            battles.append(cur)
            continue
        if cur is None:
            continue
        cur["lines"].append(s)
        if s.startswith("野生:"):
            m = re.match(r"野生: (\S+) Lv(\d+)", s)
            if m:
                cur["species"], cur["level"] = m.group(1), int(m.group(2))
        elif s.startswith("技:"):
            cur["moves"] += 1
        elif s.startswith("倒した:"):
            cur["defeated"] = s.split()[1].split("（")[0]
        elif "に入れ替える" in s:
            cur["switch"] += 1
        elif "逃げ" in s and ("逃げる" in s or "逃げた" in s):
            cur["fled"] = True
        elif s.startswith("捕まえた:"):
            cur["caught"] = s.split()[1]
        elif s.startswith("文:") and "レベル" in s:
            cur["level_text"].append(s)
        elif s.startswith("[稼ぎ]") or s.startswith("回復"):
            cur = None
    return battles


def audit(battles, stream, ledger, seq, session):
    by_b = defaultdict(list)
    for r in stream:
        if r.get("session_id") == session and r.get("battle_id"):
            by_b[r["battle_id"]].append(r)
    processed = {x["event_id"] for x in ledger if x.get("processed")}
    seq_b = defaultdict(list)
    for r in seq:
        if r.get("battle_id"):
            seq_b[r["battle_id"]].append(r)
    rows = []
    for b in battles:
        bid = f"{session}:b{b['n']}"
        recs = by_b.get(bid, [])
        evs = [e for r in recs for e in r.get("events", [])]
        types = Counter(e["type"] for e in evs)
        me_moves = sum(1 for e in evs if e["type"] == "move_used" and e.get("side") == "me")
        exp = [r for r in recs for e in r.get("events", []) if e["type"] == "exp"]
        expect = {"wild_appear": 1 if b["kind"] == "wild" else 0,
                  "opp_fainted": 1 if b["defeated"] else 0,
                  "exp": 1 if b["defeated"] else 0,
                  "move_used(me)": b["moves"],
                  "send_out": b["switch"] + (1 if b["kind"] == "wild" else 0),   # 最初の「ゆけっ!」と入れ替え
                  "fled": 1 if b["fled"] else 0,
                  "caught": 1 if b["caught"] else 0}
        got = {"wild_appear": types["wild_appear"], "opp_fainted": types["opp_fainted"],
               "exp": min(1, len(exp)), "move_used(me)": me_moves, "send_out": types["send_out"],
               "fled": types["fled"], "caught": types["caught"]}
        ss = seq_b.get(bid, [])
        rows.append({"n": b["n"], "bid": bid, "species": b.get("species"), "defeated": b["defeated"], "expect": expect,
                     "got": got, "unprocessed": [e["event_id"] for e in evs if e["event_id"] not in processed],
                     "partial": sum(1 for r in recs if r.get("partial")), "commits": len(recs),
                     "ready": Counter(r.get("ready") for r in recs),
                     "rejected": [r["text"] for r in ss if r.get("kind") == "rejected"],
                     "dup_events": [k for k, n in Counter(e["event_id"] for e in evs).items() if n > 1],
                     "recs": recs, "seq": ss})
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--log", help="育成のログ（既定: 最新の logs/real_ev_train_web_*.txt）")
    ap.add_argument("--session", help="見張りの session_id（既定: 最新の logs/ocr_seq/ の名前）")
    ap.add_argument("--battles", type=int, default=0)
    ap.add_argument("--detail", type=int, default=0)
    a = ap.parse_args()
    log = Path(a.log) if a.log else max(LOGS.glob("real_ev_train_web_*.txt"), key=lambda p: p.stat().st_mtime)
    session = a.session or max((LOGS / "ocr_seq").iterdir(), key=lambda p: p.stat().st_mtime).name
    battles = parse_runner_log(log)
    if a.battles:
        battles = battles[: a.battles]
    stream = _jsonl(LOGS / "ocr_stream.jsonl")
    ledger = _jsonl(LOGS / "event_ledger.jsonl")
    seq = _jsonl(LOGS / "ocr_seq" / session / "index.jsonl")
    rows = audit(battles, stream, ledger, seq, session)
    print(f"ログ {log.name}  見張り {session}  戦闘 {len(rows)}")
    tot_e, tot_g = Counter(), Counter()
    for r in rows:
        miss = {k: (r["got"][k], v) for k, v in r["expect"].items() if v and r["got"][k] < v}
        extra = {k: (r["got"][k], v) for k, v in r["expect"].items() if r["got"][k] > v}
        for k, v in r["expect"].items():
            tot_e[k] += v
            tot_g[k] += min(v, r["got"][k])
        flag = "OK" if not miss and not extra and not r["unprocessed"] and not r["dup_events"] else "要確認"
        print(f"[{r['n']:3d}] {flag:4s} {r['species']} 倒した={r['defeated'] or '-'} 確定 {r['commits']}"
              f"（途中まで {r['partial']}）根拠 {dict(r['ready'])} 捨てた読み {len(r['rejected'])}")
        if miss:
            print(f"       見落とし（得た/起きたはず）: {miss}")
        if extra:
            print(f"       多い（得た/起きたはず）: {extra}")
        if r["unprocessed"]:
            print(f"       未処理の出来事: {r['unprocessed']}")
        if r["dup_events"]:
            print(f"       同じ出来事IDが2回: {r['dup_events']}")
    print("合計（起きたはず → 文字認識で得た）:")
    for k in tot_e:
        if tot_e[k]:
            print(f"  {k}: {tot_g[k]}/{tot_e[k]}（{tot_g[k] / tot_e[k]:.0%}）")
    if a.detail:
        r = next((x for x in rows if x["n"] == a.detail), None)
        if r:
            print(f"--- {a.detail} 戦目の時系列 ---")
            for s in r["seq"]:
                print(f"  {s.get('t', '')[11:23]} {s['kind']:8s} {s.get('state', ''):9s} {s.get('score', '')!s:5s} "
                      f"▼{'有' if s.get('arrow') else '無'} {s.get('file', '')} {s.get('text', '')!r}"
                      + (f" 出来事 {s.get('events')}" if s.get("events") else "")
                      + (f" 補正 {s.get('fixes')}" if s.get("fixes") else ""))


if __name__ == "__main__":
    main()
