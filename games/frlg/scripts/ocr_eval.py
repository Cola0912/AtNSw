"""文字認識（OCR）の評価（2026-12-06、次期開発指示 1.5）。

正解を付けた実機の画像で、読み取り・補正・出来事の取り出しを測る。調整用（tune）と評価用（eval）は
画像の名前から決まる（md5 の先頭の値）。調整は tune だけを見て行い、eval は確かめるときだけ使う。

置き場所（data/ は公開リポジトリに入らない。実機の画面はゲーム由来の素材）:
  data/ocr_eval/img/<id>.png        GBA画像（240x160）。textwatch が残した logs/ocr_samples/ と同じ形
  data/ocr_eval/candidates.jsonl    正解を付ける前の候補 {id, file, box, pred, score, source}
  data/ocr_eval/labels.jsonl        正解 {id, file, box, text, split, by, t}（events を書けば出来事の正解にもなる）

使い方:
  python scripts/ocr_eval.py import                 logs/ocr_samples と logs/ocr_low から候補を取り込む
  python scripts/ocr_eval.py sheet --n 24           正解の付いていない候補を一覧の画像にする（目で読む用）
  python scripts/ocr_eval.py label <id> "文/2行目"  正解を付ける（/ は改行。読めない画像は --skip）
  python scripts/ocr_eval.py eval --split eval      測る（CER・完全一致・出来事の適合率/再現率/F1・誤った更新・時間）

一致度・CER は確率ではない。正解の文は人が画像を見て付けたもので、OCR の結果を写したものではない。
"""
import argparse
import datetime
import hashlib
import json
import shutil
import statistics
import sys
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import cv2  # noqa: E402
import numpy as np  # noqa: E402

from recognition import ocr  # noqa: E402
from recognition.text_events import parse  # noqa: E402
from recognition.textfix import correct  # noqa: E402

DATA = ROOT / "data" / "ocr_eval"
IMG = DATA / "img"
CANDS = DATA / "candidates.jsonl"
LABELS = DATA / "labels.jsonl"
LOGS = ROOT / "logs"
# 記録（手持ち・技・お金など）を変える出来事。正解に無いのに出たら「誤った更新」
STATE_TYPES = {"learned", "forgot", "level_up", "caught", "evolved", "fainted", "opp_fainted", "blackout",
               "status_me", "poisoned", "exp", "not_learned"}


def split_of(sid):
    """調整用 tune / 評価用 eval。画像の名前だけで決まる（中身や結果を見て振り分けない）"""
    return "tune" if hashlib.md5(sid.encode("utf-8")).digest()[0] % 2 == 0 else "eval"


def _jsonl(path):
    if not path.exists():
        return []
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def _append(path, rec):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def _best_box(g):
    """枠の種類が記録されていない画像: 戦闘の枠と会話の枠の両方で読み、一致度の高い方"""
    best = None
    for box in ("battle", "dialog"):
        text, sc, _ = ocr.read_gba(g, box)
        if text.strip() and (best is None or sc > best[2]):
            best = (box, text, sc)
    return best


