"""停止時に保存した情報（logs/stops/<時刻>/）から、実機なしで認識をやり直す

  python scripts/replay_dump.py                 # いちばん新しい停止
  python scripts/replay_dump.py 20261206_161343

raw.png（撮影画像そのまま）に、自動攻略と同じ処理（画面の分類・位置推定・文字認識）をかけ、
停止時に記録した結果（info.json の last_frame）と並べて出す。認識を直したときの確認・回帰テストに使う。
"""
import json
import sys
from pathlib import Path

import cv2

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from common.paths import LOGS  # noqa: E402
from recognition.localize import Localizer, to_gba  # noqa: E402
from recognition.screen import ScreenClassifier  # noqa: E402
from recognition import ocr  # noqa: E402


def main(argv=None):
    argv = argv if argv is not None else sys.argv[1:]
    stops = LOGS / "stops"
    d = stops / argv[0] if argv else sorted(p for p in stops.iterdir() if p.is_dir())[-1]
    info = json.loads((d / "info.json").read_text(encoding="utf-8"))
    print(f"停止: {info['reason']}（{info['t']}）  {d}")
    raw = cv2.imread(str(d / "raw.png"))
    if raw is None:
        print("raw.png が無い")
        return 1
    gba = to_gba(raw)
    cls = ScreenClassifier()
    st = cls.classify(gba)
    last = info.get("last_frame") or {}
    print("\n[画面の分類]  やり直し / 停止時の記録 / しきい値")
    for k, v in sorted(st.scores.items(), key=lambda kv: -kv[1]):
        print(f"  {k:12s} {v:.3f} / {last.get('screen_scores', {}).get(k, '—')} / {cls.THRESH.get(k)}")
    print(f"  結果: {st.kind}（停止時: {last.get('screen')}）")
    pos = (info.get("runner") or {}).get("pos")
    loc = Localizer()
    hits = loc.locate(gba, prior=[pos[0]] if pos else None, top=5, accept=0.3)
    print("\n[位置推定] 上位5件（TM_CCOEFF_NORMED。確率ではない）")
    for h in hits:
        print(f"  {h.map_id} ({h.x}, {h.y}) 一致度 {h.score:.3f} ずれ {h.offset}")
    if len(hits) >= 2:
        print(f"  第1・第2候補の差 {hits[0].score - hits[1].score:.3f}")
    print("\n[文字認識] 枠ごと")
    g = ocr.sample_gba(raw, off=ocr.calibrate_offset(raw))
    for kind in ocr.BOXES:
        lines = ocr.read_box(g, kind)
        print(f"  {kind:12s} " + " / ".join(f"{l['text']}({l['score']})" for l in lines if l.get("text")))
    print("\n[停止時の記録]")
    print("  直近の文: " + " / ".join(((info.get("runner") or {}).get("recent_text") or [])[-5:]))
    print(f"  直近30秒の入力: {len(info.get('inputs_30s') or [])} 回  実行予定だった操作: {info.get('planned')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
