"""停止時のデバッグ情報の保存と、認識データセットの収集

停止時（save_stop_dump）: logs/stops/<時刻>/ に
  raw.png（撮影画像そのまま）/ gba.png（240x160）/ gba_x4.png / annotated.png（認識範囲の枠つき）
  rois/*.png（認識範囲の切り出し）/ preproc/*.png（文字の2値化など前処理の結果）
  info.json（停止理由・全候補と一致度・テンプレート・直近の文・直近30秒の入力・内部状態・実行予定だった操作）
を書く。scripts/replay_dump.py で、実機なしに同じ画像から認識をやり直せる。

データセット（Collector）: 未知の画面・一致度の低い画面・認識が食い違う画面を data/dataset/ に集める。
同じ見た目（差分ハッシュの距離 4 以下）は保存しない。ゲームの画像なので data/ の下（リポジトリに入れない）。
"""
import json
import time
from pathlib import Path

import cv2
import numpy as np

from common.paths import LOGS, DATA

STOPS = LOGS / "stops"
DATASET = DATA / "dataset"

COLORS = {"ok": (80, 200, 80), "fail": (60, 60, 230), "low": (0, 200, 230), "info": (230, 180, 60),
          "unknown": (160, 160, 160), "unimplemented": (120, 120, 120)}


def to_capture(box, space, geom):
    """検出の枠を撮影画像の座標にする"""
    if space == "capture" or not geom:
        return box
    x, y, w, h = geom["gba_rect"]
    sx, sy = geom["scale_x"], geom["scale_y"]
    return [x + box[0] * sx, y + box[1] * sy, x + box[2] * sx, y + box[3] * sy]


def annotate(frame, dets, geom):
    img = frame.copy()
    for d in dets or []:
        if d.get("space") == "tile":
            continue
        x0, y0, x1, y1 = [int(round(v)) for v in to_capture(d["box"], d.get("space", "gba"), geom)]
        c = COLORS.get(d.get("status"), (255, 255, 255))
        cv2.rectangle(img, (x0, y0), (x1, y1), c, 3)
        sc = d.get("score")
        lab = d["label"] + (f" {sc:.3f}" if isinstance(sc, (int, float)) else "")
        cv2.putText(img, lab, (x0 + 4, max(20, y0 - 6)), cv2.FONT_HERSHEY_SIMPLEX, 0.8, c, 2, cv2.LINE_AA)
    return img