# ---------- 取り込み ----------
def cmd_import(a):
    have = {c["id"] for c in _jsonl(CANDS)}
    seen = {(c["box"], c["pred"]) for c in _jsonl(CANDS)}
    n = 0
    src = Path(a.samples)
    for r in _jsonl(src / "index.jsonl"):
        sid = Path(r["file"]).stem
        if sid in have or (r["box"], r["raw"]) in seen or not (src / r["file"]).exists():
            continue
        IMG.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src / r["file"], IMG / f"{sid}.png")
        _append(CANDS, {"id": sid, "file": f"{sid}.png", "box": r["box"], "pred": r["raw"], "score": r["score"],
                        "source": "ocr_samples"})
        have.add(sid)
        seen.add((r["box"], r["raw"]))
        n += 1
    low = Path(a.low)
    for p in sorted(low.glob("*.png"))[: a.limit]:
        sid = "low_" + p.stem
        if sid in have:
            continue
        fr = cv2.imread(str(p))
        if fr is None:
            continue
        g = ocr.sample_gba(fr, off=ocr.calibrate_offset(fr)) if fr.shape[1] != ocr.GBA_W else fr
        b = _best_box(g)
        if b is None or (b[0], b[1]) in seen:
            continue          # 同じ文の撮り直し（読みにくかった画面は続けて何枚も残る）
        IMG.mkdir(parents=True, exist_ok=True)
        cv2.imwrite(str(IMG / f"{sid}.png"), g)
        _append(CANDS, {"id": sid, "file": f"{sid}.png", "box": b[0], "pred": b[1], "score": round(b[2], 3),
                        "source": "ocr_low"})
        have.add(sid)
        seen.add((b[0], b[1]))
        n += 1
    print(f"取り込んだ候補 {n} 件（合計 {len(have)} 件）")


# ---------- 正解を付ける ----------
def _labeled():
    out = {}
    for r in _jsonl(LABELS):
        out[r["id"]] = r          # 後から付けた正解が優先（直したとき）
    return out


def cmd_sheet(a):
    lab = _labeled()
    todo = [c for c in _jsonl(CANDS) if c["id"] not in lab][a.offset: a.offset + a.n]
    if not todo:
        print("正解の付いていない候補は無い")
        return
    tiles = []
    for c in todo:
        g = cv2.imread(str(IMG / c["file"]))
        spec = ocr.BOXES[c["box"]]
        y0, y1 = spec["lines"][0][0] - 2, spec["lines"][-1][1] + 2
        crop = cv2.resize(g[y0:y1, 0:240], None, fx=3, fy=3, interpolation=cv2.INTER_NEAREST)
        head = np.full((22, crop.shape[1], 3), 30, np.uint8)
        cv2.putText(head, f"{len(tiles)}: {c['id']}", (4, 16), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 255, 255), 1)
        tiles.append(np.vstack([head, crop]))
        print(f"{len(tiles) - 1}: {c['id']}\t{c['box']}\t{c['pred']!r}")
    cols = 2
    while len(tiles) % cols:
        tiles.append(np.zeros_like(tiles[0]))
    rows = [np.hstack(tiles[i:i + cols]) for i in range(0, len(tiles), cols)]
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(out), np.vstack(rows))
    print(f"一覧の画像: {out}")


def cmd_label(a):
    if a.file:
        # まとめて付ける: 1行に「id<TAB>正解の文」（/ は改行、「-」は使わない画像）
        for ln in Path(a.file).read_text(encoding="utf-8").splitlines():
            if not ln.strip() or ln.startswith("#"):
                continue
            sid, _, text = ln.partition("\t")
            cmd_label(argparse.Namespace(id=sid.strip(), text=text, box=None, skip=text.strip() == "-",
                                         by=a.by, file=None))
        return
    cand = {c["id"]: c for c in _jsonl(CANDS)}
    c = cand.get(a.id)
    if c is None:
        sys.exit(f"候補に無い: {a.id}")
    rec = {"id": a.id, "file": c["file"], "box": a.box or c["box"], "split": split_of(a.id), "by": a.by,
           "t": datetime.datetime.now().isoformat(timespec="seconds")}
    if a.skip:
        rec["skip"] = True        # 文の枠ではない・途中で切れていて正解が決められない
    else:
        rec["text"] = a.text.replace("/", "\n")
    _append(LABELS, rec)
    print(f"{a.id}: {rec.get('text', '（使わない）')!r}  [{rec['split']}]")


# ---------- 測る ----------
def lev(a, b):
    """編集距離（文字の挿入・削除・置換の最小回数）"""
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def _norm(t):
    return "\n".join(ln.rstrip() for ln in t.replace("▼", "").splitlines()).strip()


def _ns(t):
    return "".join(t.split())


