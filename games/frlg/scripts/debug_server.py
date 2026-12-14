"""OBS デバッグ表示の配信サーバー（自動攻略プロセスから独立して動く）

  python scripts/debug_server.py            # http://127.0.0.1:47812/  （OBS のブラウザーソースに指定する）

- 自動攻略（runner）からの UDP（127.0.0.1:47811）を受け、WebSocket（/ws）でブラウザーへ配る。
- 既定は 127.0.0.1 にだけ開く。--lan で LAN（スマホ）からも見られる。合言葉なしは見るだけの制限モード、
  合言葉があれば停止（予約）・再開もできる。ルーターのポート開放はしない（外部には公開しない）。
- 自動攻略を何度起動し直しても、このサーバーと OBS の設定はそのまま使える。
- 受信が途絶えたら STALE（2秒）/ DISCONNECTED（10秒）として配る。最後の状態と停止理由は残すが、
  最終更新時刻と経過秒を付け、今の状態としては扱わない。最後の状態は logs/debug_last.json にも残す（再起動後も表示）。
- 手持ち・努力値・ボールは記録ファイル（party.json / ev_tally.json）を 1 秒ごとに読む（自動攻略に手を入れずに済む）。
- 自動攻略から GBA 画面が 2 秒来ないときは、OBS WebSocket のスクリーンショット（GetSourceScreenshot。読むだけ）で
  映像キャプチャを取り、GBA 画面を切り出して配る（既定 5 回/秒、見ているブラウザーがあるときだけ）。
  仮想カメラも COM4 も開かないので、実機を動かすプロセスの邪魔をしない。--obs-hz 0 で止める。
"""
import argparse
import asyncio
import json
import sys
import time
from collections import deque
from pathlib import Path

from aiohttp import web, WSMsgType

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from common.paths import DATA, LOGS, TEMPLATES  # noqa: E402

UI_DIR = ROOT / "debug_ui"
LAST_PATH = LOGS / "debug_last.json"
PARTY = DATA / "story_replay" / "party.json"
TALLY = DATA / "story_replay" / "ev_tally.json"
STREAM = LOGS / "ocr_stream.jsonl"
STALE_S, DISCONNECTED_S = 2.0, 10.0


