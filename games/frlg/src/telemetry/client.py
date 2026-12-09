"""デバッグ表示へのテレメトリー送信（自動攻略プロセス側）

- 127.0.0.1 の UDP に JSON を投げるだけ。受け手（scripts/debug_server.py）がいなくても、送信に失敗しても、
  自動攻略は止まらず遅れない（ノンブロッキング、例外は握りつぶす）。OBS の再設定も要らない。
- 状態（frame）は 10Hz まで間引く。ログ・入力・停止は毎回送る。
- 画像は送らない。ただし 2Hz まで GBA 画像（240x160）を JPEG で添える（詳細表示の切り出し・前処理の表示用。数 KB）。
- 直近 30 秒の入力・最近の認識結果は手元にも持ち、停止時の保存（telemetry.dump）に使う。

座標系（coordinate_space）:
- "capture": 撮影画像の画素（いまは 1920x1080）
- "gba":     GBA 画面の画素（240x160）。capture への変換は geometry() の gba_rect を使う（localize.to_gba と同じ式）
- "tile":    マップのマス
"""
import base64
import json
import socket
import time
from collections import deque

PORT = 47811
STATE_HZ = 10.0
IMAGE_HZ = 5.0                 # 認識のついでに送る画像（下の画像専用スレッドが動いていなければ）
PUMP_HZ = 15.0                 # 画像専用スレッド（start_image_pump）で送る画像
MAX_DGRAM = 60000


def geometry(frame_shape):
    """撮影画像の大きさから、実際の認識で使う GBA 画面の位置を出す（localize.to_gba と同じ）"""
    from recognition.localize import gba_rect, GBA_W, GBA_H
    h, w = frame_shape[:2]
    x, y, rw, rh = gba_rect(w)
    return {"capture_w": w, "capture_h": h, "gba_rect": [x, y, rw, rh], "gba_w": GBA_W, "gba_h": GBA_H,
            "scale_x": rw / GBA_W, "scale_y": rh / GBA_H}


def det(label, box, space="gba", score=None, threshold=None, source="", status="info", **extra):
    """1つの検出・認識対象。box = [x0, y0, x1, y1]（space の座標）。status: ok / fail / low / info / unknown / unimplemented"""
    d = {"label": label, "box": [round(float(v), 1) for v in box], "space": space, "score": score,
         "threshold": threshold, "source": source, "status": status, "t": time.time()}
    d.update(extra)
    return d


