"""戦闘をA連打で進める（1番目の技を使い続ける）。戦闘画面が消えたら終了。
python battle.py [OUT.png] [--max 200] [--quiet 2.5]
途中の画面は撮影しない（終了時の1枚と、約5秒ごとの記録用フレームを work/battle_log に保存）。"""
import argparse, time, json, os, datetime, cv2
import sys as _sys; from pathlib import Path as _Path; _sys.path.insert(0, str(_Path(__file__).resolve().parents[3] / "lib" / "autonsw"))  # lib/autonsw の pabb2・capture
from pabb2 import PABotBase2
from capture import Capture
from vision import is_dialog, is_black, is_battle_box, small

ap = argparse.ArgumentParser(); ap.add_argument("out", nargs="?", default="../work/battle_end.png")
ap.add_argument("--max", type=int, default=200); ap.add_argument("--quiet", type=float, default=2.5)
a = ap.parse_args()
here = os.path.dirname(os.path.abspath(__file__)); logdir = os.path.join(here, "..", "work", "battle_log"); os.makedirs(logdir, exist_ok=True)
cap = Capture(); d = PABotBase2("COM4", log=lambda *x: None); d.open()
n = 0; t0 = time.monotonic(); lastsave = 0
try:
    assert d.wait_connected(10)
    last = time.monotonic()
    while n < a.max:
        f = cap.frame(max_age=0.2)
        if is_battle_box(f) or is_dialog(f) or is_black(f):
            last = time.monotonic()
        elif time.monotonic() - last > a.quiet:
            break
        if time.monotonic() - lastsave > 5:
            cv2.imwrite(os.path.join(logdir, f"{datetime.datetime.now():%H%M%S}.png"), small(f)); lastsave = time.monotonic()
        d.press("A", ms=80, release_ms=320, wait=True); n += 1
    time.sleep(0.3)
    cv2.imwrite(a.out, small(cap.frame()))
    print(f"presses={n} {time.monotonic()-t0:.1f}s saved {a.out}")
    with open(os.path.join(here, "..", "work", "actions.jsonl"), "a", encoding="utf-8") as fp:
        fp.write(json.dumps({"t": datetime.datetime.now().isoformat(timespec="seconds"), "tokens": ["BATTLE:A-spam"], "presses": n,
                             "shot": os.path.abspath(a.out), "note": os.environ.get("NOTE", "")}, ensure_ascii=False) + chr(10))
finally:
    d.close(); cap.close()
