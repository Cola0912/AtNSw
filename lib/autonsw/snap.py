"""ボタン列を送って最後に撮影する小道具: python snap.py OUT.png A:100:1500 RIGHT:60:300 ..."""
import sys, time, cv2, json, os, datetime
from pabb2 import PABotBase2
from capture import Capture
out = sys.argv[1]
cap = Capture()
d = PABotBase2("COM4", log=lambda *a: None); d.open()
try:
    assert d.wait_connected(10)
    for tok in sys.argv[2:]:
        parts = tok.split(":")
        name = parts[0]; ms = int(parts[1]) if len(parts) > 1 else 80; rel = int(parts[2]) if len(parts) > 2 else 300
        rep = int(parts[3]) if len(parts) > 3 else 1
        for _ in range(rep):
            if name == "WAIT":
                d.send_state(ms, 0)
            else:
                d.press(*name.split("+"), ms=ms, release_ms=rel)
    d.wait_all(120); time.sleep(0.8)
    cv2.imwrite(out, cv2.resize(cap.frame(), (960, 540)))
    print("saved", out)
    # 有効だった操作を2周目で再利用するため、全操作を記録する（NOTE環境変数で説明を付けられる）
    rec = {"t": datetime.datetime.now().isoformat(timespec="seconds"), "tokens": sys.argv[2:],
           "shot": os.path.abspath(out), "note": os.environ.get("NOTE", "")}
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "work", "actions.jsonl"), "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + chr(10))
finally:
    d.close(); cap.close()
