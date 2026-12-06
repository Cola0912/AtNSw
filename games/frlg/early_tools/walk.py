"""画面のずれ（位相相関）で歩数を数えながら歩く。
python walk.py OUT.png R2 U3 L1 D4 ...   （R/L/U/D+マス数。WAIT:ms も可）
1マス=画面上52px（960x540換算）。動かなければ1回だけ押し直し、それでも動かなければ「ぶつかった」として中断。"""
import sys, time, json, os, datetime, cv2, numpy as np
import sys as _sys; from pathlib import Path as _Path; _sys.path.insert(0, str(_Path(__file__).resolve().parents[3] / "lib" / "autonsw"))  # lib/autonsw の pabb2・capture
from pabb2 import PABotBase2
from capture import Capture
from vision import small, is_black

TILE = 52
DIRS = {"R": ("RIGHT", (-1, 0)), "L": ("LEFT", (1, 0)), "U": ("UP", (0, 1)), "D": ("DOWN", (0, -1))}  # 背景の動く向き


def gray(f):
    g = cv2.cvtColor(small(f)[20:500, 120:840], cv2.COLOR_BGR2GRAY).astype(np.float32)
    return g


def shift(a, b):
    (dx, dy), resp = cv2.phaseCorrelate(gray(a), gray(b))
    return dx, dy, resp


def settle(cap, t=0.12):
    time.sleep(t)
    return cap.frame(max_age=0.1)


def wait_still(cap, timeout=1.5, thr=1.0):
    """連続フレームの差が小さくなる（画面が止まる）まで待つ"""
    prev = gray(cap.frame(max_age=0.1)); t = time.monotonic() + timeout
    while time.monotonic() < t:
        time.sleep(0.05)
        cur = gray(cap.frame(max_age=0.1))
        if np.abs(cur - prev).mean() < thr:
            return cur
        prev = cur
    return prev


def step(d, cap, key, sign, log):
    """1マス歩く。戻り値: 'ok' / 'ok2' / 'blocked' / 'warp'"""
    for attempt in range(3):
        before = wait_still(cap)
        d.press(key, ms=250, release_ms=40, wait=True)
        time.sleep(0.05)
        if is_black(cap.frame(max_age=0.1)):
            return "warp"
        after = wait_still(cap)
        if is_black(cap.frame(max_age=0.1)):
            return "warp"
        (dx, dy), r = cv2.phaseCorrelate(before, after)
        moved = dx * sign[0] + dy * sign[1]
        log(f"  {key} try{attempt} dx={dx:.1f} dy={dy:.1f} resp={r:.2f}")
        if TILE * 0.7 < moved < TILE * 1.3:
            return "ok"
        if TILE * 1.7 < moved < TILE * 2.3:
            return "ok2"
    return "blocked"


def run(tokens, out, d=None, cap=None, log=print):
    own = d is None
    if own:
        cap = Capture(); d = PABotBase2("COM4", log=lambda *x: None); d.open(); assert d.wait_connected(10)
    result = []
    try:
        for tok in tokens:
            if tok.startswith("WAIT:"):
                d.send_state(int(tok[5:]), 0); d.wait_all(); continue
            k, n = tok[0].upper(), int(tok[1:] or 1)
            key, sign = DIRS[k]
            done = 0
            while done < n:
                r = step(d, cap, key, sign, log)
                if r == "ok": done += 1
                elif r == "ok2": done += 2
                else:
                    log(f"{tok}: {done}/{n} で {r}"); break
            result.append((tok, done, r if done < n else "ok"))
            if done < n: break
        time.sleep(0.5)
        if out: cv2.imwrite(out, small(cap.frame()))
    finally:
        if own:
            d.close(); cap.close()
    return result


if __name__ == "__main__":
    out = sys.argv[1]; toks = sys.argv[2:]
    res = run(toks, out)
    print("result:", res, "saved", out)
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "work", "actions.jsonl"), "a", encoding="utf-8") as fp:
        fp.write(json.dumps({"t": datetime.datetime.now().isoformat(timespec="seconds"), "tokens": ["WALK"] + toks, "result": res,
                             "shot": os.path.abspath(out), "note": os.environ.get("NOTE", "")}, ensure_ascii=False) + chr(10))