class Hub:
    def __init__(self):
        self.clients = set()
        self.img_clients = set()     # 映像を送り込むクライアント（want_img）
        self.img_busy = set()        # 画像を送っている途中のクライアント
        self.frame = None            # 最後の frame（gba_jpeg は別に持つ）
        self.gba_jpeg = None
        self.gba_t = 0.0
        self.img_src = None          # いまの GBA 画面の出どころ: "runner"（自動攻略）/ "obs"（OBS のスクリーンショット）
        self.runner_img_t = 0.0      # 自動攻略から最後に画像が来た時刻
        self.img_wanted_t = 0.0      # /gba.jpg を最後に取りに来た時刻（映像を見ている人がいるか）
        self.battle = {}             # 段階（move / stay / switch）ごとの最後の判断
        self.stopped = None
        self.logs = deque(maxlen=200)
        self.inputs = deque(maxlen=200)
        self.last_rx = 0.0
        self.rx = 0
        self.records = {}
        self.ocr = deque(maxlen=20)
        self._ocr_pos = 0
        self.ocr_state = None        # 文の見張りのいまの状態（表示途中の文・文字ごとの候補・確定の根拠）
        self.obs = None              # OBS の接続の状態（obs_poll。読むだけ）
        self.load_last()

    # ---------- 受信 ----------
    def on_udp(self, data):
        try:
            m = json.loads(data.decode("utf-8"))
        except ValueError:
            return
        self.last_rx = time.time()
        self.rx += 1
        t = m.get("type")
        if t == "frame":
            jpg = m.pop("gba_jpeg", None)
            if jpg:
                self.gba_jpeg, self.gba_t = jpg, m.get("t", time.time())
                self.runner_img_t, self.img_src = time.time(), "runner"
            self.frame = m
            if self.stopped and m.get("state", {}).get("system") != "STOPPED":
                self.stopped = None      # 起動し直した
            self.broadcast({"type": "frame", "frame": m, "has_image": bool(jpg)})
        elif t == "image":
            jpg = m.get("gba_jpeg")
            if jpg:
                self.gba_jpeg, self.gba_t = jpg, m.get("t", time.time())
                self.runner_img_t, self.img_src = time.time(), "runner"
                self.push_image()
        elif t == "log":
            if self.logs and self.logs[-1]["text"] == m["text"] and self.logs[-1]["cat"] == m["cat"]:
                self.logs[-1]["count"] = self.logs[-1].get("count", 1) + 1     # 同じログは集約
                self.logs[-1]["t"] = m["t"]
                m = self.logs[-1]
            else:
                self.logs.append(m)
            self.broadcast({"type": "log", "log": m})
        elif t == "input":
            self.inputs.append(m)
            self.broadcast({"type": "input", "input": m})
        elif t == "battle":
            if not isinstance(self.battle, dict) or "phase" in self.battle:
                self.battle = {}
            self.battle[m.get("phase", "move")] = m
            self.broadcast({"type": "battle", "battle": m})
        elif t == "ocr_state":
            self.ocr_state = m
            self.broadcast({"type": "ocr_state", "ocr_state": m})
        elif t == "stopped":
            self.stopped = m
            self.broadcast({"type": "stopped", "stopped": m})
            self.save_last()

    # ---------- 配信 ----------
    def broadcast(self, msg):
        if not self.clients:
            return
        s = json.dumps(msg, ensure_ascii=False, default=str)
        for ws in list(self.clients):
            if ws.closed:
                self.clients.discard(ws)
                continue
            # 送信待ちで受信を止めない（遅いクライアントの分は捨てる）
            asyncio.ensure_future(_safe_send(ws, s))

    def push_image(self):
        """映像を求めたクライアント（ブラウザーで見ているとき・詳細表示）へ、JPEG をそのまま送る（取りに来るのを待たない）"""
        if not self.img_clients:
            return
        import base64
        b = base64.b64decode(self.gba_jpeg)
        for ws in list(self.img_clients):
            if ws.closed:
                self.img_clients.discard(ws)
                continue
            if ws in self.img_busy:
                continue               # 前の画像をまだ送っている（遅い回線）。この1枚は飛ばす
            self.img_busy.add(ws)
            asyncio.ensure_future(_safe_send_bytes(ws, b, self.img_busy))

    def link(self):
        age = time.time() - self.last_rx if self.last_rx else None
        if age is None:
            return "NO_DATA", None
        if age > DISCONNECTED_S:
            return "DISCONNECTED", age
        if age > STALE_S:
            return "STALE", age
        return "LIVE", age

    def status(self):
        link, age = self.link()
        return {"type": "status", "t": time.time(), "link": link, "age": age, "rx": self.rx,
                "last_rx": self.last_rx, "stopped": self.stopped, "records": self.records,
                "ocr": list(self.ocr), "clients": len(self.clients), "obs": self.obs,
                "img_src": self.img_src, "img_t": self.gba_t or None}

    def snapshot(self):
        return {"type": "snapshot", "frame": self.frame, "battle": self.battle, "logs": list(self.logs)[-30:],
                "ocr_state": self.ocr_state,
                "inputs": list(self.inputs)[-30:], **{k: v for k, v in self.status().items() if k != "type"}}

    # ---------- 記録ファイル ----------
    def read_records(self):
        rec = {}
        for k, p in (("party", PARTY), ("tally", TALLY)):
            try:
                rec[k] = json.loads(p.read_text(encoding="utf-8"))
                rec[k + "_mtime"] = p.stat().st_mtime
            except (OSError, ValueError):
                rec[k] = None
        if rec.get("tally"):
            rec["tally"] = {k: v for k, v in rec["tally"].items() if k in ("mon", "ev", "balls", "target")}
        try:
            from state import progress           # ストーリーの進み具合（記録ファイルから。30 秒か記録が変わるまで使い回す）
            rec["progress"] = progress.compute()
        except Exception as e:                   # 表示のための計算なので、失敗しても止めない
            rec["progress"] = {"error": repr(e)}
        self.records = rec
        self.read_ocr()

    def read_ocr(self):
        """自動攻略が書く文の記録（ocr_stream.jsonl）の末尾を読む（自動攻略側の処理を増やさない）"""
        try:
            size = STREAM.stat().st_size
            if size < self._ocr_pos:
                self._ocr_pos = 0
            if self._ocr_pos == 0:
                self._ocr_pos = max(0, size - 8000)
            with open(STREAM, "rb") as f:
                f.seek(self._ocr_pos)
                chunk = f.read()
            self._ocr_pos += len(chunk)
            for line in chunk.decode("utf-8", "ignore").splitlines():
                try:
                    self.ocr.append(json.loads(line))
                except ValueError:
                    pass
        except OSError:
            pass

    def save_last(self):
        try:
            LAST_PATH.write_text(json.dumps({"frame": self.frame, "battle": self.battle, "stopped": self.stopped,
                                             "logs": list(self.logs)[-30:], "last_rx": self.last_rx},
                                            ensure_ascii=False, default=str), encoding="utf-8")
        except OSError:
            pass

    def load_last(self):
        try:
            d = json.loads(LAST_PATH.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        self.frame, self.battle, self.stopped = d.get("frame"), d.get("battle"), d.get("stopped")
        self.logs.extend(d.get("logs") or [])
        self.last_rx = d.get("last_rx") or 0.0


async def _safe_send_bytes(ws, b, busy):
    try:
        await asyncio.wait_for(ws.send_bytes(b), timeout=1.0)
    except Exception:
        pass
    finally:
        busy.discard(ws)


async def _safe_send(ws, s):
    try:
        await asyncio.wait_for(ws.send_str(s), timeout=0.5)
    except Exception:
        pass


class UDP(asyncio.DatagramProtocol):
    def __init__(self, hub):
        self.hub = hub

    def datagram_received(self, data, addr):
        if addr[0] == "127.0.0.1":
            self.hub.on_udp(data)


async def ticker(hub):
    n = 0
    while True:
        await asyncio.sleep(0.5)
        n += 1
        if n % 2 == 0:
            hub.read_records()
        if n % 10 == 0 and hub.frame is not None:
            hub.save_last()
        hub.broadcast(hub.status())


OBS_POLL_S = 15.0


async def obs_poll(hub):
    """OBS（obs-websocket v5）に 15 秒ごとにつなぎ、状態を読むだけ（シーン・ソース・設定は変えない）。
    パスワードは OBS の設定ファイルから読み、表示にも記録にも出さない"""
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    while True:
        t0 = time.time()
        info = {"t": t0, "ok": False}
        obs = None
        try:
            from obs_setup import OBS, BROWSER
            obs = await asyncio.wait_for(OBS.connect(), 5.0)
            v = await asyncio.wait_for(obs.req("GetVersion"), 3.0)
            info.update(ok=True, version=v.get("obsVersion"), ws_version=v.get("obsWebSocketVersion"))
            sc = await asyncio.wait_for(obs.req("GetCurrentProgramScene"), 3.0)
            info["scene"] = sc.get("currentProgramSceneName") or sc.get("sceneName")
            for key, rtype in (("virtualcam", "GetVirtualCamStatus"), ("stream", "GetStreamStatus"),
                               ("record", "GetRecordStatus")):
                try:
                    info[key] = bool((await asyncio.wait_for(obs.req(rtype), 3.0)).get("outputActive"))
                except Exception:
                    info[key] = None
            try:
                lst = (await asyncio.wait_for(obs.req("GetInputList", {"inputKind": "browser_source"}), 3.0)).get("inputs", [])
                info["browser_source"] = any(i.get("inputName") == BROWSER for i in lst)
            except Exception:
                info["browser_source"] = None
            info["rtt_ms"] = round((time.time() - t0) * 1000, 1)
        except Exception as e:
            # 例外の文にパスワードは入らない（接続先・要求の名前だけ）。念のため短くする
            info["error"] = type(e).__name__ + (f": {str(e)[:80]}" if not isinstance(e, asyncio.TimeoutError) else "（応答なし）")
        finally:
            if obs is not None:
                try:
                    await obs.ws.close()
                except Exception:
                    pass
        hub.obs = info
        await asyncio.sleep(OBS_POLL_S)


RUNNER_FRESH_S = 2.0        # 自動攻略の画像がこれより新しければ、OBS からは取らない


async def obs_feed(hub, hz, source=None):
    """自動攻略から画像が来ていない間、OBS の映像キャプチャを OBS WebSocket のスクリーンショットで取り、
    GBA 画面（240x160）を切り出して配る。OBS のシーン・ソース・設定は変えない（GetSourceScreenshot は読むだけ）。
    仮想カメラ・COM4 には触らないので、実機を動かすプロセスがカメラを開くのを邪魔しない。"""
    import base64
    import cv2
    import numpy as np
    from recognition.localize import to_gba
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from obs_setup import OBS

    def convert(data):
        raw = base64.b64decode(data.split(",", 1)[-1])
        im = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)
        if im is None:
            return None
        ok, enc = cv2.imencode(".jpg", to_gba(im), [cv2.IMWRITE_JPEG_QUALITY, 90])
        return base64.b64encode(enc.tobytes()).decode() if ok else None

    loop = asyncio.get_running_loop()
    period = 1.0 / hz
    obs, src, idle_since, fails = None, source, None, 0
    while True:
        t0 = time.monotonic()
        now = time.time()
        wanted = bool(hub.img_clients) or now - hub.img_wanted_t < 5.0
        runner_fresh = now - hub.runner_img_t < RUNNER_FRESH_S
        if not wanted or runner_fresh:
            # 見ている人がいない・自動攻略が送っている。しばらく使わなければ接続も閉じる
            idle_since = idle_since or now
            if obs is not None and now - idle_since > 30.0:
                try:
                    await obs.ws.close()
                except Exception:
                    pass
                obs = None
            await asyncio.sleep(0.25)
            continue
        idle_since = None
        try:
            if obs is None:
                obs = await asyncio.wait_for(OBS.connect(), 5.0)
            if not src:
                lst = (await asyncio.wait_for(obs.req("GetInputList", {"inputKind": "dshow_input"}), 3.0)).get("inputs", [])
                if not lst:
                    raise RuntimeError("OBS に映像キャプチャデバイス（dshow_input）が無い")
                src = lst[0]["inputName"]
            r = await asyncio.wait_for(obs.req("GetSourceScreenshot", {
                "sourceName": src, "imageFormat": "jpg", "imageWidth": 960, "imageHeight": 540,
                "imageCompressionQuality": 90}), 3.0)
            jpg = await loop.run_in_executor(None, convert, r.get("imageData", ""))
            if jpg and time.time() - hub.runner_img_t >= RUNNER_FRESH_S:
                hub.gba_jpeg, hub.gba_t, hub.img_src = jpg, time.time(), "obs"
                hub.push_image()
            fails = 0
        except Exception as e:
            fails += 1
            if fails in (1, 10) or fails % 100 == 0:
                msg = type(e).__name__ if isinstance(e, asyncio.TimeoutError) else f"{type(e).__name__}: {str(e)[:120]}"
                print(f"OBS の映像を取れない（{fails} 回目）: {msg}", flush=True)
            if obs is not None:
                try:
                    await obs.ws.close()
                except Exception:
                    pass
            obs, src = None, source
            await asyncio.sleep(min(10.0, 1.0 * fails))
            continue
        await asyncio.sleep(max(0.0, period - (time.monotonic() - t0)))