def save_stop_dump(reason, frame=None, gba=None, last_msg=None, telemetry=None, runner=None, extra=None):
    """停止時の情報を保存し、保存先を返す。ここで失敗しても停止の処理は続ける（例外は info に書いて返す）"""
    d = STOPS / time.strftime("%Y%m%d_%H%M%S")
    d.mkdir(parents=True, exist_ok=True)
    info = {"reason": reason, "t": time.strftime("%Y-%m-%d %H:%M:%S"), "errors": []}
    msg = last_msg or {}
    geom = msg.get("geometry")
    try:
        if frame is not None:
            cv2.imwrite(str(d / "raw.png"), frame)
            if geom is None:
                from telemetry.client import geometry
                geom = geometry(frame.shape)
            cv2.imwrite(str(d / "annotated.png"), annotate(frame, msg.get("detections"), geom))
            if gba is None:
                from recognition.localize import to_gba
                gba = to_gba(frame)
        if gba is not None:
            cv2.imwrite(str(d / "gba.png"), gba)
            cv2.imwrite(str(d / "gba_x4.png"), cv2.resize(gba, None, fx=4, fy=4, interpolation=cv2.INTER_NEAREST))
            (d / "rois").mkdir(exist_ok=True)
            for i, det in enumerate(msg.get("detections") or []):
                if det.get("space") != "gba":
                    continue
                x0, y0, x1, y1 = [int(round(v)) for v in det["box"]]
                crop = gba[max(0, y0):max(0, y1), max(0, x0):max(0, x1)]
                if crop.size:
                    cv2.imwrite(str(d / "rois" / f"{i:02d}_{_safe(det['label'])}.png"),
                                cv2.resize(crop, None, fx=4, fy=4, interpolation=cv2.INTER_NEAREST))
            _save_preproc(gba, d / "preproc")
    except Exception as e:
        info["errors"].append(f"画像: {e!r}")
    info["geometry"] = geom
    info["last_frame"] = {k: v for k, v in msg.items() if k != "gba_jpeg"}
    info["templates"] = _templates()
    if telemetry is not None:
        info["inputs_30s"] = telemetry.recent_inputs(30)
        info["recent_frames"] = [{k: v for k, v in m.items() if k not in ("gba_jpeg",)} for m in list(telemetry.recent)[-10:]]
        info["recent_logs"] = list(telemetry.logs)[-60:]
        info["planned"] = telemetry.state.get("next_action")
        info["state"] = dict(telemetry.state)
    if runner is not None:
        try:
            info["runner"] = runner_state(runner)
        except Exception as e:
            info["errors"].append(f"内部状態: {e!r}")
    if extra:
        info.update(extra)
    (d / "info.json").write_text(json.dumps(info, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    return d


def runner_state(r):
    ctx = getattr(r, "_ctx", None)
    out = {"pos": r.pos, "facing": r.facing, "dry_run": r.dry_run, "last_hp": r.last_hp, "healing": r.healing,
           "balls": r.balls, "member_hp": r.member_hp, "pp": r.pp, "status_bad": r.status_bad,
           "main_species": r.main_species, "cancel_evolution": sorted(r.cancel_evolution),
           "trace_tail": r.trace[-60:]}
    if ctx is not None:
        out["ctx"] = {k: (sorted(v) if isinstance(v, set) else v) for k, v in vars(ctx).items()
                      if k not in ("log",) and _small(v)}
    try:
        out["recent_text"] = r.text.recent(20)
    except Exception:
        pass
    return out


def _small(v):
    try:
        return len(json.dumps(v, default=str)) < 4000
    except Exception:
        return False


def _save_preproc(gba, outdir):
    """文字認識の前処理（枠の内側の2値化）を、実際の関数で作って保存する"""
    from recognition import ocr
    outdir.mkdir(exist_ok=True)
    for kind, spec in ocr.BOXES.items():
        xa, xb = spec["x"]
        for li, (ya, yb) in enumerate(spec["lines"]):
            m = ocr.fg_mask(gba[ya:yb, xa:xb]).astype(np.uint8) * 255
            cv2.imwrite(str(outdir / f"ocr_{kind}_line{li}.png"), cv2.resize(m, None, fx=4, fy=4, interpolation=cv2.INTER_NEAREST))


def _templates():
    """画面の種類の判定に使うテンプレート（ファイルと範囲）"""
    try:
        from recognition.screen import UI_DIR, ScreenClassifier
        meta = UI_DIR / "templates.json"
        return {"file": str(meta), "thresholds": ScreenClassifier.THRESH,
                "items": json.loads(meta.read_text(encoding="utf-8"))}
    except Exception as e:
        return {"error": repr(e)}


def _safe(s):
    return "".join(c if c.isalnum() or c in "-_" else "_" for c in str(s))[:40]


# ---------------- データセットの収集 ----------------
def dhash(gba, size=8):
    g = cv2.cvtColor(gba, cv2.COLOR_BGR2GRAY)
    s = cv2.resize(g, (size + 1, size), interpolation=cv2.INTER_AREA)
    bits = (s[:, 1:] > s[:, :-1]).flatten()
    return int("".join("1" if b else "0" for b in bits), 2)


class Collector:
    PRIORITY = ("move_select", "party_select", "switch", "bag", "summary", "status", "learn_move", "evolution",
                "catch_result", "battle_end")

    def __init__(self, root=DATASET, min_interval=2.0, max_dist=4, enabled=True):
        self.root = Path(root)
        self.min_interval, self.max_dist = min_interval, max_dist
        self.enabled = enabled
        self.hashes = []
        self._last = 0.0
        self.saved = 0
        idx = self.root / "index.jsonl"
        if idx.exists():
            for line in idx.read_text(encoding="utf-8").splitlines():
                try:
                    self.hashes.append(int(json.loads(line)["dhash"], 16))
                except Exception:
                    pass

    def offer(self, gba, reason, frame=None, meta=None, force=False):
        """保存したら保存先、しなければ None。重い処理は保存するときだけ"""
        if not self.enabled or gba is None:
            return None
        now = time.time()
        if not force and now - self._last < self.min_interval:
            return None
        h = dhash(gba)
        if any(bin(h ^ x).count("1") <= self.max_dist for x in self.hashes):
            return None
        self._last = now
        self.hashes.append(h)
        sub = self.root / _safe(reason)
        sub.mkdir(parents=True, exist_ok=True)
        stem = time.strftime("%Y%m%d_%H%M%S") + f"_{h:016x}"
        cv2.imwrite(str(sub / f"{stem}_gba.png"), gba)
        if frame is not None:
            cv2.imwrite(str(sub / f"{stem}_raw.png"), frame)
        rec = {"file": str((sub / stem).relative_to(self.root)), "reason": reason, "dhash": f"{h:016x}",
               "t": time.strftime("%Y-%m-%d %H:%M:%S"), **(meta or {})}
        with open(self.root / "index.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")
        self.saved += 1
        return sub / stem
