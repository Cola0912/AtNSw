"""会話をBで送り、会話ウィンドウが消えるまで続ける: python talk.py [OUT.png] [--key B] [--max 60]"""
import argparse, sys, time, json, os, datetime, cv2
import sys as _sys; from pathlib import Path as _Path; _sys.path.insert(0, str(_Path(__file__).resolve().parents[3] / "lib" / "autonsw"))  # lib/autonsw の pabb2・capture
from pabb2 import PABotBase2
from capture import Capture
from vision import is_dialog, is_black, small

ap = argparse.ArgumentParser(); ap.add_argument("out", nargs="?", default="../work/talk.png")
ap.add_argument("--key", default="B"); ap.add_argument("--max", type=int, default=60)
ap.add_argument("--quiet", type=float, default=1.5, help="この秒数ウィンドウが出なければ終了")
a = ap.parse_args()
cap = Capture(); d = PABotBase2("COM4", log=lambda *x: None); d.open()
n = 0
try:
    assert d.wait_connected(10)
    last = time.monotonic()
    while n < a.max:
        f = cap.frame(max_age=0.2)
        if is_dialog(f) or is_black(f):
            last = time.monotonic()
            d.press(a.key, ms=80, release_ms=250, wait=True); n += 1
        elif time.monotonic() - last > a.quiet:
            break
        else:
            time.sleep(0.1)
    time.sleep(0.3)
    cv2.imwrite(a.out, small(cap.frame())); print(f"presses={n} saved {a.out}")
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "work", "actions.jsonl"), "a", encoding="utf-8") as fp:
        fp.write(json.dumps({"t": datetime.datetime.now().isoformat(timespec="seconds"), "tokens": [f"TALK:{a.key}"], "presses": n,
                             "shot": os.path.abspath(a.out), "note": os.environ.get("NOTE", "")}, ensure_ascii=False) + chr(10))
finally:
    d.close(); cap.close()
