"""Switch が操作なしで自動スリープしないよう、ゲームに影響しない入力を定期的に送る（Switch の設定は変えない）。

送る入力: 右スティックをわずかに倒して戻す（GBA のゲームには右スティックの割り当てがない。実機で影響がないことを確認してから使う）。
COM4 を占有するので、自動進行のスクリプトを動かす前に必ず止める。

  python scripts/keepalive.py --interval 45
"""
import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from controller.pad import AUTONSW, KNOWN_PORTS  # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--interval", type=float, default=45.0)
    ap.add_argument("--port", default="COM4")
    ap.add_argument("--count", type=int, default=0, help="この回数で終える（0 は止めるまで）")
    a = ap.parse_args(argv)
    if a.port not in KNOWN_PORTS:
        sys.exit(f"{a.port} は確認済みのポートではない")
    sys.path.insert(0, str(AUTONSW))
    from pabb2 import PABotBase2
    d = PABotBase2(a.port, log=lambda *x: None)
    d.open()
    n = 0
    try:
        while a.count == 0 or n < a.count:
            st = d.get_status()
            if st["connected"]:
                d.hold_stick(0.3, 0.0, ms=60, release_ms=60, right=True, wait=True)
                print(time.strftime("%H:%M:%S"), "keepalive", flush=True)
            else:
                print(time.strftime("%H:%M:%S"), "Switch と未接続（スリープ中？）", flush=True)
            n += 1
            time.sleep(a.interval)
    finally:
        d.close()


if __name__ == "__main__":
    main()