def _ev_key(e):
    return (e["type"], e.get("species"), e.get("move"), e.get("num"), e.get("side"), e.get("cond"))


def evaluate(labels, min_score=0.8):
    """min_score: 見張り（textwatch）と同じく、一致度がこれ未満の読みは捨てる（文なし・出来事なしとして数える）"""
    rows = []
    for r in labels:
        g = cv2.imread(str(IMG / r["file"]))
        t0 = time.perf_counter()
        raw, sc, lines = ocr.read_gba(g, r["box"])
        text, fixes = correct(raw, ocr.line_chars(lines))
        dt = time.perf_counter() - t0
        rejected = bool(raw.strip()) and sc < min_score
        if rejected:
            raw = text = ""
        truth = _norm(r["text"])
        tev = r.get("events")
        tev = [tuple(x) if isinstance(x, list) else _ev_key(x) for x in tev] if tev is not None \
            else [_ev_key(e) for e in parse(truth)]
        pev = [_ev_key(e) for e in parse(text)]
        rows.append({"id": r["id"], "split": r["split"], "truth": truth, "raw": _norm(raw), "text": _norm(text),
                     "score": sc, "fixes": len(fixes), "t": dt, "tev": tev, "pev": pev, "rejected": rejected,
                     "ev_from_label": r.get("events") is not None})
    return rows


def summarize(rows):
    if not rows:
        return {}
    chars = sum(len(r["truth"]) for r in rows)
    tp = fp = fn = wrong = 0
    for r in rows:
        tc, pc = Counter(r["tev"]), Counter(r["pev"])
        both = tc & pc
        tp += sum(both.values())
        fp += sum((pc - tc).values())
        fn += sum((tc - pc).values())
        wrong += sum(n for k, n in (pc - tc).items() if k[0] in STATE_TYPES)
    p = tp / (tp + fp) if tp + fp else None
    rc = tp / (tp + fn) if tp + fn else None
    f1 = 2 * p * rc / (p + rc) if p and rc else None
    ts = sorted(r["t"] for r in rows)
    return {
        "n": len(rows),
        "cer_raw": round(sum(lev(r["raw"], r["truth"]) for r in rows) / max(chars, 1), 4),
        "cer": round(sum(lev(r["text"], r["truth"]) for r in rows) / max(chars, 1), 4),
        # 空白を除いた CER（「!」の後ろの空白は画像から決めにくい。字そのものの誤りを見る）
        "cer_nospace": round(sum(lev(_ns(r["text"]), _ns(r["truth"])) for r in rows) / max(sum(len(_ns(r["truth"])) for r in rows), 1), 4),
        "rejected": sum(r["rejected"] for r in rows),
        "exact_raw": round(sum(r["raw"] == r["truth"] for r in rows) / len(rows), 3),
        "exact": round(sum(r["text"] == r["truth"] for r in rows) / len(rows), 3),
        "event_tp": tp, "event_fp": fp, "event_fn": fn,
        "event_precision": None if p is None else round(p, 3),
        "event_recall": None if rc is None else round(rc, 3),
        "event_f1": None if f1 is None else round(f1, 3),
        "wrong_updates": wrong,
        "events_from_label": sum(r["ev_from_label"] for r in rows),
        "ocr_ms_mean": round(1000 * statistics.mean(ts), 2),
        "ocr_ms_p95": round(1000 * ts[min(len(ts) - 1, int(0.95 * len(ts)))], 2),
    }


def online_latency(path=LOGS / "ocr_stream.jsonl"):
    """実機の記録から、文が最初に見えてから確定するまでの時間（確定の根拠ごと）"""
    by = {}
    for r in _jsonl(path):
        if r.get("latency_s") is not None:
            by.setdefault(r.get("ready", "?"), []).append(r["latency_s"])
    out = {}
    for k, v in by.items():
        v.sort()
        out[k] = {"n": len(v), "median_s": round(statistics.median(v), 3), "p95_s": round(v[min(len(v) - 1, int(0.95 * len(v)))], 3)}
    return out