class Telemetry:
    def __init__(self, port=PORT, mode="REAL", enabled=True):
        self.addr = ("127.0.0.1", port)
        self.mode = mode
        self.enabled = enabled
        self.sock = None
        if enabled:
            try:
                self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                self.sock.setblocking(False)
            except OSError:
                self.sock = None
        self.frame_id = 0
        self._last_state = 0.0
        self._last_image = 0.0
        self.inputs = deque(maxlen=2000)          # (時刻, ボタン, ms, 種類) 直近 30 秒を停止時に保存する
        self.recent = deque(maxlen=30)            # 最近の frame メッセージ（停止時に保存）
        self.logs = deque(maxlen=200)
        self.battles = deque(maxlen=12)           # 最近の戦闘の判断（停止時に保存）
        self.state = {"system": "RUNNING", "mode": mode}   # 送る状態のうち、たまにしか変わらないもの
        self.last_frame = None                    # 最後の撮影画像（停止時の保存用。コピーはしない）
        self.last_gba = None
        self.sent = 0
        self.dropped = 0
        self.pump = None                          # 画像専用スレッド
        self.send_ms = 0.0
        self.grab = None                          # 最新の GBA 画面を返す関数（入力遅延の計測に使う）
        self.latency = deque(maxlen=30)           # 入力遅延の実測（ms）
        self._probing = False

    # ---------- 送信 ----------
    def _send(self, msg):
        if self.sock is None:
            return
        t0 = time.perf_counter()
        try:
            b = json.dumps(msg, ensure_ascii=False, default=_jsonable).encode("utf-8")
            if len(b) > MAX_DGRAM:
                msg.pop("gba_jpeg", None)
                b = json.dumps(msg, ensure_ascii=False, default=_jsonable).encode("utf-8")
            if len(b) > MAX_DGRAM:
                self.dropped += 1
                return
            self.sock.sendto(b, self.addr)
            self.sent += 1
        except (OSError, ValueError, TypeError):
            self.dropped += 1
        finally:
            self.send_ms = (time.perf_counter() - t0) * 1000

    def set(self, **kw):
        """たまにしか変わらない状態（目的・段階・方針など）。次の frame で送る"""
        self.state.update(kw)

    def frame(self, frame=None, gba=None, force=False, **data):
        """認識1回分。10Hz を超える分は送らない（停止時の保存用には残す）"""
        self.frame_id += 1
        now = time.time()
        if frame is not None:
            self.last_frame = frame
        if gba is not None:
            self.last_gba = gba
        msg = {"type": "frame", "frame_id": self.frame_id, "t": now, **data}
        if frame is not None:
            msg["geometry"] = geometry(frame.shape)
        self.recent.append(msg)
        if not force and now - self._last_state < 1.0 / STATE_HZ:
            return
        self._last_state = now
        out = dict(msg)
        out["state"] = self.state
        if gba is not None and self.pump is None and now - self._last_image >= 1.0 / IMAGE_HZ:
            self._last_image = now
            out["gba_jpeg"] = _jpeg_b64(gba)
        out["perf"] = {"send_ms": round(self.send_ms, 3), "sent": self.sent, "dropped": self.dropped,
                       "latency": self.latency_stats()}
        self._send(out)

    def image(self, gba):
        """GBA 画面の画像だけを送る（デバッグ表示の映像用）"""
        jpg = _jpeg_b64(gba)
        if jpg:
            self._send({"type": "image", "t": time.time(), "gba_jpeg": jpg})

    def start_image_pump(self, grab, hz=PUMP_HZ):
        """認識とは別のスレッドで、grab()（最新の GBA 画面を返す）を hz 回/秒 送る。
        カメラの読み込みは Capture のスレッドが続けていて、最新の画像の写しを取るだけなので、認識の入力には触らない"""
        import threading
        if self.sock is None or self.pump is not None:
            return
        self.grab = grab
        stop = threading.Event()

        def loop():
            while not stop.is_set():
                t0 = time.monotonic()
                try:
                    g = grab()
                    if g is not None:
                        self.image(g)
                except Exception:
                    pass
                stop.wait(max(0.0, 1.0 / hz - (time.monotonic() - t0)))
        th = threading.Thread(target=loop, daemon=True, name="telemetry-image")
        self.pump = (th, stop)
        th.start()

    def stop_image_pump(self):
        if self.pump:
            self.pump[1].set()
            self.pump = None

    def log(self, text, cat=None):
        cat = cat or classify_log(text)
        rec = {"type": "log", "t": time.time(), "cat": cat, "text": str(text)}
        self.logs.append(rec)
        self._send(rec)

    def input(self, button, ms=80, kind="press", note="", delay=0, probe=False):
        """kind: press（1回押す）/ hold（移動で押し続ける）/ turn（その場で向きを変える）。
        delay: 送ってから押し始めるまでの ms（続けて歩く入力は、まとめて送ったあと順に押される）。
        probe: この入力で画面全体が動く（向きの合った歩き）ので、押してから画面が変わるまでを測る"""
        rec = {"type": "input", "t": time.time(), "button": button, "ms": ms, "kind": kind, "note": note}
        if delay:
            rec["delay"] = int(delay)
        self.inputs.append((rec["t"], button, ms, kind))
        self._send(rec)
        if probe and not delay:
            self._probe(time.monotonic())

    # ---------- 入力遅延の常時計測 ----------
    PROBE_DIFF = 30            # 画素の変化とみなす差（0〜255）
    PROBE_FRAC = 0.08          # 画面のこの割合が変わったら「動き出した」（水・花の動きは 1〜2% ほど）
    PROBE_MAX_S = 0.8

    def _probe(self, t_send):
        """別のスレッドで、送った直後の画面と比べて大きく変わるまでの時間を測る。
        測るのは「ボタンを送ってから、撮影した画面に動きが映るまで」（M5Stack・Switch・キャプチャーの遅れの合計）"""
        if self.grab is None or self._probing:
            return
        import threading
        self._probing = True

        def run():
            try:
                import numpy as np
                ref = self.grab()
                if ref is None:
                    return
                ref = ref.astype(np.int16)
                while time.monotonic() - t_send < self.PROBE_MAX_S:
                    g = self.grab()
                    if g is not None and g.shape == ref.shape:
                        frac = float((np.abs(g.astype(np.int16) - ref).max(axis=2) > self.PROBE_DIFF).mean())
                        if frac >= self.PROBE_FRAC:
                            self.latency.append(round((time.monotonic() - t_send) * 1000, 1))
                            return
                    time.sleep(0.008)
            except Exception:
                pass
            finally:
                self._probing = False
        threading.Thread(target=run, daemon=True, name="telemetry-latency").start()

    def latency_stats(self):
        v = sorted(self.latency)
        if not v:
            return None
        return {"n": len(v), "last": self.latency[-1], "median": v[len(v) // 2], "min": v[0], "max": v[-1]}

    def battle(self, **data):
        msg = {"type": "battle", "t": time.time(), **data}
        self.battles.append(msg)
        self._send(msg)

    def stopped(self, reason, dump_dir=None):
        self.state["system"] = "STOPPED"
        self.state["stop_reason"] = reason
        self._send({"type": "stopped", "t": time.time(), "reason": reason, "dump": str(dump_dir) if dump_dir else None})

    def recent_inputs(self, seconds=30.0):
        t0 = time.time() - seconds
        return [{"t": t, "button": b, "ms": ms, "kind": k} for t, b, ms, k in self.inputs if t >= t0]


class NullTelemetry(Telemetry):
    """何もしない（試験・テレメトリーを切ったとき）"""
    def __init__(self, *a, **k):
        super().__init__(enabled=False)


LOG_CATS = [
    ("SAFETY", ("安全監視", "拒否")),
    ("ERROR", ("例外", "Traceback", "エラー")),
    ("WARNING", ("止まる", "停止", "できない", "違う位置", "読めない", "分からない")),
    ("BATTLE", ("技:", "戦闘", "野生", "倒した", "入れ替え", "捕まえ", "ボール", "逃げ", "育てる", "進化")),
    ("NAVIGATION", ("位置", "経路", "歩", "回復: ", "稼ぎ", "マップ")),
    ("OCR", ("文:",)),
]


def classify_log(text):
    for cat, keys in LOG_CATS:
        if any(k in text for k in keys):
            return cat
    return "INFO"


def _jpeg_b64(img):
    import cv2
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 80])
    return base64.b64encode(buf.tobytes()).decode("ascii") if ok else None


def _jsonable(o):
    try:
        import numpy as np
        if isinstance(o, np.generic):
            return o.item()
        if isinstance(o, np.ndarray):
            return o.tolist()
    except ImportError:
        pass
    if isinstance(o, (set, tuple)):
        return list(o)
    return str(o)
