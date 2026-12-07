"""AutoNSW 拡張ファーム（firmware/m5stack-pabb2）の独自機能を使う PC 側の部品

pabb2.PABotBase2 はそのまま使い、その上に拡張プロトコル（firmware/m5stack-pabb2/src/core/
autonsw_ext_protocol.h）を載せる。pabb2.py は変えない。

- 公式の PABotBase2-ESP32 ファームにつないだときは、拡張のメッセージを一切送らない
  （機器名が "AutoNSW-M5Stack-PABB2" で始まるときだけ EXT_HELLO を送る）。
- 取り決め（EXT_HELLO）はセッションごと。pabb2 で開き直したら hello() からやり直す。

使い方（例）:
    from pabb2 import PABotBase2
    from m5stack_ext import M5StackExt, pc_keepalive_should_run
    dev = PABotBase2("COM4"); dev.open()
    ext = M5StackExt.attach(dev)          # 公式ファームなら None
    if ext:
        ext.apply_game_profile("frlg")
        ext.permit_auto(lease_s=300)       # AutoNSW が待機に入った（期限つき）
        with ext.rng_locked():             # 乱数調整の間はスリープ防止の入力を一切出させない
            ...
"""
from __future__ import annotations

import contextlib
import struct

import pabb2

EXT_PROTOCOL_VERSION = 2026120700
EXT_MAGIC = b"AutoNSW-M5Ext-1\x00"
EXT_DEVICE_NAME_PREFIX = "AutoNSW-M5Stack-PABB2"

OP_HELLO = 0xF0
OP_GET_DIAGNOSTICS = 0xF1
OP_KEEPALIVE_GET_STATUS = 0xF4
OP_KEEPALIVE_GET_SETTINGS = 0xF5
OP_KEEPALIVE_SET_SETTINGS = 0xF6
OP_KEEPALIVE_SET_MODE = 0xF7
OP_KEEPALIVE_RNG_LOCK = 0xF8
OP_KEEPALIVE_AUTO_PERMIT = 0xF9

CAP_KEEPALIVE = 1 << 0
CAP_DIAGNOSTICS = 1 << 1

# Switch との接続の段階（firmware/m5stack-pabb2/esp32/main/bt_ns1_backend.h の BtState）
BT_STATE_NAMES = {
    0: ("OFF", "Bluetooth を使わない（種類が NONE）"),
    1: ("STARTING", "Bluetooth の起動中"),
    2: ("WAITING_PAIR", "ペアリング待ち（持ちかた/順番を変える の画面で見つけてもらう）"),
    3: ("RECONNECTING", "覚えている Switch へつなぎに行っている"),
    4: ("HANDSHAKE", "つながった。Switch の初期化に答えている"),
    5: ("READY", "操作できる"),
    6: ("SUSPENDED", "Switch の求めで切断中（スリープなど）。PC の入力でつなぎ直す"),
}
INPUT_MODE_NAMES = {0x00: "未設定", 0x30: "標準（0x30）", 0x31: "NFC/IR（0x31）", 0x3F: "簡易（0x3F）"}

MODES = {"OFF": 0, "AUTO": 1, "ALWAYS": 2, "RNG_LOCK": 3}
MODE_NAMES = {v: k for k, v in MODES.items()}

RESULTS = {0: "OK", 1: "NEEDS_USER_EXPLICIT", 2: "RNG_LOCKED", 3: "INVALID", 4: "CLAMPED"}

INHIBIT_NAMES = [  # ビットの順（keepalive.h の KeepaliveInhibit と同じ）
    ("MODE_OFF", "スリープ防止が無効"),
    ("AUTO_NOT_PERMITTED", "AutoNSW の許可なし・期限切れ"),
    ("RNG_LOCK", "乱数調整中"),
    ("COMMAND_RUNNING", "入力を実行中"),
    ("QUEUE_NOT_EMPTY", "予約入力あり"),
    ("RECENT_INPUT", "PC の入力の直後"),
    ("PAIRING", "ペアリング中"),
    ("BT_DISCONNECTED", "Switch と未接続"),
    ("EMERGENCY_STOP", "緊急停止中"),
    ("SAFETY_INHIBIT", "安全停止中"),
    ("FIRMWARE_UPDATE", "ファーム更新中"),
    ("PC_WITHOUT_EXTENSION", "拡張なしの PC（PA など）が通信中"),
    ("INPUT_NOT_ALLOWED", "この入力方式はこのゲームで未許可"),
    ("SETTLING", "禁止が解けた直後の待ち"),
]

