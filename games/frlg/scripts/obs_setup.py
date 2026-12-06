"""OBS に FRLG_Debug シーンを足す（obs-websocket v5。OBS 28 以降に内蔵）

  python scripts/obs_setup.py --check     # シーン・ソース・仮想カメラの状態を見るだけ
  python scripts/obs_setup.py --apply     # FRLG_Debug が無ければ作る（既存のシーン・ソースは変えない）

- パスワードは OBS の設定ファイル（%APPDATA%/obs-studio/plugin_config/obs-websocket/config.json）から読む。表示しない。
- FRLG_Debug: 既存の映像キャプチャ（NSW2 で使っているもの）を参照で置き（装置を開き直さない）、
  その上にブラウザーソース（http://127.0.0.1:47812/）を 1920x1080 で重ねる。
- 番組出力（いま表示中のシーン）は切り替えない。仮想カメラの出力の設定は OBS の画面で行う（WebSocket では変えられない）。
"""
import argparse
import asyncio
import base64
import hashlib
import json
import os
import sys
import uuid
from pathlib import Path

import websockets

SCENE = "FRLG_Debug"
GAME_SCENE = "NSW2"
BROWSER = "FRLG_Debug_UI"
URL = "http://127.0.0.1:47812/"
GAME_W = 1280               # debug_ui の GAME_W と同じ（映像キャプチャを置く幅）


def password():
    p = Path(os.environ["APPDATA"]) / "obs-studio" / "plugin_config" / "obs-websocket" / "config.json"
    c = json.loads(p.read_text(encoding="utf-8"))
    return c.get("server_password") if c.get("auth_required") else None, c.get("server_port", 4455)


class OBS:
    def __init__(self, ws):
        self.ws = ws

    @classmethod
    async def connect(cls):
        pw, port = password()
        ws = await websockets.connect(f"ws://127.0.0.1:{port}", max_size=None)
        hello = json.loads(await ws.recv())
        ident = {"rpcVersion": 1, "eventSubscriptions": 0}
        auth = hello["d"].get("authentication")
        if auth:
            secret = base64.b64encode(hashlib.sha256((pw + auth["salt"]).encode()).digest()).decode()
            ident["authentication"] = base64.b64encode(hashlib.sha256((secret + auth["challenge"]).encode()).digest()).decode()
        await ws.send(json.dumps({"op": 1, "d": ident}))
        r = json.loads(await ws.recv())
        if r.get("op") != 2:
            raise RuntimeError(f"OBS の認証に失敗: {r}")
        return cls(ws)

    async def req(self, rtype, data=None):
        rid = str(uuid.uuid4())
        await self.ws.send(json.dumps({"op": 6, "d": {"requestType": rtype, "requestId": rid, "requestData": data or {}}}))
        while True:
            m = json.loads(await self.ws.recv())
            if m.get("op") == 7 and m["d"]["requestId"] == rid:
                st = m["d"]["requestStatus"]
                if not st["result"]:
                    raise RuntimeError(f"{rtype}: {st}")
                return m["d"].get("responseData") or {}


async def check(obs):
    v = await obs.req("GetVersion")
    print(f"OBS {v['obsVersion']} / obs-websocket {v['obsWebSocketVersion']}")
    sl = await obs.req("GetSceneList")
    print(f"番組出力のシーン: {sl['currentProgramSceneName']}")
    for s in sl["scenes"][::-1]:
        items = (await obs.req("GetSceneItemList", {"sceneName": s["sceneName"]}))["sceneItems"]
        print(f"  シーン {s['sceneName']}: " + ", ".join(f"{i['sourceName']}({i.get('inputKind') or i['sourceType']})" for i in items))
    vc = await obs.req("GetVirtualCamStatus")
    print(f"仮想カメラ: {'出力中' if vc['outputActive'] else '停止'}")
    vs = await obs.req("GetVideoSettings")
    print(f"映像: 基本 {vs['baseWidth']}x{vs['baseHeight']} / 出力 {vs['outputWidth']}x{vs['outputHeight']}")
    return sl


async def apply(obs):
    sl = await check(obs)
    names = [s["sceneName"] for s in sl["scenes"]]
    if GAME_SCENE not in names:
        raise RuntimeError(f"{GAME_SCENE} が無い")
    game_items = (await obs.req("GetSceneItemList", {"sceneName": GAME_SCENE}))["sceneItems"]
    cap = next((i for i in game_items if i.get("inputKind") == "dshow_input"), None)
    if cap is None:
        raise RuntimeError("NSW2 に映像キャプチャデバイスが無い")
    if SCENE in names:
        print(f"{SCENE} は既にある。作り直さない")
        return
    await obs.req("CreateScene", {"sceneName": SCENE})
    r = await obs.req("CreateSceneItem", {"sceneName": SCENE, "sourceName": cap["sourceName"], "sceneItemEnabled": True})
    tr = (await obs.req("GetSceneItemTransform", {"sceneName": GAME_SCENE, "sceneItemId": cap["sceneItemId"]}))["sceneItemTransform"]
    src_w = tr.get("sourceWidth") or 3840
    s = GAME_W / src_w
    await obs.req("SetSceneItemTransform", {"sceneName": SCENE, "sceneItemId": r["sceneItemId"],
                                            "sceneItemTransform": {"positionX": 0, "positionY": 0, "scaleX": s, "scaleY": s}})
    inputs = [i["inputName"] for i in (await obs.req("GetInputList"))["inputs"]]
    settings = {"url": URL, "width": 1920, "height": 1080, "fps": 30, "fps_custom": False, "reroute_audio": False,
                "shutdown": False, "restart_when_active": False}
    if BROWSER in inputs:
        await obs.req("CreateSceneItem", {"sceneName": SCENE, "sourceName": BROWSER, "sceneItemEnabled": True})
    else:
        await obs.req("CreateInput", {"sceneName": SCENE, "inputName": BROWSER, "inputKind": "browser_source",
                                      "inputSettings": settings, "sceneItemEnabled": True})
    print(f"{SCENE} を作った（映像キャプチャ {cap['sourceName']} を倍率 {s:.4f} で左上に、その上に {BROWSER}）")
    await check(obs)


async def main_async(a):
    obs = await OBS.connect()
    try:
        if a.apply:
            await apply(obs)
        else:
            await check(obs)
    finally:
        await obs.ws.close()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--apply", action="store_true")
    a = ap.parse_args()
    asyncio.run(main_async(a))


if __name__ == "__main__":
    sys.exit(main())