TOKEN_PATH = DATA / "debug_ui_token.txt"      # data/ は公開リポジトリに入らない
LOOPBACK = ("127.0.0.1", "::1")
AUTH = web.RequestKey("auth", bool)          # この接続は合言葉を確かめたか（この PC は常に真）


def load_token():
    """ほかの機器（スマホ・別の PC）から見るときの合言葉。初回に作って保存する"""
    import secrets
    try:
        t = TOKEN_PATH.read_text(encoding="utf-8").strip()
        if len(t) >= 16:
            return t
    except OSError:
        pass
    t = secrets.token_urlsafe(18)
    TOKEN_PATH.parent.mkdir(parents=True, exist_ok=True)
    TOKEN_PATH.write_text(t, encoding="utf-8")
    return t


def is_local(request):
    return request.remote in LOOPBACK


def make_guard(token):
    """この PC（127.0.0.1）以外からの見え方を決める（2026-12-07 ユーザーの指示「合言葉がなくても見られるように。無いときは制限モード」）。

    - 合言葉が無い: 制限モード。表示（映像・手持ち・ログなど）は見られるが、停止（予約）・取り消し・再開はできない
    - 合言葉がある: 停止（予約）・取り消し・再開もできる。合言葉は ?k=合言葉 で開くか、画面の入力欄から入れる（Cookie を渡し、以後は Cookie で通す）
    - この PC（127.0.0.1）からは、合言葉なしで全部できる
    ボタン入力の口は無い。操作も /api/control の3つだけ（このページからの送信だけ受け付ける）"""
    import secrets
    from urllib.parse import urlencode

    @web.middleware
    async def guard(request, handler):
        if is_local(request):
            request[AUTH] = True
            return await handler(request)
        k = request.query.get("k", "")
        if k and secrets.compare_digest(k, token):
            q = {a: b for a, b in request.query.items() if a != "k"}
            resp = web.HTTPFound(request.path + ("?" + urlencode(q) if q else ""))
            resp.set_cookie("frlg_k", token, max_age=30 * 86400, httponly=True, samesite="Strict")
            raise resp
        request[AUTH] = secrets.compare_digest(request.cookies.get("frlg_k", ""), token)
        if request.path == "/ws":
            # 別のサイトのページから WebSocket をつながせない
            origin = request.headers.get("Origin", "")
            if origin and origin.split("://", 1)[-1] != request.host:
                return web.Response(status=403, text="origin")
        if request.method != "GET" and request.path.startswith("/api/control") and not request[AUTH]:
            return web.json_response({"ok": False, "msg": "制限モード（合言葉が要る）なので操作できない"}, status=403)
        return await handler(request)
    return guard