STICKS = {"left": 0, "right": 1}
DIRECTIONS = {"right": 0, "left": 1, "up": 2, "down": 3}

# ゲームごとのスリープ防止の入力方式。ここに無いゲームでは input_allowed=False にする
# （右スティックなどに機能が割り当てられている可能性があり、安全とはみなさない）。
#  verified_no_screen_effect: 実機で画面に影響しないことを確かめたか
#  verified_prevents_sleep:   実機でスリープを防げることを確かめたか（最小の入力の測定を含む）
KEEPALIVE_PROFILES = {
    "frlg": {
        "stick": "right", "direction": "right", "tilt": 614, "hold_ms": 60, "interval_ms": 60000,
        # games/frlg/docs/作業記録.md: 右スティックを少し倒しても画面は変わらなかった（前後の平均差 0.14）
        "verified_no_screen_effect": True,
        "verified_prevents_sleep": False,   # 長時間の試験はまだ（Phase 14.8）
    },
}

_SETTINGS_FMT = "<IHHBBBBIII16s"   # KeepaliveSettingsWire（40 バイト）
_STATUS_FMT = "<BBBBIIIiiii"       # KeepaliveStatusWire（32 バイト）
_DIAG_FMT = "<BBBBIIIIIIIIIBBBBIIIII"   # ControllerDiagnosticsWire（64 バイト）
assert struct.calcsize(_SETTINGS_FMT) == 40 and struct.calcsize(_STATUS_FMT) == 32
assert struct.calcsize(_DIAG_FMT) == 64


class M5StackExtError(Exception):
    pass


def is_extended_firmware(dev: pabb2.PABotBase2) -> bool:
    """機器名だけで判断する（通信はしない）。open() の後に呼ぶ。"""
    return dev.info.name.startswith(EXT_DEVICE_NAME_PREFIX)


def pc_keepalive_should_run(dev: pabb2.PABotBase2) -> bool:
    """PC 側の keepalive.py を動かしてよいか。

    拡張ファームのスリープ防止が使えるなら False（両方が同時に動かないように、ファーム側に任せる）。
    公式ファームなら True（従来どおり keepalive.py を使う）。
    """
    if not is_extended_firmware(dev):
        return True
    ext = M5StackExt(dev)
    return not (ext.hello() and ext.capabilities & CAP_KEEPALIVE)


