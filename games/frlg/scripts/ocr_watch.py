"""画面の文字を常に見張って記録する（自動進行を動かしていないとき用。コントローラには触れない）。

  python scripts/ocr_watch.py                 # カメラを見続け、確定した文を表示して logs/ocr_stream.jsonl に書く
  python scripts/ocr_watch.py --tail 20       # 記録の最後の20件を表示する（Claude に渡すのはこれ）
  python scripts/ocr_watch.py --image a.png   # 1枚の画像を読む

自動進行（autoplay / ev_train）を動かしている間は、その中で同じ見張りが動いて同じ記録に書く
（カメラを2つのプロセスで開かないように、ここは自動進行を止めているときに使う）。
"""
import argparse
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from controller.pad import AUTONSW  # noqa: E402
from recognition import ocr  # noqa: E402
from recognition.localize import to_gba  # noqa: E402
from recognition.screen import ScreenClassifier  # noqa: E402
from recognition.textwatch import STREAM, TextWatcher, tail  # noqa: E402


def show(rec):
    ev = ", ".join(e["type"] + ("(" + (e.get("species") or e.get("name") or "") + ")" if e.get("name") else "")
                   for e in rec["events"])
    print(f"{rec['t'][11:23]} [{rec['screen']}] {rec['text']!r} {rec['score']}" + (f"  → {ev}" if ev else ""), flush=True)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--tail", type=int)
    ap.add_argument("--image")
    ap.add_argument("--cam", type=int, default=int(os.environ.get("AUTONSW_CAM", 3)))
    ap.add_argument("--interval", type=float, default=0.08)
    ap.add_argument("--seconds", type=float, default=0, help="この秒数で終える（0 は止めるまで）")
    a = ap.parse_args(argv)
    if a.tail:
        for r in tail(a.tail):
            show(r)
        return
    cls = ScreenClassifier()
    if a.image:
        import cv2
        f = cv2.imread(a.image)
        st = cls.classify(to_gba(f))
        from recognition.textwatch import BOX_OF
        t, s, lines = ocr.read_text(f, BOX_OF.get(st.kind, "dialog"))
        print(st.kind, s, repr(t))
        return
    sys.path.insert(0, str(AUTONSW))
    from capture import Capture
    cap = Capture(a.cam)
    w = TextWatcher()
    print(f"見張り開始（{STREAM}）", flush=True)
    t0 = time.monotonic()
    last_kind = None
    try:
        while not a.seconds or time.monotonic() - t0 < a.seconds:
            f = cap.frame(max_age=0.3)
            g = to_gba(f)
            st = cls.classify(g)
            if st.kind in ("field_or_other", "black") and last_kind not in (None, "field_or_other", "black"):
                w.reset_box()
            last_kind = st.kind
            rec = w.update(f, st.kind, gba=g)
            if rec:
                show(rec)
            time.sleep(a.interval)
    finally:
        cap.close()


if __name__ == "__main__":
    main()