def make_app(hub, token=None):
    app = web.Application(middlewares=[make_guard(token)] if token else [])

    async def index(_):
        return web.FileResponse(UI_DIR / "index.html", headers={"Cache-Control": "no-store"})

    async def ws_handler(request):
        ws = web.WebSocketResponse(heartbeat=10)
        await ws.prepare(request)
        hub.clients.add(ws)
        await ws.send_str(json.dumps(hub.snapshot(), ensure_ascii=False, default=str))
        async for msg in ws:
            if msg.type == WSMsgType.ERROR:
                break
            if msg.type == WSMsgType.TEXT:
                # ブラウザーからは「映像が要るか」だけを受け取る（入力などは受け付けない）
                try:
                    want = json.loads(msg.data).get("want_img")
                except (ValueError, AttributeError):
                    continue
                if want:
                    hub.img_clients.add(ws)
                else:
                    hub.img_clients.discard(ws)
        hub.clients.discard(ws)
        hub.img_clients.discard(ws)
        return ws

    async def gba(_):
        import base64
        hub.img_wanted_t = time.time()
        if not hub.gba_jpeg:
            raise web.HTTPNotFound()
        return web.Response(body=base64.b64decode(hub.gba_jpeg), content_type="image/jpeg",
                            headers={"Cache-Control": "no-store", "X-Image-Time": str(hub.gba_t)})

    async def map_png(request):
        mid = request.match_info["mid"]
        if not mid.startswith("MAP_") or not mid.replace("_", "").isalnum():
            raise web.HTTPNotFound()
        p = TEMPLATES / f"{mid}.png"
        if not p.exists():
            raise web.HTTPNotFound()
        return web.FileResponse(p)

    async def ui_tmpl(request):
        name = request.match_info["name"]
        if "/" in name or "\\" in name or ".." in name:
            raise web.HTTPNotFound()
        p = TEMPLATES / "ui" / name
        if not p.exists():
            raise web.HTTPNotFound()
        return web.FileResponse(p)

    async def stops(_):
        d = LOGS / "stops"
        items = sorted([p.name for p in d.iterdir() if p.is_dir()], reverse=True)[:20] if d.exists() else []
        return web.json_response(items)

    async def stop_file(request):
        name, f = request.match_info["name"], request.match_info["file"]
        if any(x in name + f for x in ("..", "\\")):
            raise web.HTTPNotFound()
        p = LOGS / "stops" / name / f
        if not p.exists():
            raise web.HTTPNotFound()
        return web.FileResponse(p)

    async def map_meta(request):
        mid = request.match_info["mid"]
        try:
            from navigation.world import World
            if not hasattr(app, "_world"):
                app._world = World()
            m = app._world.maps[mid]
            def xy(o):
                if isinstance(o, dict):
                    return [o.get("x"), o.get("y")]
                return [getattr(o, "x", None), getattr(o, "y", None)]
            npcs, heal = [], []
            for n_ in (m.npcs or []):
                if not isinstance(n_, dict) or n_.get("x") is None:
                    continue
                gfx = str(n_.get("graphics_id") or "")
                if "ITEM_BALL" in gfx:
                    continue                      # 落ちている道具は items で出す
                kind = "trainer" if (n_.get("trainer_type") not in (None, "TRAINER_TYPE_NONE", "0")) else "npc"
                npcs.append({"x": n_["x"], "y": n_["y"], "kind": kind,
                             "gfx": gfx.replace("OBJ_EVENT_GFX_", ""), "script": n_.get("script")})
                if gfx.endswith("_NURSE"):
                    heal.append({"x": n_["x"], "y": n_["y"], "kind": "nurse"})
            items = []
            try:
                from navigation.items import pickups, load_collected
                got = load_collected()
                for it in pickups(mid):
                    items.append({"x": it["target"][0], "y": it["target"][1], "kind": it["kind"], "item": it["item"],
                                  "got": it["key"] in got})
            except Exception:
                pass
            try:
                if not hasattr(app, "_heal"):
                    from navigation.fly import _heal_locations   # pokefirered の heal_locations.json（そらをとぶの着地点）
                    app._heal = list(_heal_locations().values())
                for h_ in app._heal:
                    if h_.get("map") == mid:
                        heal.append({"x": h_.get("x"), "y": h_.get("y"), "kind": "heal_location"})
            except Exception:
                pass
            return web.json_response({"map": mid, "width": m.width, "height": m.height,
                                      "warps": [list(k) for k in (m.warps or {})] if isinstance(m.warps, dict)
                                      else [xy(w_) for w_ in (m.warps or [])],
                                      "npcs": npcs, "items": items, "heal": heal})
        except Exception as e:
            return web.json_response({"map": mid, "error": repr(e)})

    async def templates(_):
        try:
            return web.json_response(json.loads((TEMPLATES / "ui" / "templates.json").read_text(encoding="utf-8")))
        except (OSError, ValueError):
            return web.json_response({})

    async def names_(_):
        """種類・技の日本語名と最大PP（表示用。PA の Resources と pokefirered の技データから）"""
        if not hasattr(app, "_names"):
            try:
                from recognition.names import jp_of_species, moves_by_jp
                from battle.data import moves
                mv = {}
                for jp, mid in moves_by_jp().items():
                    mv.setdefault(mid, jp)
                from battle.data import evolutions, species
                app._names = {"species": jp_of_species(), "moves": mv,
                              "pp": {k: v.get("pp") for k, v in moves().items()},
                              "base_hp": {k: v["base"]["HP"] for k, v in species().items()},
                              "catch_rate": {k: v.get("catch") for k, v in species().items()},
                              "evo_level": {k: v for k, ev in evolutions().items()
                                            for m, v, _ in ev if m == "EVO_LEVEL" and isinstance(v, int)}}
            except Exception as e:
                app._names = {"species": {}, "moves": {}, "pp": {}, "error": repr(e)}
        return web.json_response(app._names)

    async def ui_party(req):
        """手持ち画面の背景（ゲームの画像から描く。ファイルには保存しない）"""
        from telemetry.game_ui import party_png
        st = "".join(c for c in req.query.get("s", "nnnnnn") if c in "nsfe")[:6].ljust(6, "e")
        return web.Response(body=party_png(st), content_type="image/png",
                            headers={"Cache-Control": "max-age=3600"})

    async def ui_icon(req):
        from telemetry.game_ui import icon_png
        sp = req.match_info["species"]
        b = icon_png(sp) if sp.startswith("SPECIES_") and sp[8:].replace("_", "").isalnum() else None
        if b is None:
            raise web.HTTPNotFound()
        return web.Response(body=b, content_type="image/png", headers={"Cache-Control": "max-age=3600"})

    async def ui_colors(_):
        from telemetry.game_ui import colors
        return web.json_response(colors())

    # ---------- 停止・再開のボタン（2026-12-06 ユーザーの指示。操作はこの2つだけ。ボタン入力の口は作らない） ----------
    if str(ROOT / "scripts") not in sys.path:
        sys.path.append(str(ROOT / "scripts"))      # 後ろに足す（scripts の同名ファイルが src のパッケージを隠さないように）
    import run_control

    def same_page(request):
        """このページから送ったものだけ受け付ける（ほかのサイトのページから送らせない。この PC からでも確かめる）"""
        origin = request.headers.get("Origin", "")
        return request.headers.get("X-FRLG") == "1" and origin and origin.split("://", 1)[-1] == request.host

    async def control_status(_):
        st = await asyncio.get_running_loop().run_in_executor(None, run_control.status)
        return web.json_response(st, dumps=lambda o: json.dumps(o, ensure_ascii=False, default=str))

    async def control_post(request):
        if not same_page(request):
            return web.json_response({"ok": False, "msg": "このページからの操作ではない"}, status=403)
        act = request.match_info["act"]
        loop = asyncio.get_running_loop()
        if act == "stop":
            try:
                reason = (await request.json()).get("reason") or ""
            except Exception:
                reason = ""
            run_control.request_stop(("ブラウザーの停止ボタン " + reason).strip())
            ok, msg = True, "停止を予約した（フィールドで戦闘外になったら止まる）"
        elif act == "cancel":
            run_control.cancel_stop()
            ok, msg = True, "停止の予約を取り消した"
        elif act == "resume":
            ok, msg = await loop.run_in_executor(None, run_control.resume)
        else:
            raise web.HTTPNotFound()
        hub.broadcast({"type": "log", "log": {"t": time.time(), "cat": "system", "text": f"[ブラウザー] {msg}"}})
        return web.json_response({"ok": ok, "msg": msg})

    # ---------- 合言葉の入力（制限モードから抜ける）。間違いが続いたら、しばらく受け付けない ----------
    fails = {}

    async def auth_status(request):
        return web.json_response({"auth": bool(request.get(AUTH, True)), "local": is_local(request),
                                  "need_key": token is not None})

    async def login(request):
        import secrets
        if token is None:
            return web.json_response({"ok": True, "msg": "合言葉は要らない（この PC だけで開いている）"})
        if not same_page(request):
            return web.json_response({"ok": False, "msg": "このページからの送信ではない"}, status=403)
        ip, now = request.remote or "?", time.time()
        n, t0 = fails.get(ip, (0, now))
        if now - t0 > 300:
            n, t0 = 0, now
        if n >= 5:
            return web.json_response({"ok": False, "msg": "間違いが続いたので、5分ほど受け付けない"}, status=429)
        try:
            k = str((await request.json()).get("k") or "").strip()
        except Exception:
            k = ""
        if not k or not secrets.compare_digest(k, token):
            fails[ip] = (n + 1, t0)
            return web.json_response({"ok": False, "msg": "合言葉が違う"}, status=403)
        fails.pop(ip, None)
        resp = web.json_response({"ok": True, "msg": "合言葉を確かめた（この機器では 30 日間、操作もできる）"})
        resp.set_cookie("frlg_k", token, max_age=30 * 86400, httponly=True, samesite="Strict")
        return resp

    async def logout(request):
        if not same_page(request):
            return web.json_response({"ok": False, "msg": "このページからの送信ではない"}, status=403)
        resp = web.json_response({"ok": True, "msg": "この機器の合言葉を消した（制限モードに戻った）"})
        resp.del_cookie("frlg_k")
        return resp

    app.router.add_get("/api/auth", auth_status)
    app.router.add_post("/api/login", login)
    app.router.add_post("/api/logout", logout)
    app.router.add_get("/api/control", control_status)
    app.router.add_post("/api/control/{act}", control_post)
    app.router.add_get("/api/names", names_)
    app.router.add_get("/ui/party.png", ui_party)
    app.router.add_get("/ui/icon/{species}.png", ui_icon)
    app.router.add_get("/api/ui_colors", ui_colors)
    app.router.add_get("/api/templates", templates)
    app.router.add_get("/", index)
    app.router.add_get("/ws", ws_handler)
    app.router.add_get("/gba.jpg", gba)
    app.router.add_get("/map/{mid}.png", map_png)
    app.router.add_get("/mapmeta/{mid}", map_meta)
    app.router.add_get("/tmpl/{name}", ui_tmpl)
    app.router.add_get("/api/stops", stops)
    app.router.add_get("/stops/{name}/{file}", stop_file)
    app.router.add_static("/static/", UI_DIR)

    async def no_stale_static(request, response):
        # 画面の CSS・JS を直したら、スマホでもすぐ新しいものを読むように（毎回確かめる。変わっていなければ 304）
        if request.path.startswith("/static/"):
            response.headers["Cache-Control"] = "no-cache"
    app.on_response_prepare.append(no_stale_static)
    return app


