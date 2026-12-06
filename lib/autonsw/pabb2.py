"""PABotBase2 クライアント（Python実装）

Pokémon Automation の PABotBase2 プロトコル（MITライセンス, PokemonAutomation/Arduino-Source の
Common/PABotBase2 以下）を参照して、PC側(CC)の最小機能を実装したもの。
公式ファームウェア PABotBase2-ESP32 を書き込んだ M5Stack を、PA本体なしで直接操作する。

注意: 同じCOMポートを Pokémon Automation 本体と同時に開くことはできない。
"""
from __future__ import annotations

import random
import struct
import threading
import time
from dataclasses import dataclass, field

import serial

# ---------------------------------------------------------------- CRC32C
_CRC_TABLE = []
for _i in range(256):
    _c = _i
    for _ in range(8):
        _c = (_c >> 1) ^ 0x82F63B78 if _c & 1 else _c >> 1
    _CRC_TABLE.append(_c)


def crc32c(init: int, data: bytes) -> int:
    """PABB形式のCRC32C（初期値=セッションID、最終XORなし）"""
    crc = init & 0xFFFFFFFF
    for b in data:
        crc = _CRC_TABLE[(crc ^ b) & 0xFF] ^ (crc >> 8)
    return crc


# ---------------------------------------------------------------- 定数
MAGIC = 0x81
RETRANSMIT_FLAG = 0x80
OPCODE_MASK = 0x7F
CONNECTION_PROTOCOL = 2026061800

OP_ASK_RESET = 0x01
OP_RET_RESET = 0x41
OP_ASK_VERSION = 0x02
OP_RET_VERSION = 0x42
OP_ASK_PACKET_SIZE = 0x03
OP_RET_PACKET_SIZE = 0x43
OP_ASK_BUFFER_SLOTS = 0x04
OP_RET_BUFFER_SLOTS = 0x44
OP_ASK_STREAM_DATA = 0x12
OP_RET_STREAM_DATA = 0x52
INFO_OPCODES = set(range(0x10, 0x29)) | {0x30, 0x31, 0x32}

MSG_LOG_STRING = 0x01
MSG_REQUEST_DROPPED = 0x10
MSG_RET = 0x11
MSG_RET_U32 = 0x12
MSG_RET_DATA = 0x13
MSG_RET_U32_DATA = 0x14
MSG_PROTOCOL_VERSION = 0x20
MSG_FIRMWARE_VERSION = 0x21
MSG_DEVICE_IDENTIFIER = 0x22
MSG_DEVICE_NAME = 0x23
MSG_CONTROLLER_LIST = 0x24
MSG_SET_LOGGING_FLAG = 0x25
MSG_CQ_CAPACITY = 0x26
MSG_REQUEST_STATUS = 0x31
MSG_READ_CONTROLLER_MODE = 0x32
MSG_CHANGE_CONTROLLER_MODE = 0x33
MSG_CONSOLE_DISCONNECT = 0x37
MSG_CQ_COMMAND_DROPPED = 0x40
MSG_CQ_CANCEL = 0x41
MSG_CQ_COMMAND_FINISHED = 0x43
MSG_NS1_PLAYER_LIGHTS_INFO = 0x94
MSG_NS1_RUMBLE = 0x96
MSG_CMD_NS1_BUTTONS = 0x97

CONTROLLER_NONE = 0x0000
CONTROLLER_NS1_PRO = 0x1180

# ---------------------------------------------------------------- ボタン（Report 0x30）
# button3(右側), button4(共通), button5(左側) を 24bit にまとめて扱う
BTN = {
    "Y": 0x000001, "X": 0x000002, "B": 0x000004, "A": 0x000008,
    "R": 0x000040, "ZR": 0x000080,
    "MINUS": 0x000100, "PLUS": 0x000200, "RCLICK": 0x000400, "LCLICK": 0x000800,
    "HOME": 0x001000, "CAPTURE": 0x002000,
    "DOWN": 0x010000, "UP": 0x020000, "RIGHT": 0x040000, "LEFT": 0x080000,
    "L": 0x400000, "ZL": 0x800000,
}


def _stick_bytes(x: int, y: int) -> bytes:
    """12bitスティック値(0..4095, 中心0x800)を3バイトに詰める。yは上が大きい値。"""
    x = max(0, min(4095, x))
    y = max(0, min(4095, y))
    return bytes([x & 0xFF, ((x >> 8) & 0x0F) | ((y & 0x0F) << 4), (y >> 4) & 0xFF])