def cmd_eval(a):
    labels = [r for r in _labeled().values() if not r.get("skip")]
    if a.split != "all":
        labels = [r for r in labels if r["split"] == a.split]
    rows = evaluate(labels, a.min_score)
    s = summarize(rows)
    lat = online_latency()
    if a.json:
        print(json.dumps({"split": a.split, "summary": s, "latency": lat}, ensure_ascii=False, indent=1))
        return
    print(f"分け: {a.split}  件数: {s.get('n', 0)}")
    if not rows:
        print("正解の付いた画像が無い（import → sheet → label の順に付ける）")
    else:
        print(f"一致度 {a.min_score} 未満で捨てた読み: {s['rejected']} 件（文なしとして数える。見張りと同じ）")
        print(f"CER（字の誤り率）: 補正前 {s['cer_raw']:.4f} → 補正後 {s['cer']:.4f}（空白を除くと {s['cer_nospace']:.4f}）")
        print(f"完全一致: 補正前 {s['exact_raw']:.3f} → 補正後 {s['exact']:.3f}")
        print(f"出来事: 適合率 {s['event_precision']}  再現率 {s['event_recall']}  F1 {s['event_f1']}"
              f"（正解 {s['event_tp'] + s['event_fn']} 件、誤検出 {s['event_fp']}、見落とし {s['event_fn']}。"
              f"出来事の正解を手で書いたもの {s['events_from_label']} 件、他は正解の文から取り出した）")
        print(f"誤った更新（記録を変える出来事の誤検出）: {s['wrong_updates']}")
        print(f"読み取りの時間: 平均 {s['ocr_ms_mean']} ms、95% {s['ocr_ms_p95']} ms（キャッシュ無しの1枚ずつ）")
        bad = [r for r in rows if r["text"] != r["truth"] or Counter(r["pev"]) != Counter(r["tev"])]
        for r in bad[: a.show]:
            print(f"  ✗ {r['id']}  正解 {r['truth']!r}\n      読み {r['text']!r}" + (f"（補正前 {r['raw']!r}）" if r["raw"] != r["text"] else ""))
            if Counter(r["pev"]) != Counter(r["tev"]):
                print(f"      出来事 正解 {r['tev']}  読み {r['pev']}")
    if lat:
        print("確定までの時間（実機の記録 logs/ocr_stream.jsonl）: " +
              "、".join(f"{k} 中央値 {v['median_s']} 秒・95% {v['p95_s']} 秒（{v['n']} 件）" for k, v in lat.items()))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("import")
    p.add_argument("--samples", default=str(LOGS / "ocr_samples"))
    p.add_argument("--low", default=str(LOGS / "ocr_low"))
    p.add_argument("--limit", type=int, default=100000)
    p = sub.add_parser("sheet")
    p.add_argument("--n", type=int, default=24)
    p.add_argument("--offset", type=int, default=0)
    p.add_argument("--out", default=str(DATA / "sheet.png"))
    p = sub.add_parser("label")
    p.add_argument("id", nargs="?")
    p.add_argument("text", nargs="?", default="")
    p.add_argument("--file", help="まとめて付ける（id<TAB>正解の文）")
    p.add_argument("--box")
    p.add_argument("--skip", action="store_true")
    p.add_argument("--by", default="human")
    p = sub.add_parser("eval")
    p.add_argument("--split", choices=("eval", "tune", "all"), default="eval")
    p.add_argument("--show", type=int, default=20)
    p.add_argument("--json", action="store_true")
    p.add_argument("--min-score", type=float, default=0.8, help="これ未満の読みは捨てる（0 で捨てない）")
    a = ap.parse_args()
    {"import": cmd_import, "sheet": cmd_sheet, "label": cmd_label, "eval": cmd_eval}[a.cmd](a)


if __name__ == "__main__":
    main()