async def main_async(port, udp_port, lan=False, obs_hz=5.0, obs_source=None):
    hub = Hub()
    loop = asyncio.get_running_loop()
    await loop.create_datagram_endpoint(lambda: UDP(hub), local_addr=("127.0.0.1", udp_port))
    token = load_token() if lan else None
    runner = web.AppRunner(make_app(hub, token), access_log=None)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0" if lan else "127.0.0.1", port).start()
    print(f"デバッグ表示: http://127.0.0.1:{port}/  （UDP 127.0.0.1:{udp_port} で受信）", flush=True)
    if lan:
        print(f"ほかの機器から: http://<この PC の IP>:{port}/ （合言葉なしは見るだけの制限モード。"
              f"操作もするなら ?k=合言葉 か画面の入力欄で。合言葉は {TOKEN_PATH}）", flush=True)
    asyncio.ensure_future(obs_poll(hub))
    if obs_hz > 0:
        asyncio.ensure_future(obs_feed(hub, obs_hz, obs_source))
        print(f"自動攻略から画像が来ない間は、OBS のスクリーンショットから GBA 画面を配る（{obs_hz:g} 回/秒）", flush=True)
    await ticker(hub)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=47812)
    ap.add_argument("--udp", type=int, default=47811)
    ap.add_argument("--lan", action="store_true",
                    help="スマホ・別の PC からも見られるようにする（0.0.0.0 で待つ。この PC 以外は合言葉が要る）")
    ap.add_argument("--obs-hz", type=float, default=5.0,
                    help="自動攻略から画像が来ない間、OBS のスクリーンショットで画面を取る回数/秒（0 で取らない）")
    ap.add_argument("--obs-source", default=None, help="OBS の映像キャプチャの名前（既定: 最初の dshow_input）")
    a = ap.parse_args()
    try:
        asyncio.run(main_async(a.port, a.udp, a.lan, a.obs_hz, a.obs_source))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