class M5StackExt:
    def __init__(self, dev: pabb2.PABotBase2, timeout: float = 3.0):
        self.dev = dev
        self.timeout = timeout
        self.active = False
        self.version = 0
        self.capabilities = 0

    @classmethod
    def attach(cls, dev: pabb2.PABotBase2) -> "M5StackExt | None":
        """拡張ファームなら取り決めを済ませて返す。公式ファームなら何も送らずに None。"""
        if not is_extended_firmware(dev):
            return None
        ext = cls(dev)
        return ext if ext.hello() else None

    # ------------------------------------------------------------ 取り決め
    def hello(self) -> bool:
        if not is_extended_firmware(self.dev):
            return False   # 公式ファームには送らない
        payload = EXT_MAGIC + struct.pack("<I", EXT_PROTOCOL_VERSION)
        try:
            r = self.dev._request(OP_HELLO, payload, timeout=self.timeout)
        except pabb2.PABotBase2Error:
            return False
        body = self._data(r)
        if len(body) < 8:
            return False
        self.version, self.capabilities = struct.unpack("<II", body[:8])
        self.active = self.version // 100 == EXT_PROTOCOL_VERSION // 100
        return self.active

    # ------------------------------------------------------------ 診断
    def diagnostics(self) -> dict | None:
        """Switch との接続の診断。対応していない（ホストの模擬など）ときは None。"""
        if not self.capabilities & CAP_DIAGNOSTICS:
            return None
        body = self._data(self._req(OP_GET_DIAGNOSTICS))
        if len(body) < 64:
            return None
        (state, lights, mode, flags, connects, disconnects, rc_attempts, rc_failures,
         reports, replies, dropped, subcmds, unknown, last_unknown, disc_reason, conn_status, _r,
         gap_max, gaps_over, uptime, heap, min_heap) = struct.unpack(_DIAG_FMT, body[:64])
        name, jp = BT_STATE_NAMES.get(state, (str(state), "不明"))
        return {
            "bt_state": name, "bt_state_text": jp, "ready": state == 5,
            "player_lights": lights,
            "input_mode": INPUT_MODE_NAMES.get(mode, f"0x{mode:02x}"),
            "discoverable": bool(flags & 1), "paired": bool(flags & 2),
            "imu_enabled": bool(flags & 4), "vibration_enabled": bool(flags & 8),
            "device_info_queried": bool(flags & 16),
            "connects": connects, "disconnects": disconnects,
            "reconnect_attempts": rc_attempts, "reconnect_failures": rc_failures,
            "input_reports": reports, "replies_sent": replies, "replies_dropped": dropped,
            "subcommands": subcmds, "unknown_subcommands": unknown,
            "last_unknown_subcommand": last_unknown,
            "last_disconnect_reason": disc_reason, "last_connect_status": conn_status,
            "report_gap_max_ms": gap_max / 1000.0, "report_gaps_over_30ms": gaps_over,
            "uptime_s": uptime / 1000.0, "free_heap": heap, "min_free_heap": min_heap,
        }

    # ------------------------------------------------------------ スリープ防止
    def keepalive_status(self) -> dict:
        body = self._data(self._req(OP_KEEPALIVE_GET_STATUS))
        (mode, before, flags, _r, inhibit, pulses, aborted,
         since_pulse, since_act, until_next, permit_left) = struct.unpack(_STATUS_FMT, body[:32])
        return {
            "mode": MODE_NAMES.get(mode, str(mode)),
            "mode_before_lock": MODE_NAMES.get(before, str(before)),
            "enabled": bool(flags & 1), "pulse_active": bool(flags & 2), "auto_permitted": bool(flags & 4),
            "bt_connected": bool(flags & 8), "extension_active": bool(flags & 16),
            "emergency_stop": bool(flags & 32),
            "inhibit": inhibit, "inhibit_reasons": inhibit_reasons(inhibit),
            "pulses": pulses, "pulses_aborted": aborted,
            "ms_since_last_pulse": since_pulse, "ms_since_last_activity": since_act,
            "ms_until_next": until_next, "auto_permit_ms_left": permit_left,
        }

    def keepalive_settings(self) -> dict:
        body = self._data(self._req(OP_KEEPALIVE_GET_SETTINGS))
        (interval, hold, tilt, stick, direction, allowed, allow_safety,
         pc_idle, guard, settle, profile) = struct.unpack(_SETTINGS_FMT, body[:40])
        return {
            "interval_ms": interval, "hold_ms": hold, "tilt": tilt,
            "stick": {v: k for k, v in STICKS.items()}.get(stick, stick),
            "direction": {v: k for k, v in DIRECTIONS.items()}.get(direction, direction),
            "input_allowed": bool(allowed), "allow_during_safety_stop": bool(allow_safety),
            "pc_idle_release_ms": pc_idle, "recent_input_guard_ms": guard, "settle_ms": settle,
            "profile": profile.split(b"\x00", 1)[0].decode(errors="replace"),
        }

    def set_keepalive_settings(self, **changes) -> str:
        """変えたい項目だけ渡す。範囲外はファームが直して "CLAMPED" を返す。"""
        s = self.keepalive_settings()
        unknown = set(changes) - set(s)
        if unknown:
            raise ValueError(f"unknown settings: {sorted(unknown)}")
        s.update(changes)
        payload = struct.pack(
            _SETTINGS_FMT, int(s["interval_ms"]), int(s["hold_ms"]), int(s["tilt"]),
            STICKS[s["stick"]] if isinstance(s["stick"], str) else int(s["stick"]),
            DIRECTIONS[s["direction"]] if isinstance(s["direction"], str) else int(s["direction"]),
            1 if s["input_allowed"] else 0, 1 if s["allow_during_safety_stop"] else 0,
            int(s["pc_idle_release_ms"]), int(s["recent_input_guard_ms"]), int(s["settle_ms"]),
            str(s["profile"]).encode()[:15],
        )
        return self._result(self._req(OP_KEEPALIVE_SET_SETTINGS, payload))

    def apply_game_profile(self, game: str) -> str:
        """ゲームごとの表から入力方式を入れる。表に無いゲームは入力を許可しない。"""
        p = KEEPALIVE_PROFILES.get(game)
        if p is None:
            return self.set_keepalive_settings(input_allowed=False, profile=game[:15])
        return self.set_keepalive_settings(
            stick=p["stick"], direction=p["direction"], tilt=p["tilt"], hold_ms=p["hold_ms"],
            interval_ms=p["interval_ms"], input_allowed=True, profile=game[:15])

    def set_keepalive_mode(self, mode: str, user_explicit: bool = False) -> str:
        """ALWAYS は利用者が明示的に選んだとき（user_explicit=True）だけ通る。"""
        payload = struct.pack("<BB", MODES[mode], 1 if user_explicit else 0)
        return self._result(self._req(OP_KEEPALIVE_SET_MODE, payload))

    def permit_auto(self, lease_s: float = 300.0) -> str:
        """AUTO の許可（AutoNSW が待機に入った）。期限つき。0 は取り消すまで。"""
        payload = struct.pack("<BI", 1, int(lease_s * 1000))
        return self._result(self._req(OP_KEEPALIVE_AUTO_PERMIT, payload))

    def revoke_auto(self) -> str:
        return self._result(self._req(OP_KEEPALIVE_AUTO_PERMIT, struct.pack("<BI", 0, 0)))

    def rng_lock(self) -> str:
        return self._result(self._req(OP_KEEPALIVE_RNG_LOCK, struct.pack("<B", 1)))

    def rng_unlock(self, restore: bool = True) -> str:
        return self._result(self._req(OP_KEEPALIVE_RNG_LOCK, struct.pack("<B", 0 if restore else 2)))

    @contextlib.contextmanager
    def rng_locked(self, restore: bool = True):
        """乱数調整の間だけ RNG_LOCK にし、終わったら元のモードに戻す（restore=False なら OFF）。"""
        r = self.rng_lock()
        if r != "OK":
            raise M5StackExtError(f"RNG_LOCK failed: {r}")
        try:
            yield self
        finally:
            self.rng_unlock(restore)

    # ------------------------------------------------------------ 内部
    def _req(self, opcode: int, payload: bytes = b"") -> bytes:
        if not self.active:
            raise M5StackExtError("extension not negotiated (call hello())")
        return self.dev._request(opcode, payload, timeout=self.timeout)

    @staticmethod
    def _data(msg: bytes) -> bytes:
        size = struct.unpack("<H", msg[:2])[0]
        if msg[2] not in (pabb2.MSG_RET_DATA, pabb2.MSG_RET_U32):
            raise M5StackExtError(f"unexpected response opcode 0x{msg[2]:02x}")
        return msg[4:size]

    @staticmethod
    def _result(msg: bytes) -> str:
        if msg[2] != pabb2.MSG_RET_U32:
            raise M5StackExtError(f"unexpected response opcode 0x{msg[2]:02x}")
        code = struct.unpack("<I", msg[4:8])[0]
        return RESULTS.get(code, str(code))


def inhibit_reasons(bits: int) -> list[str]:
    return [jp for k, (_name, jp) in enumerate(INHIBIT_NAMES) if bits & (1 << k)]
