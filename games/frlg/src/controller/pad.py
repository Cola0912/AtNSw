"""コントローラの入力。DRY_RUN（記録だけ・仮想ゲームへ渡す）と実機（PABotBase2）の2種類。

実機は lib/autonsw/pabb2.py（M5Stack の PABotBase2）を使う。
- 書き込んでよいポートは KNOWN_PORTS だけ（不明なポートには書き込まない）
- 実機を使うときは allow_real=True を明示する（既定は DRY_RUN）
"""
import json
import sys
import time

from pathlib import Path

from common.paths import LIB_AUTONSW as AUTONSW  # noqa: E402
KNOWN_PORTS = {"COM4"}          # PABotBase2-ESP32 を書き込んだ M5Stack（2026-12-05 に確認済み）
DIRS = ("UP", "DOWN", "LEFT", "RIGHT")


class Pad:
    def press(self, button, ms=80, release_ms=120):
        raise NotImplementedError

    def close(self):
        pass


class DryRunPad(Pad):
    """入力を記録する。game（仮想ゲーム）があればそこへ渡す"""

    def __init__(self, game=None, log_path=None):
        self.game = game
        self.log = []
        self.log_path = Path(log_path) if log_path else None

    def press(self, button, ms=80, release_ms=120):
        rec = {"t": round(time.monotonic(), 3), "button": button, "ms": ms, "release_ms": release_ms}
        self.log.append(rec)
        if self.game is not None:
            self.game.on_press(button, ms)
        if self.log_path:
            with open(self.log_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    def queue_holds(self, holds):
        """holds=[(ボタン列, ms)]。押しっぱなしで続けて入れる（仮想ゲームでは1つずつ渡す）"""
        for buttons, ms in holds:
            if self.game is not None and getattr(self.game, "mode", "field") != "field":
                break           # 戦闘などが始まった → 残りは取り消し（実機の cancel に相当）
            dirs = [b for b in buttons if b in DIRS]
            if dirs:
                if "B" in buttons and self.game is not None and hasattr(self.game, "run_hold"):
                    self.game.run_hold = True        # B を押しながら = 走る
                try:
                    self.press(dirs[0], ms=ms, release_ms=0)
                finally:
                    if self.game is not None and hasattr(self.game, "run_hold"):
                        self.game.run_hold = False

    def busy(self):
        return False

    def cancel(self):
        pass

    def close(self):
        pass


class RealPad(Pad):
    """実機。PABotBase2 の press をそのまま使う（押下 ms → 離して release_ms 待つ）"""

    def __init__(self, port="COM4", allow_real=False, log=None):
        if not allow_real:
            raise RuntimeError("実機の操作は allow_real=True を明示したときだけ行う")
        if port not in KNOWN_PORTS:
            raise RuntimeError(f"{port} は確認済みのポートではないので書き込まない（確認済み: {sorted(KNOWN_PORTS)}）")
        if str(AUTONSW) not in sys.path:
            sys.path.insert(0, str(AUTONSW))
        from pabb2 import PABotBase2
        self.d = PABotBase2(port, log=log or (lambda *a: None))
        self.d.open()
        self._ensure_keepalive()
        if not self.d.wait_connected(10):
            self.d.close()
            raise RuntimeError("PABotBase2 に接続できない")
        self.log = []

    def _ensure_keepalive(self):
        """M5Stack のスリープ防止を ALWAYS（FRLG 用の右スティックの小さな入力、60 秒ごと）にする。
        M5Stack は起動のたびに OFF に戻るので、つなぐたびに確かめる。乱数調整のロック中は触らない。
        2026-12-08: OFF のまま返事を待つ間に Switch が自動スリープし、M5Stack からは起こせなかった（ユーザーの指示で改善）"""
        try:
            from m5stack_ext import M5StackExt
            ext = M5StackExt.attach(self.d)
            if ext is None:
                return
            mode = ext.keepalive_status()["mode"]
            if mode in ("ALWAYS", "RNG_LOCK"):
                return
            ext.apply_game_profile("frlg")
            ext.set_keepalive_mode("ALWAYS", user_explicit=True)
        except Exception:
            pass        # 公式ファーム・古い拡張では何もしない

    def press(self, button, ms=80, release_ms=120):
        self.log.append({"t": round(time.monotonic(), 3), "button": button, "ms": ms})
        self.d.press(button, ms=ms, release_ms=release_ms, wait=True)

    def queue_holds(self, holds):
        """holds=[(ボタン列, ms)] を、離さずに続けて予約する（角でも止まらずに歩く）。最後に離す。待たない"""
        from pabb2 import BTN
        for buttons, ms in holds:
            mask = 0
            for b in buttons:
                mask |= BTN[b]
            self.log.append({"t": round(time.monotonic(), 3), "hold": list(buttons), "ms": ms})
            self.d.send_state(int(ms), mask)
        self.d.send_state(60, 0)

    def busy(self):
        return bool(self.d._cmd_pending)

    def status(self, query=False):
        """デバッグ表示用の M5Stack（ESP32）の情報。query=True なら機器に接続状態を問い合わせる（押している最中は呼ばない）"""
        i = self.d.info
        out = {"port": self.d.port, "name": i.name, "firmware": i.firmware, "protocol": i.protocol,
               "t": time.time()}
        if query:
            try:
                st = self.d.get_status()
                out.update(connected=st["connected"], ready=st["ready"], paired=st["paired"],
                           player_lights=st.get("player_lights"))
            except Exception as e:
                out["error"] = repr(e)[:120]
            try:
                from m5stack_ext import M5StackExt
                ext = M5StackExt.attach(self.d)
                if ext is not None:
                    out["keepalive"] = ext.keepalive_status().get("mode")
            except Exception:
                pass
        return out

    def cancel(self):
        self.d.cancel_all()
        self.d.send_state(30, 0)

    def close(self):
        try:
            self.d.cancel_all()
        finally:
            self.d.close()
