"""デバッグシーンを表示しても、画像認識の入力（仮想カメラ）が汚れないことを確かめる

  python scripts/obs_isolation_check.py

1. いまの番組出力のシーンで仮想カメラの画像を撮る
2. 番組出力を FRLG_Debug に切り替えて撮る（ブラウザーソースのパネルが入っていれば、右側・下側が大きく変わる）
3. 元のシーンに戻す
GBA 画面の外（右の黒い帯 x=1760..1900）と全体の差を比べる。ゲーム画面は動くので、帯の部分で判定する。
"""
import asyncio
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from obs_setup import OBS, SCENE  # noqa: E402
from autoplay import RealSource  # noqa: E402
from common.paths import WORK  # noqa: E402


def grab(src, n=3):
    time.sleep(1.0)
    return [src.frame() for _ in range(n)][-1]


async def main_async():
    import cv2
    src = RealSource(3)
    obs = await OBS.connect()
    try:
        cur = (await obs.req("GetSceneList"))["currentProgramSceneName"]
        a = grab(src)
        await obs.req("SetCurrentProgramScene", {"sceneName": SCENE})
        b = grab(src)
        await obs.req("SetCurrentProgramScene", {"sceneName": cur})
        c = grab(src)
    finally:
        await obs.ws.close()
        src.close()
    out = WORK / "obs_isolation"
    out.mkdir(parents=True, exist_ok=True)
    for name, img in (("before", a), ("debug_scene", b), ("after", c)):
        cv2.imwrite(str(out / f"{name}.png"), img)
    band = (slice(0, 1080), slice(1760, 1900))         # GBA 画面の右の外（デバッグ表示ならパネルが入る所）
    bottom = (slice(1045, 1080), slice(0, 1920))
    d_band = float(np.abs(a[band].astype(int) - b[band].astype(int)).mean())
    d_bottom = float(np.abs(a[bottom].astype(int) - b[bottom].astype(int)).mean())
    print(f"元のシーン: {cur}  撮影 {a.shape[1]}x{a.shape[0]}")
    print(f"右の帯の差 {d_band:.2f} / 下の帯の差 {d_bottom:.2f}（0 に近ければ、デバッグ表示は入力に混ざっていない）")
    ok = d_band < 3 and d_bottom < 3
    print("判定:", "入力は汚れていない" if ok else "入力が変わった（仮想カメラがデバッグシーンを出している）")
    print(f"画像: {out}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main_async()))
