"""Switch の本体設定の「入力デバイスの動作チェック」の画面で、ボタンとスティックが効くかを目で確かめるための入力

使い方（Switch で動作チェックの画面を開いてから）:
  python firmware/m5stack-pabb2/tools/input_check.py --port COM4 buttons
  python firmware/m5stack-pabb2/tools/input_check.py --port COM4 sticks

- 画面を抜けたり本体の設定を変えたりしかねないボタン（+・−・HOME・キャプチャー）は押さない。
- sticks では X も押さない（スティックの補正の画面で補正を始めかねないため）。
- 押す順と名前を表示するので、画面の表示と見比べる。
- FRLG の自動操作（ev_train.py）が動いていたら COM4 を開かない（hw_check.py と同じ）。
"""
from __future__ import annotations

import argparse
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.normpath(os.path.join(HERE, "..", "..", "..", "lib", "autonsw")))

import hw_check  # noqa: E402
import pabb2  # noqa: E402

BUTTONS = ["A", "B", "Y", "X", "L", "R", "ZL", "ZR", "UP", "RIGHT", "DOWN", "LEFT", "LCLICK", "RCLICK"]
FORBIDDEN = {"PLUS", "MINUS", "HOME", "CAPTURE"}


def run_buttons(dev: pabb2.PABotBase2, hold_ms: int, gap_ms: int):
    for name in BUTTONS:
        assert name not in FORBIDDEN
        print(f"  {name}", flush=True)
        dev.send_state(hold_ms, pabb2.BTN[name])
        dev.send_state(gap_ms, 0)
        dev.wait_all(10)


def run_sticks(dev: pabb2.PABotBase2, hold_ms: int, gap_ms: int):
    moves = [("右", 1, 0), ("上", 0, 1), ("左", -1, 0), ("下", 0, -1)]
    for right in (False, True):
        side = "右スティック" if right else "左スティック"
        for amount in (1.0, 0.5):
            for label, dx, dy in moves:
                print(f"  {side} {label} {int(amount * 100)}%", flush=True)
                dev.hold_stick(dx * amount, dy * amount, hold_ms, release_ms=gap_ms, right=right)
                dev.wait_all(10)
        print(f"  {side} 一周", flush=True)
        import math
        for k in range(33):
            a = 2 * math.pi * k / 32
            dev.hold_stick(math.cos(a), math.sin(a), 40, release_ms=0, right=right)
        dev.send_state(gap_ms, 0)
        dev.wait_all(10)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", default="COM4")
    ap.add_argument("--hold", type=int, default=700, help="押している・倒している時間（ms）")
    ap.add_argument("--gap", type=int, default=500, help="離している時間（ms）")
    ap.add_argument("what", choices=["buttons", "sticks"])
    a = ap.parse_args()

    running = hw_check.automation_running()
    if running:
        print("NG: 自動操作が動いているので COM4 を開きません")
        return 2

    dev = pabb2.PABotBase2(a.port, verbose=False)
    dev.open()
    try:
        st = dev.get_status()
        if not (st["connected"] and st["ready"]):
            print("NG: Switch とつながっていない")
            return 1
        print("ボタン:" if a.what == "buttons" else "スティック:")
        if a.what == "buttons":
            run_buttons(dev, a.hold, a.gap)
        else:
            run_sticks(dev, a.hold, a.gap)
        print("終わり")
    finally:
        dev.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
