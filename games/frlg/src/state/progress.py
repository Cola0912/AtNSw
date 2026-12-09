"""ストーリーの進み具合（デバッグ表示用）。自動攻略の記録ファイルから組み立てる（自動攻略の処理には手を入れない）。

2026-12-09 ユーザー「UIにストーリーの進捗度合いを表示して欲しい。収集アイテムの回収個数とかジムバッジとか図鑑登録数とか」。
- 段階: logs/autoplay_progress.json（autoplay が書く）と procedure_own.json の段階の並び
- バッジ・もらったわざマシン: いまの段階の手順の記録の状態（フラグ）。実機の画面で確かめたものではない
- 図鑑: data/story_replay/dex.json（捕まえた種類。自動攻略の記録からの見込み）。見つけた数は記録が無いので出さない
- 道具: data/story_replay/collected.json（拾い済み）と地図の道具の数（落ちている・隠れている。ナナシマを含む全マップ）
- わざマシン: 拾い済みの記録と、状態のフラグ（ジムリーダーなどからもらった・拾って消えた）を合わせた種類
- 乱数調整・メールバグ・任意コード実行: rng_pending.json / rng_state.json / research の記録
分からないものは None（表示では UNKNOWN）。
"""
import json
import re
import sqlite3
import time

from common.paths import DATA, LOGS

BADGES = ["グレー", "ブルー", "オレンジ", "レインボー", "ピンク", "ゴールド", "クリムゾン", "グリーン"]
KANTO_DEX = 151
TM_TOTAL = 50
SR = DATA / "story_replay"
DB = DATA / "database" / "frlg_maps.sqlite"

_cache = {"t": 0.0, "key": None, "val": None}


def _load(p, default=None):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _mtime(p):
    try:
        return p.stat().st_mtime
    except OSError:
        return 0.0


FILES = [LOGS / "autoplay_progress.json", SR / "procedure_own.json", SR / "dex.json", SR / "collected.json",
         SR / "rng_pending.json", SR / "rng_state.json", DATA / "research" / "mail_glitch.json",
         DATA / "research" / "ace.json", SR / "party.json"]


def _stage_state(proc, prog):
    """いまの段階の状態（フラグ）と、段階の位置 (i, 全体, 次の段階)"""
    stages = proc.get("stages") or []
    names = [s["stage"] for s in stages]
    if not prog or prog.get("stage") not in names:
        return None, None
    i = names.index(prog["stage"])
    st = stages[i]
    finished = prog.get("op", 0) >= len(st.get("ops") or [])
    snaps = proc.get("snapshots") or []
    if finished:
        si = st.get("state_end")
    else:
        ops = st.get("ops") or []
        k = min(max(prog.get("op", 1) - 1, 0), len(ops) - 1) if ops else None
        si = ops[k].get("state_before") if k is not None else st.get("state_start")
    snap = snaps[si] if isinstance(si, int) and 0 <= si < len(snaps) else None
    # 手順の番号は 1 から（0 番目は段階の始まりの位置）。終わると autoplay が手順の数を書く
    pos = {"stage": prog["stage"], "op": prog.get("op"), "ops": max(len(st.get("ops") or []) - 1, 0), "finished": finished,
           "index": i + 1, "total": len(stages), "next": names[i + 1] if i + 1 < len(names) else None,
           "t": prog.get("t")}
    return snap, pos


def _map_item_totals():
    try:
        con = sqlite3.connect(DB)
        balls = con.execute("SELECT count(*) FROM items WHERE script LIKE '%_EventScript_Item%' "
                            "AND item != 'UNKNOWN'").fetchone()[0]
        hidden = con.execute("SELECT count(*) FROM hidden_items").fetchone()[0]
        con.close()
        return balls, hidden
    except sqlite3.Error:
        return None, None


def compute():
    key = tuple(_mtime(p) for p in FILES)
    now = time.time()
    if _cache["key"] == key and now - _cache["t"] < 30:
        return _cache["val"]
    prog = _load(LOGS / "autoplay_progress.json")
    proc = _load(SR / "procedure_own.json", {}) or {}
    snap, pos = _stage_state(proc, prog)
    flags = set(snap.get("flags", [])) if snap else None

    badges = None
    if flags is not None:
        badges = [name for i, name in enumerate(BADGES) if f"FLAG_BADGE{i + 1:02d}_GET" in flags]

    dex = _load(SR / "dex.json", {}) or {}
    caught = dex.get("caught")
    caught_n = len(caught) if isinstance(caught, dict) else None

    collected = _load(SR / "collected.json", {}) or {}
    tms = {int(m.group(1)) for v in collected.values()
           if (m := re.match(r"ITEM_TM(\d+)$", str(v.get("item", ""))))}
    if flags is not None:
        tms |= {int(m.group(1)) for f in flags if (m := re.match(r"FLAG_GOT_TM(\d+)_", f))}
        tms |= {int(m.group(1)) for f in flags if (m := re.match(r"FLAG_HIDE_.*_TM(\d+)$", f))}
    balls, hidden = _map_item_totals()
    got_ball = sum(1 for k in collected if k.startswith("FLAG_HIDE_"))
    got_hidden = sum(1 for k in collected if k.startswith("FLAG_HIDDEN_ITEM_"))
    got_gift = sum(1 for k in collected if k.startswith("GIFT_"))

    pending = _load(SR / "rng_pending.json", []) or []
    rng_state = _load(SR / "rng_state.json", {}) or {}
    rng_done = sorted(k for k, v in rng_state.items() if isinstance(v, dict) and v.get("done"))
    mail = _load(DATA / "research" / "mail_glitch.json", {}) or {}
    ace = _load(DATA / "research" / "ace.json", {}) or {}
    party = _load(SR / "party.json", []) or []

    val = {
        "stage": pos,
        "badges": badges,
        "badge_total": len(BADGES),
        "dex_caught": caught_n,
        "dex_total": KANTO_DEX,
        "tms": sorted(tms),
        "tm_total": TM_TOTAL,
        "items": {"ball": got_ball, "hidden": got_hidden, "gift": got_gift, "total_got": len(collected),
                  "ball_total": balls, "hidden_total": hidden},
        "rng": {"pending": [e.get("script") for e in pending if isinstance(e, dict) and not e.get("done")
                            and not (rng_state.get(_rng_key(e.get("script"))) or {}).get("done")],
                "done": sorted(set(rng_done) | {_rng_key(e.get("script")) for e in pending
                                                 if isinstance(e, dict) and e.get("done")})},
        "mail_glitch": bool(mail.get("done")),
        "ace": bool(ace.get("done")),
        "party_levels": [p.get("level") for p in party[:6] if isinstance(p, dict)],
        "computed_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    _cache.update(t=now, key=key, val=val)
    return val


def _rng_key(script):
    """rng_pending の台本名 → rng_state.json の名前（rng_gift.py の GIFTS の名前）"""
    s = (script or "").lower()
    for name in ("lapras", "magikarp", "eevee", "snorlax", "mewtwo", "articuno", "zapdos", "moltres",
                 "hitmon", "omanyte", "kabuto", "aerodactyl"):
        if name in s:
            return name
    return s