def stick_from_unit(dx: float, dy: float) -> tuple[int, int]:
    """dx,dy は -1.0..1.0（右・上が正）"""
    return (int(0x800 + dx * 0x7FF), int(0x800 + dy * 0x7FF))


@dataclass
class _Pending:
    data: bytes
    sent_at: float
    retries: int = 0


@dataclass
class DeviceInfo:
    protocol: int = 0
    firmware: int = 0
    device_id: int = 0
    name: str = ""
    controllers: list = field(default_factory=list)
    cq_capacity: int = 0


class PABotBase2Error(Exception):
    pass


class PABotBase2:
    def __init__(self, port: str = "COM4", log=print, verbose: bool = False):
        self.port = port
        self.log = log
        self.verbose = verbose
        self.ser: serial.Serial | None = None
        self.session_id = 0
        self._lock = threading.RLock()
        self._wlock = threading.Lock()
        self._cv = threading.Condition(self._lock)
        self._seq = 0
        self._pending: dict[int, _Pending] = {}
        self._max_unacked = 1
        self._max_packet = 24
        self._stream_out_offset = 0
        self._rx = bytearray()
        # 受信ストリーム再組み立て
        self._in_expected = 0
        self._in_chunks: dict[int, bytes] = {}
        self._msg_buf = bytearray()
        # 応答待ち
        self._req_seq = 0
        self._responses: dict[int, bytes | None] = {}
        self._cmd_seq = 0
        self._cmd_pending: set[int] = set()
        self._cq_limit = 32
        self.player_lights = 0
        self.info = DeviceInfo()
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []
        self._ret_values: dict[int, int] = {}

    # ------------------------------------------------------------ 接続
    def open(self, baud_candidates=(921600, 115200), timeout: float = 3.0):
        s = serial.Serial()
        s.port = self.port
        s.baudrate = baud_candidates[0]
        s.timeout = 0.02
        s.dtr = True   # ESP32: DTR=1, RTS=0 が定常状態（RTS=1でリセット）
        s.rts = False
        s.open()
        self.ser = s
        self._stop.clear()
        for fn in (self._reader_thread, self._retransmit_thread):
            t = threading.Thread(target=fn, daemon=True)
            t.start()
            self._threads.append(t)
        last_err = None
        for baud in baud_candidates:
            s.baudrate = baud
            try:
                self._reset_session(timeout)
                self.log(f"[pabb2] connected at {baud} bps, session=0x{self.session_id:08x}")
                break
            except PABotBase2Error as e:
                last_err = e
        else:
            self.close()
            raise PABotBase2Error(f"device did not respond: {last_err}")
        self._query_device()
        return self

    def close(self):
        self._stop.set()
        for t in self._threads:
            t.join(timeout=1)
        self._threads.clear()
        if self.ser:
            try:
                self.ser.close()
            except Exception:
                pass
            self.ser = None

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()

    # ------------------------------------------------------------ パケット送信
    def _write(self, data: bytes):
        with self._wlock:  # 送信スレッドと受信スレッド(ACK)の書き込みが混ざらないように
            self.ser.write(data)

    def _build(self, seq: int, opcode: int, payload: bytes, crc_init: int | None = None) -> bytes:
        body = bytes([MAGIC, seq & 0xFF, 4 + len(payload) + 4, opcode]) + payload
        crc = crc32c(self.session_id if crc_init is None else crc_init, body)
        return body + struct.pack("<I", crc)

    def _send_reliable(self, opcode: int, payload: bytes, crc_init: int | None = None,
                       timeout: float = 5.0) -> int:
        with self._cv:
            deadline = time.monotonic() + timeout
            while len(self._pending) >= self._max_unacked:
                rem = deadline - time.monotonic()
                if rem <= 0:
                    raise PABotBase2Error("send window full (no ack from device)")
                self._cv.wait(rem)
            seq = self._seq
            self._seq = (self._seq + 1) & 0xFF
            pkt = self._build(seq, opcode, payload, crc_init)
            self._pending[seq] = _Pending(pkt, time.monotonic())
            self._write(pkt)
            return seq

    def _wait_acked(self, seqs, timeout: float):
        deadline = time.monotonic() + timeout
        with self._cv:
            while any(s in self._pending for s in seqs):
                rem = deadline - time.monotonic()
                if rem <= 0:
                    return False
                self._cv.wait(rem)
        return True

    def _reset_session(self, timeout: float):
        with self._cv:
            self.session_id = random.getrandbits(32)
            self._seq = 0
            self._pending.clear()
            self._max_unacked = 1
            self._stream_out_offset = 0
            self._in_expected = 0
            self._in_chunks.clear()
            self._msg_buf.clear()
            self._rx.clear()
        s = self._send_reliable(OP_ASK_RESET, struct.pack("<I", self.session_id), crc_init=0xFFFFFFFF)
        if not self._wait_acked([s], timeout):
            with self._cv:
                self._pending.clear()
            raise PABotBase2Error("no RET_RESET")
        s = self._send_reliable(OP_ASK_VERSION, b"")
        if not self._wait_acked([s], timeout):
            raise PABotBase2Error("no RET_VERSION")
        ver = self._ret_values.get(OP_RET_VERSION, 0)
        if ver // 100 != CONNECTION_PROTOCOL // 100:
            raise PABotBase2Error(f"incompatible connection protocol {ver}")
        s = self._send_reliable(OP_ASK_PACKET_SIZE, b"")
        self._wait_acked([s], timeout)
        self._max_packet = self._ret_values.get(OP_RET_PACKET_SIZE, 24) or 256
        s = self._send_reliable(OP_ASK_BUFFER_SLOTS, b"")
        self._wait_acked([s], timeout)
        with self._cv:
            self._max_unacked = max(1, min(64, self._ret_values.get(OP_RET_BUFFER_SLOTS, 1)))

    def _send_stream(self, data: bytes, timeout: float = 5.0) -> list[int]:
        overhead = 4 + 2 + 4
        chunk = max(1, self._max_packet - overhead)
        seqs = []
        pos = 0
        while pos < len(data):
            part = data[pos:pos + chunk]
            with self._cv:
                off = self._stream_out_offset
                self._stream_out_offset = (off + len(part)) & 0xFFFF
                seqs.append(self._send_reliable(OP_ASK_STREAM_DATA, struct.pack("<H", off) + part,
                                                timeout=timeout))
            pos += len(part)
        return seqs

    # ------------------------------------------------------------ 受信
    def _reader_thread(self):
        while not self._stop.is_set():
            try:
                data = self.ser.read(4096)
            except Exception as e:  # ポート喪失など
                self.log(f"[pabb2] serial read error: {e}")
                time.sleep(0.2)
                continue
            if data:
                self._rx += data
                self._parse()

    def _parse(self):
        rx = self._rx
        while True:
            i = rx.find(bytes([MAGIC]))
            if i < 0:
                rx.clear()
                return
            if i:
                del rx[:i]
            if len(rx) < 8:
                return
            n = rx[2] or 256
            if n < 8:
                del rx[:1]
                continue
            if len(rx) < n:
                return
            pkt = bytes(rx[:n])
            crc_expect = struct.unpack("<I", pkt[-4:])[0]
            if crc32c(self.session_id, pkt[:-4]) != crc_expect:
                del rx[:1]  # 同期ずれ: 1バイト進めて再探索
                continue
            del rx[:n]
            self._on_packet(pkt)

    def _on_packet(self, pkt: bytes):
        seq, opcode = pkt[1], pkt[3] & OPCODE_MASK
        payload = pkt[4:-4]
        if opcode in (OP_RET_RESET, OP_RET_VERSION, OP_RET_PACKET_SIZE, OP_RET_BUFFER_SLOTS,
                      OP_RET_STREAM_DATA):
            with self._cv:
                if len(payload) >= 4:
                    self._ret_values[opcode] = struct.unpack("<I", payload[:4])[0]
                self._pending.pop(seq, None)
                self._cv.notify_all()
            return
        if opcode == OP_ASK_STREAM_DATA:
            off = struct.unpack("<H", payload[:2])[0]
            data = payload[2:]
            ack = self._build(seq, OP_RET_STREAM_DATA, struct.pack("<I", 4096))
            self._write(ack)
            self._on_stream(off, data)
            return
        if opcode in INFO_OPCODES:
            if self.verbose:
                self.log(f"[pabb2] info 0x{pkt[3]:02x}: {_info_text(opcode, payload)}")
            return
        self.log(f"[pabb2] unknown packet opcode 0x{pkt[3]:02x}")

    def _on_stream(self, off: int, data: bytes):
        if not data:
            return
        diff = (off - self._in_expected) & 0xFFFF
        if diff >= 0x8000:  # 既に受け取った範囲（再送）
            return
        self._in_chunks[off] = data
        while self._in_expected in self._in_chunks:
            d = self._in_chunks.pop(self._in_expected)
            self._in_expected = (self._in_expected + len(d)) & 0xFFFF
            self._msg_buf += d
        self._parse_messages()

    def _parse_messages(self):
        buf = self._msg_buf
        while len(buf) >= 4:
            size = struct.unpack("<H", buf[:2])[0]
            if size < 4:
                self.log("[pabb2] corrupted message stream")
                buf.clear()
                return
            if len(buf) < size:
                return
            msg = bytes(buf[:size])
            del buf[:size]
            self._on_message(msg)

    def _on_message(self, msg: bytes):
        opcode, mid = msg[2], msg[3]
        body = msg[4:]
        if opcode in (MSG_RET, MSG_RET_U32, MSG_RET_DATA, MSG_RET_U32_DATA):
            with self._cv:
                if mid in self._responses:
                    self._responses[mid] = msg
                    self._cv.notify_all()
            return
        if opcode == MSG_CQ_COMMAND_FINISHED:
            with self._cv:
                self._cmd_pending.discard(mid)
                self._cv.notify_all()
            return
        if opcode == MSG_CQ_COMMAND_DROPPED:
            self.log(f"[pabb2] command dropped id={mid}")
            with self._cv:
                self._cmd_pending.discard(mid)
                self._cv.notify_all()
            return
        if opcode == MSG_NS1_PLAYER_LIGHTS_INFO:
            self.player_lights = body[0] if body else 0
            self.log(f"[pabb2] player lights = 0x{self.player_lights:02x}")
            return
        if opcode == MSG_CONSOLE_DISCONNECT:
            self.log("[pabb2] console disconnected")
            self.player_lights = 0
            return
        if opcode == MSG_LOG_STRING:
            if self.verbose:
                self.log(f"[pabb2] dev: {body.decode(errors='replace')}")
            return
        if self.verbose and opcode != MSG_NS1_RUMBLE:
            self.log(f"[pabb2] msg 0x{opcode:02x} id={mid} {body.hex()}")

    def _retransmit_thread(self):
        while not self._stop.is_set():
            time.sleep(0.05)
            now = time.monotonic()
            with self._cv:
                for seq, p in list(self._pending.items()):
                    if now - p.sent_at > 0.25:
                        b = bytearray(p.data)
                        b[3] |= RETRANSMIT_FLAG
                        crc_init = 0xFFFFFFFF if (b[3] & OPCODE_MASK) == OP_ASK_RESET else self.session_id
                        b[-4:] = struct.pack("<I", crc32c(crc_init, bytes(b[:-4])))
                        try:
                            self._write(bytes(b))
                        except Exception:
                            pass
                        p.sent_at = now
                        p.retries += 1

    # ------------------------------------------------------------ メッセージ層
    def _request(self, opcode: int, payload: bytes = b"", timeout: float = 3.0) -> bytes:
        with self._cv:
            mid = self._req_seq
            self._req_seq = (self._req_seq + 1) & 0xFF
            self._responses[mid] = None
        msg = struct.pack("<HBB", 4 + len(payload), opcode, mid) + payload
        self._send_stream(msg)
        deadline = time.monotonic() + timeout
        with self._cv:
            while self._responses.get(mid) is None:
                rem = deadline - time.monotonic()
                if rem <= 0:
                    self._responses.pop(mid, None)
                    raise PABotBase2Error(f"request 0x{opcode:02x} timed out")
                self._cv.wait(rem)
            return self._responses.pop(mid)

    def _send_no_response(self, opcode: int, payload: bytes = b""):
        msg = struct.pack("<HBB", 4 + len(payload), opcode, 0) + payload
        self._send_stream(msg)

    def query_u32(self, opcode: int) -> int:
        r = self._request(opcode)
        return struct.unpack("<I", r[4:8])[0]

    def query_data(self, opcode: int) -> bytes:
        r = self._request(opcode)
        size = struct.unpack("<H", r[:2])[0]
        return r[4:size]

    def _query_device(self):
        i = self.info
        i.protocol = self.query_u32(MSG_PROTOCOL_VERSION)
        i.device_id = self.query_u32(MSG_DEVICE_IDENTIFIER)
        i.firmware = self.query_u32(MSG_FIRMWARE_VERSION)
        i.name = self.query_data(MSG_DEVICE_NAME).decode(errors="replace")
        self._send_no_response(MSG_SET_LOGGING_FLAG, struct.pack("<I", 0))
        lst = self.query_data(MSG_CONTROLLER_LIST)
        i.controllers = [struct.unpack("<I", lst[k:k + 4])[0] for k in range(0, len(lst) - 3, 4)]
        i.cq_capacity = self.query_u32(MSG_CQ_CAPACITY)
        self._cq_limit = max(4, min(32, i.cq_capacity))
        self.log(f"[pabb2] device '{i.name}' fw={i.firmware} protocol={i.protocol} "
                 f"controllers={[hex(c) for c in i.controllers]} cq={i.cq_capacity}")

    def read_controller_mode(self) -> int:
        return self.query_u32(MSG_READ_CONTROLLER_MODE)

    def set_controller_mode(self, controller: int = CONTROLLER_NS1_PRO):
        self._send_no_response(MSG_CHANGE_CONTROLLER_MODE, struct.pack("<I", controller))

    def get_status(self) -> dict:
        """REQUEST_STATUS: RET_U32_DATA(u32=コントローラー種別, data=OemController_Status)"""
        r = self._request(MSG_REQUEST_STATUS)
        ctype = struct.unpack("<I", r[4:8])[0]
        st = r[8:16]
        s = st[0] if st else 0
        res = {
            "controller": ctype,
            "connected": bool(s & 1), "ready": bool(s & 2), "paired": bool(s & 4),
            "player_lights": st[1] if len(st) > 1 else 0,
            "paired_mac": ":".join(f"{b:02x}" for b in st[2:8]) if len(st) >= 8 else "",
        }
        self.player_lights = res["player_lights"]
        return res

    def wait_connected(self, timeout: float = 30.0) -> bool:
        """Switchに接続され、操作可能(ready)になるまで待つ"""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                st = self.get_status()
                if st["connected"] and st["ready"]:
                    return True
            except PABotBase2Error:
                pass
            time.sleep(0.5)
        return False

    # ------------------------------------------------------------ コントローラー操作
    def send_state(self, ms: int, buttons: int = 0, lx: int = 0x800, ly: int = 0x800,
                   rx: int = 0x800, ry: int = 0x800):
        """指定状態を ms ミリ秒保持するコマンドをキューに積む（非同期）"""
        ms = max(0, min(65535, int(ms)))
        payload = struct.pack("<H", ms) + bytes([buttons & 0xFF, (buttons >> 8) & 0xFF,
                                                  (buttons >> 16) & 0xFF]) \
            + _stick_bytes(lx, ly) + _stick_bytes(rx, ry) + b"\x00"
        with self._cv:
            while len(self._cmd_pending) >= self._cq_limit:
                if not self._cv.wait(5):
                    raise PABotBase2Error("command queue stalled")
            mid = self._cmd_seq
            self._cmd_seq = (self._cmd_seq + 1) & 0xFF
            self._cmd_pending.add(mid)
        msg = struct.pack("<HBB", 4 + len(payload), MSG_CMD_NS1_BUTTONS, mid) + payload
        try:
            self._send_stream(msg)
        except Exception:
            with self._cv:
                self._cmd_pending.discard(mid)
            raise
        return mid

    def wait_all(self, timeout: float = 60.0) -> bool:
        deadline = time.monotonic() + timeout
        with self._cv:
            while self._cmd_pending:
                rem = deadline - time.monotonic()
                if rem <= 0:
                    return False
                self._cv.wait(rem)
        return True

    def cancel_all(self):
        self._send_no_response(MSG_CQ_CANCEL)
        with self._cv:
            self._cmd_pending.clear()
            self._cv.notify_all()

    # 便利関数 ---------------------------------------------------------
    def press(self, *names: str, ms: int = 80, release_ms: int = 80, wait: bool = False):
        mask = 0
        for n in names:
            mask |= BTN[n.upper()]
        self.send_state(ms, mask)
        self.send_state(release_ms, 0)
        if wait:
            self.wait_all()

    def hold_stick(self, dx: float, dy: float, ms: int, release_ms: int = 50, right: bool = False,
                   buttons: int = 0, wait: bool = False):
        x, y = stick_from_unit(dx, dy)
        if right:
            self.send_state(ms, buttons, rx=x, ry=y)
        else:
            self.send_state(ms, buttons, lx=x, ly=y)
        if release_ms:
            self.send_state(release_ms, 0)
        if wait:
            self.wait_all()


def _info_text(opcode: int, payload: bytes) -> str:
    try:
        if opcode == 0x25:
            return payload.decode(errors="replace")
        if opcode in (0x26, 0x27, 0x28) and len(payload) >= 4:
            v = struct.unpack("<I", payload[:4])[0]
            return f"{payload[4:].decode(errors='replace')} {v:#x}"
        if opcode in (0x21, 0x22, 0x23) and len(payload) >= 4:
            return hex(struct.unpack("<I", payload[:4])[0])
        return payload.hex()
    except Exception:
        return payload.hex()
