"""今の lib/autonsw/pabb2.py（変更なし）から、ホストで動かす模擬デバイスにつなぐ試験

模擬デバイス（pabb2_host_device）は、実機のファームと同じ通信層（PA の MIT ソース）・
メッセージ層・コマンドキューを使い、UART の代わりに 127.0.0.1 の TCP で待つ。
この試験は pyserial の socket:// を使うので、COM ポートには一切触れない。

使い方:
  python firmware/m5stack-pabb2/tests/host/test_pabb2_interop.py <pabb2_host_device.exe>
"""
from __future__ import annotations

import os
import random
import socket
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", "..", "..", ".."))
sys.path.insert(0, os.path.join(REPO, "lib", "autonsw"))

import serial  # noqa: E402

import pabb2  # noqa: E402

results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = ""):
    results.append((name, ok, detail))
    print(f"[{'OK' if ok else 'NG'}] {name}" + (f"  ({detail})" if detail else ""))


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class LossySerial:
    """PC→デバイスの書き込みを一定の割合で壊す（CRC と再送の試験用）"""

    def __init__(self, inner, rate: float, seed: int = 1):
        self._inner = inner
        self._rate = rate
        self._rng = random.Random(seed)
        self.corrupted = 0

    def write(self, data: bytes):
        if len(data) > 4 and self._rng.random() < self._rate:
            b = bytearray(data)
            b[self._rng.randrange(4, len(b))] ^= 0x5A
            data = bytes(b)
            self.corrupted += 1
        return self._inner.write(data)

    def __getattr__(self, name):
        return getattr(self._inner, name)

    def __setattr__(self, name, value):
        if name.startswith("_") or name == "corrupted":
            object.__setattr__(self, name, value)
        else:
            setattr(self._inner, name, value)


def install_serial_factory(url: str, lossy_rate: float = 0.0):
    """pabb2 が serial.Serial() を作るところを、socket:// の接続に差し替える"""
    holder = {}

    def factory():
        inner = serial.serial_for_url(url, do_not_open=True)
        obj = LossySerial(inner, lossy_rate) if lossy_rate > 0 else inner
        holder["obj"] = obj
        return obj

    pabb2.serial.Serial = factory
    return holder


def start_device(exe: str, log_path: str, estop_after: int | None = None):
    port = free_port()
    args = [exe, str(port), log_path] + ([str(estop_after)] if estop_after is not None else [])
    proc = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    line = proc.stdout.readline().strip()
    if not line.startswith("READY"):
        proc.kill()
        raise RuntimeError(f"device did not start: {line}")
    return proc, f"socket://127.0.0.1:{port}"


def read_states(log_path: str):
    out = []
    with open(log_path, encoding="ascii") as f:
        for ln in f:
            p = ln.split()
            if p[0] == "STATE":
                out.append((int(p[1]), p[2], p[3], p[4]))
            else:
                out.append((int(p[1]), p[0], "", ""))
    return out


NEUTRAL = ("000000", "000880", "000880")   # ボタンなし、スティック中央（0x800）


