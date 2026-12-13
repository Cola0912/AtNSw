"""OBS の録画を操る（obs-websocket v5）

  python scripts/obs_record.py status            # 番組のシーン・録画の置き場・音の入力・録画中か
  python scripts/obs_record.py start [--scene NSW2]
  python scripts/obs_record.py stop              # 止めて、できたファイルの場所を出す

番組出力のシーンは --scene を渡したときだけ切り替える（録画は番組出力を撮る）。
"""
import argparse
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from obs_setup import OBS  # noqa: E402


async def status(obs):
    sl = await obs.req("GetSceneList")
    print(f"番組のシーン: {sl['currentProgramSceneName']}")
    items = (await obs.req("GetSceneItemList", {"sceneName": sl['currentProgramSceneName']}))["sceneItems"]
    print("  中身: " + ", ".join(f"{i['sourceName']}({i.get('inputKind') or i['sourceType']}, {'見える' if i['sceneItemEnabled'] else '隠す'})" for i in items))
    print(f"録画の置き場: {(await obs.req('GetRecordDirectory'))['recordDirectory']}")
    for i in (await obs.req("GetInputList"))["inputs"]:
        try:
            m = (await obs.req("GetInputMute", {"inputName": i['inputName']}))['inputMuted']
            v = (await obs.req("GetInputVolume", {"inputName": i['inputName']}))['inputVolumeDb']
            print(f"  入力 {i['inputName']}（{i['inputKind']}）音: {'消音' if m else f'{v:.1f} dB'}")
        except RuntimeError:
            print(f"  入力 {i['inputName']}（{i['inputKind']}）音なし")
    r = await obs.req("GetRecordStatus")
    print(f"録画: {'中 ' + r['outputTimecode'] if r['outputActive'] else '止まっている'}")


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('cmd', choices=['status', 'start', 'stop'])
    ap.add_argument('--scene')
    a = ap.parse_args()
    obs = await OBS.connect()
    if a.cmd == 'status':
        await status(obs)
    elif a.cmd == 'start':
        if a.scene:
            await obs.req("SetCurrentProgramScene", {"sceneName": a.scene})
        await obs.req("StartRecord")
        print("録画を始めた", flush=True)
    else:
        r = await obs.req("StopRecord")
        print(f"録画を止めた: {r.get('outputPath')}", flush=True)
    await obs.ws.close()


if __name__ == '__main__':
    asyncio.run(main())
