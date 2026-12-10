"""自動攻略を動かしていないとき（手で操作しているとき）も、デバッグ表示（scripts/debug_server.py）に画面を送り続ける。

  python scripts/screen_relay.py            # カメラ 3 を 5 回/秒 送る

- カメラを読むだけで、COM4（コントローラー）には触らない。自動攻略を始めるときは止める
  （自動攻略が自分で画面を送るので、二重に送らないため）。
- 状態は MANUAL として送り、DISCONNECTED と表示されないようにする。
"""
import argparse
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from telemetry.client import Telemetry  # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--cam", type=int, default=int(os.environ.get("AUTONSW_CAM", 3)))
    ap.add_argument("--hz", type=float, default=5.0)
    a = ap.parse_args(argv)
    from autoplay import RealSource
    from recognition.localize import to_gba
    src = RealSource(a.cam)
    tel = Telemetry(mode="MANUAL")
    tel.set(system="MANUAL", goal="手で操作中（screen_relay.py が画面だけ送っている）")
    try:
        while True:
            t0 = time.monotonic()
            f = src.frame()
            if f is not None:
                g = to_gba(f)
                tel.image(g)
                tel.frame(frame=f, force=True)
            time.sleep(max(0.0, 1.0 / a.hz - (time.monotonic() - t0)))
    except KeyboardInterrupt:
        pass
    finally:
        src.close()


if __name__ == "__main__":
    main()