def main(exe: str):
    tmp = tempfile.mkdtemp(prefix="pabb2_interop_")
    log_path = os.path.join(tmp, "states.log")
    proc, url = start_device(exe, log_path)
    install_serial_factory(url)
    logs = []
    try:
        # 1. 接続（ハンドシェイク・版・パケットサイズ・窓・機器情報）
        dev = pabb2.PABotBase2(port=url, log=logs.append)
        dev.open()
        i = dev.info
        check("接続とハンドシェイク", True, logs[0] if logs else "")
        check("プロトコルの版（メッセージ層）", i.protocol // 100 == 20260618, str(i.protocol))
        check("機器名", i.name.startswith("AutoNSW-M5Stack-PABB2"), i.name)
        check("プログラムID は 0x00（公式 ESP32 の 0x10 を名乗らない）", i.device_id == 0, hex(i.device_id))
        check("対応コントローラー一覧", i.controllers == [pabb2.CONTROLLER_NS1_PRO], str([hex(c) for c in i.controllers]))
        check("コマンドキューの容量", i.cq_capacity == 64, str(i.cq_capacity))
        check("パケットサイズ・窓", dev._max_packet == 64 and dev._max_unacked == 64,
              f"packet={dev._max_packet} window={dev._max_unacked}")

        # 2. コントローラー種別の切り替えと REQUEST_STATUS
        dev.set_controller_mode(pabb2.CONTROLLER_NS1_PRO)
        mode = dev.read_controller_mode()
        check("コントローラー種別の切り替え", mode == pabb2.CONTROLLER_NS1_PRO, hex(mode))
        st = dev.get_status()
        check("REQUEST_STATUS", st["controller"] == pabb2.CONTROLLER_NS1_PRO and st["connected"] and st["ready"],
              str(st))
        check("wait_connected", dev.wait_connected(timeout=2))

        # 3. ボタンとスティックの符号化（pabb2 が組んだバイトがそのまま Switch 側へ渡る）
        n0 = len(read_states(log_path))
        dev.send_state(30, pabb2.BTN["A"] | pabb2.BTN["L"] | pabb2.BTN["HOME"], lx=0xFFF, ly=0x000, rx=0x123, ry=0xABC)
        dev.send_state(30, 0)
        dev.wait_all(timeout=3)
        st_lines = [s for s in read_states(log_path)[n0:] if s[1] not in ("TYPE", "CONNECT")]
        want = ("081040", "ff0f00", "23c1ab")
        check("ボタン・スティックの値", len(st_lines) >= 2 and st_lines[0][1:] == want and st_lines[1][1:] == NEUTRAL,
              str(st_lines[:2]))

        # 4. 時間の精度（既存の試験: 100ms を 50 回 = 5.00 秒）
        n0 = len(read_states(log_path))
        t0 = time.monotonic()
        for k in range(50):
            dev.send_state(100, pabb2.BTN["A"] if k % 2 == 0 else 0)
        ok = dev.wait_all(timeout=15)
        wall = time.monotonic() - t0
        sts = [s for s in read_states(log_path)[n0:] if s[1] not in ("TYPE", "CONNECT")]
        times = [s[0] for s in sts]
        gaps = [b - a for a, b in zip(times, times[1:])]
        inner = gaps[:49]
        check("100ms×50 の完了", ok and len(sts) >= 51, f"wall={wall:.3f}s states={len(sts)}")
        # ログの時刻は模擬デバイスのループが状態を切り替えた時刻（Windows では 1〜2ms 遅れる）。
        # 予定の時刻は前の終わりから数えるので、遅れは積み重ならない（span で確かめる）。
        check("デバイス側の間隔（ログの ms 単位、ホストのループの揺れ ±3ms まで）",
              inner and min(inner) >= 97 and max(inner) <= 103
              and abs((times[49] - times[0]) - 4900) <= 3,
              f"min={min(inner) if inner else '-'} max={max(inner) if inner else '-'} span={times[49] - times[0] if len(times) > 49 else '-'}ms")
        check("PC から見た所要時間", 4.95 <= wall <= 5.30, f"{wall:.3f}s（理想 5.00s）")

        # 5. キャンセル（予約を捨てて中立に戻す）
        n0 = len(read_states(log_path))
        for _ in range(10):
            dev.send_state(500, pabb2.BTN["B"])
        time.sleep(0.3)
        dev.cancel_all()
        time.sleep(0.3)
        sts = [s for s in read_states(log_path)[n0:] if s[1] not in ("TYPE", "CONNECT")]
        check("キャンセルで中立に戻る", len(sts) >= 2 and sts[-1][1:] == NEUTRAL and sts[0][1] == "040000",
              f"{len(sts)} states, last={sts[-1] if sts else None}")
        dev.press("A", ms=50, release_ms=50)
        check("キャンセル後も入力できる", dev.wait_all(timeout=3))

        # 6. 開き直し（USB の抜き差しや PC 側の再起動に相当）
        dev.close()
        dev = pabb2.PABotBase2(port=url, log=logs.append)
        dev.open()
        dev.press("X", ms=40, release_ms=40)
        check("開き直して再接続", dev.wait_all(timeout=3) and dev.read_controller_mode() == pabb2.CONTROLLER_NS1_PRO)
        dev.close()

        # 7. 壊れたパケット（PC→デバイスの 3% を壊す）: CRC で捨て、再送で回復する
        holder = install_serial_factory(url, lossy_rate=0.03)
        dev = pabb2.PABotBase2(port=url, log=logs.append)
        dev.open()
        n0 = len(read_states(log_path))
        for k in range(60):
            dev.send_state(20, pabb2.BTN["Y"] if k % 2 == 0 else 0)
        ok = dev.wait_all(timeout=60)
        sts = [s for s in read_states(log_path)[n0:] if s[1] not in ("TYPE", "CONNECT")]
        # 再送を待つ間はキューが空になり中立が入るので、Y の回数と「Y が続けて2回出ない」
        # （同じコマンドを2回実行していない）ことで、順番どおり1回ずつ実行されたかを見る。
        ys = [s[1] == "010000" for s in sts]
        n_y = sum(ys)
        no_dup = not any(a and b for a, b in zip(ys, ys[1:]))
        check("CRC エラーと再送からの回復", ok and n_y == 30 and no_dup and holder["obj"].corrupted > 0,
              f"壊したパケット={holder['obj'].corrupted}, Y の実行={n_y}/30, 重複なし={no_dup}")
        dev.close()
        install_serial_factory(url)
    finally:
        proc.kill()
        proc.wait()

    # 8. 緊急停止（PA 互換モード: 完了と偽らず、捨てたことも PA が処理しない通知では知らせない）
    log2 = os.path.join(tmp, "estop.log")
    proc, url = start_device(exe, log2, estop_after=5)
    install_serial_factory(url)
    try:
        dev = pabb2.PABotBase2(port=url, log=logs.append)
        dev.open()
        dev.set_controller_mode(pabb2.CONTROLLER_NS1_PRO)
        for k in range(10):
            dev.send_state(100, pabb2.BTN["A"] if k % 2 == 0 else 0)
        ok = dev.wait_all(timeout=2)
        check("停止後は完了を偽らない（PC は待ち続ける）", not ok, f"未完了 {len(dev._cmd_pending)} 件")
        st = dev.get_status()
        check("停止中も状態の取得はできる", st["controller"] == pabb2.CONTROLLER_NS1_PRO)
        entries = read_states(log2)
        idx = next((k for k, e in enumerate(entries) if e[1] == "ESTOP"), None)
        after = [e for e in entries[idx + 1:] if e[1] not in ("TYPE", "CONNECT", "DISCONNECT")] if idx is not None else []
        before_last = [e for e in entries[:idx] if e[1] not in ("TYPE", "CONNECT")] if idx is not None else []
        check("停止で中立に戻り、その後の入力を出さない",
              idx is not None and before_last and before_last[-1][1:] == NEUTRAL and not after,
              f"停止前の最後={before_last[-1] if before_last else None}, 停止後の入力={len(after)}")
        dev.cancel_all()   # PA ではプログラムを止めると CQ_CANCEL が届く
        dev.close()
    finally:
        proc.kill()
        proc.wait()

    n_ng = sum(1 for _, ok, _ in results if not ok)
    print(f"\n{len(results) - n_ng}/{len(results)} OK  (log: {tmp})")
    return 0 if n_ng == 0 else 1


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(2)
    sys.exit(main(sys.argv[1]))
