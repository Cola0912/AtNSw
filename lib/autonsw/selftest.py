"""接続・操作・映像の動作確認

使い方: python selftest.py [--port COM4] [--camera N]
Pokémon Automation 本体は閉じてから実行すること（COMポートとカメラを占有するため）。
"""
import argparse
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from pabb2 import PABotBase2, CONTROLLER_NS1_PRO  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", default="COM4")
    ap.add_argument("--camera", type=int, default=None)
    ap.add_argument("--list-cameras", action="store_true")
    ap.add_argument("--no-input", action="store_true", help="ボタン入力テストをしない")
    ap.add_argument("--out", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "work"))
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)

    if a.list_cameras:
        from capture import list_cameras
        for i, size in list_cameras():
            print(f"camera {i}: {size}")
        return

    dev = PABotBase2(a.port, verbose=False)
    dev.open()
    try:
        mode = dev.read_controller_mode()
        print(f"controller mode = {mode:#x}")
        if mode != CONTROLLER_NS1_PRO:
            dev.set_controller_mode(CONTROLLER_NS1_PRO)
        print("waiting for Switch connection...")
        if not dev.wait_connected(30):
            print("NG: Switchに接続できませんでした（30秒）")
            return 1
        print(f"connected, player lights = {dev.player_lights:#x}")

        cap = None
        if a.camera is not None:
            from capture import Capture
            import cv2
            cap = Capture(a.camera)
            f = cap.frame()
            p = os.path.join(a.out, "selftest_before.png")
            cv2.imwrite(p, f)
            print(f"frame {f.shape[1]}x{f.shape[0]} saved: {os.path.abspath(p)}")

        if not a.no_input:
            t0 = time.monotonic()
            for name in ("RIGHT", "LEFT"):
                dev.press(name, ms=80, release_ms=300)
            ok = dev.wait_all(10)
            print(f"input test: {'OK' if ok else 'TIMEOUT'} ({time.monotonic() - t0:.2f}s)")

        if cap is not None:
            time.sleep(0.5)
            p = os.path.join(a.out, "selftest_after.png")
            cv2.imwrite(p, cap.frame())
            print(f"saved: {os.path.abspath(p)}")
            cap.close()
    finally:
        dev.close()
    return 0


if __name__ == "__main__":
    sys.exit(main() or 0)
