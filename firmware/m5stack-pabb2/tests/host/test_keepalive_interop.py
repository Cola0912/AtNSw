"""スリープ防止（Phase 14）の結合試験: lib/autonsw/m5stack_ext.py ⇄ 模擬デバイス

COM ポートには触れない（127.0.0.1 の TCP）。模擬デバイスは PC がいない間も動き続けるので、
「PC のプログラムが終わったあとも ALWAYS が続くか」を試せる。

使い方:
  python firmware/m5stack-pabb2/tests/host/test_keepalive_interop.py <pabb2_host_device.exe>
"""
from __future__ import annotations

import os
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import test_pabb2_interop as base  # noqa: E402  （pabb2 の読み込みと socket:// の差し替えもここ）

import m5stack_ext  # noqa: E402
import pabb2  # noqa: E402

check = base.check
PULSE = ("000000", "000880", "660a80")       # 右スティックを右へ 614（30%）、ボタンなし
NEUTRAL = base.NEUTRAL

FAST = dict(interval_ms=2000, settle_ms=500, recent_input_guard_ms=500, pc_idle_release_ms=3000)


def states(log_path, since_ms=None, until_ms=None):
    out = []
    for e in base.read_states(log_path):
        if e[1] in ("TYPE", "CONNECT", "DISCONNECT", "ESTOP"):
            continue
        if since_ms is not None and e[0] < since_ms:
            continue
        if until_ms is not None and e[0] > until_ms:
            continue
        out.append(e)
    return out


def last_ms(log_path):
    entries = base.read_states(log_path)
    return entries[-1][0] if entries else 0


def pulses(seq):
    return [e for e in seq if e[1:] == PULSE]


def open_ext(url, logs):
    dev = pabb2.PABotBase2(port=url, log=logs.append)
    dev.open()
    ext = m5stack_ext.M5StackExt.attach(dev)
    return dev, ext


def main(exe: str):
    tmp = tempfile.mkdtemp(prefix="keepalive_interop_")
    log = os.path.join(tmp, "states.log")
    proc, url = base.start_device(exe, log)
    base.install_serial_factory(url)
    logs = []
    try:
        # ---- 公式ファームには拡張を送らない（機器名で判断） ----
        dev = pabb2.PABotBase2(port=url, log=logs.append)
        dev.open()
        real_name = dev.info.name
        dev.info.name = "PABotBase2-ESP32"          # 公式ファームのふり
        sent = []
        orig = dev._send_stream
        dev._send_stream = lambda data, **kw: (sent.append(data), orig(data, **kw))[1]
        check("公式ファームなら attach は何も送らず None", m5stack_ext.M5StackExt.attach(dev) is None and not sent)
        check("公式ファームなら keepalive.py を使う", m5stack_ext.pc_keepalive_should_run(dev) and not sent)
        dev._send_stream = orig
        dev.info.name = real_name
        check("拡張ファームなら keepalive.py は使わない（同時に動かさない）",
              not m5stack_ext.pc_keepalive_should_run(dev))
        dev.close()

        # ---- AutoNSW 接続時: 取り決め・既定は OFF・設定 ----
        dev, ext = open_ext(url, logs)
        check("拡張の取り決め", ext is not None and ext.active and ext.capabilities & m5stack_ext.CAP_KEEPALIVE,
              f"version={ext.version if ext else '-'}")
        check("診断の取り決め（ホストの模擬は中身が空 → None）",
              bool(ext.capabilities & m5stack_ext.CAP_DIAGNOSTICS) and ext.diagnostics() is None)
        dev.set_controller_mode(pabb2.CONTROLLER_NS1_PRO)
        st = ext.keepalive_status()
        check("起動時は OFF", st["mode"] == "OFF" and "スリープ防止が無効" in st["inhibit_reasons"], str(st["inhibit_reasons"]))
        s = ext.keepalive_settings()
        check("既定の入力（keepalive.py と同じ・間隔 60 秒）",
              (s["interval_ms"], s["hold_ms"], s["tilt"], s["stick"], s["direction"]) == (60000, 60, 614, "right", "right"),
              str(s))
        check("ゲームの表にない入力方式は許可しない",
              ext.apply_game_profile("champions") == "OK" and not ext.keepalive_settings()["input_allowed"])
        check("FRLG の入力方式を入れる", ext.apply_game_profile("frlg") == "OK" and ext.keepalive_settings()["input_allowed"])
        check("範囲外の設定は直される", ext.set_keepalive_settings(tilt=2047) == "CLAMPED"
              and ext.keepalive_settings()["tilt"] == 1024)
        ext.set_keepalive_settings(tilt=614, **FAST)
        check("ALWAYS は利用者の明示が要る", ext.set_keepalive_mode("ALWAYS") == "NEEDS_USER_EXPLICIT"
              and ext.keepalive_status()["mode"] == "OFF")
        check("ALWAYS（明示あり）", ext.set_keepalive_mode("ALWAYS", user_explicit=True) == "OK")

        # ---- 長い待機: 間隔ごとに入力し、必ず中立へ戻す ----
        t_start = last_ms(log)
        time.sleep(7.0)
        seq = states(log, since_ms=t_start)
        ps = pulses(seq)
        follow_ok = all(seq[seq.index(p) + 1][1:] == NEUTRAL for p in ps if seq.index(p) + 1 < len(seq))
        holds = [seq[seq.index(p) + 1][0] - p[0] for p in ps if seq.index(p) + 1 < len(seq)]
        gaps = [b[0] - a[0] for a, b in zip(ps, ps[1:])]
        check("待機中に間隔ごとに入力する", len(ps) >= 2 and all(1990 <= g <= 2030 for g in gaps), f"回数={len(ps)} 間隔={gaps}")
        check("入力のあとは中立へ戻す（保持 60ms）", follow_ok and holds and all(58 <= h <= 66 for h in holds), f"保持={holds}")
        st = ext.keepalive_status()
        check("状態の取得（回数・次まで・Bluetooth）", st["pulses"] >= 2 and 0 <= st["ms_until_next"] <= 2000
              and st["bt_connected"] and st["ms_since_last_pulse"] >= 0, f"{st['pulses']} 回, 次まで {st['ms_until_next']}ms")

        # ---- 通常のゲーム操作中: 割り込まない・時間精度が変わらない ----
        n0 = last_ms(log)
        t0 = time.monotonic()
        for k in range(50):
            dev.send_state(100, pabb2.BTN["A"] if k % 2 == 0 else 0)
        ok = dev.wait_all(timeout=15)
        wall = time.monotonic() - t0
        seq = states(log, since_ms=n0)
        i = next((k for k, e in enumerate(seq) if e[1] == "080000"), 0)
        block = seq[i:i + 50]
        span = block[49][0] - block[0][0] if len(block) == 50 else -1
        check("操作中はスリープ防止の入力を挟まない", ok and len(block) == 50 and not pulses(block), f"所要 {wall:.3f}s")
        check("時間精度（100ms×50、スリープ防止 ALWAYS のまま）", abs(span - 4900) <= 3 and 4.95 <= wall <= 5.30,
              f"幅 {span}ms, PC から {wall:.3f}s")
        end_cmd = last_ms(log)
        time.sleep(1.5)
        check("操作の直後は入力しない（タイマーを数え直す）", not pulses(states(log, since_ms=end_cmd)))
        time.sleep(1.5)
        ps = pulses(states(log, since_ms=end_cmd))
        check("最後の操作から間隔あけて再開", len(ps) >= 1 and ps[0][0] - end_cmd >= 1990, f"{ps[0][0] - end_cmd if ps else '-'}ms 後")

        # ---- 乱数調整中（RNG_LOCK）: 何も出さない、終われば元のモード ----
        with ext.rng_locked():
            t_lock = last_ms(log)
            st = ext.keepalive_status()
            check("RNG_LOCK に入る", st["mode"] == "RNG_LOCK" and st["mode_before_lock"] == "ALWAYS")
            check("RNG_LOCK 中はモードを変えられない", ext.set_keepalive_mode("OFF") == "RNG_LOCKED")
            time.sleep(5.0)
            t_unlock = last_ms(log)
        check("RNG_LOCK 中は入力しない", not pulses(states(log, since_ms=t_lock + 100, until_ms=t_unlock)))
        time.sleep(3.0)
        check("RNG_LOCK の後は元のモード（ALWAYS）に戻って再開", ext.keepalive_status()["mode"] == "ALWAYS"
              and len(pulses(states(log, since_ms=t_unlock))) >= 1)

        # ---- Bluetooth 切断（模擬: コントローラー種別を外す） ----
        dev.set_controller_mode(0)
        time.sleep(0.3)
        t_off = last_ms(log)
        time.sleep(4.0)
        st = ext.keepalive_status()
        check("Bluetooth 未接続なら入力しない", not pulses(states(log, since_ms=t_off + 100))
              and "Switch と未接続" in st["inhibit_reasons"], str(st["inhibit_reasons"]))
        dev.set_controller_mode(pabb2.CONTROLLER_NS1_PRO)
        time.sleep(3.0)
        check("つながり直したら再開", len(pulses(states(log, since_ms=t_off + 100))) >= 1)

        # ---- AUTO: 許可の間だけ、期限で止まる ----
        check("AUTO にする", ext.set_keepalive_mode("AUTO") == "OK")
        t_auto = last_ms(log)
        time.sleep(3.5)
        st = ext.keepalive_status()
        check("AUTO は許可がなければ入力しない", not pulses(states(log, since_ms=t_auto + 100))
              and "AutoNSW の許可なし・期限切れ" in st["inhibit_reasons"])
        ext.permit_auto(lease_s=4.0)
        t_perm = last_ms(log)
        time.sleep(4.2)
        n_in = len(pulses(states(log, since_ms=t_perm)))
        st = ext.keepalive_status()
        t_exp = last_ms(log)
        time.sleep(3.0)
        check("AUTO は許可の間だけ入力し、期限で止まる", n_in >= 1 and not st["auto_permitted"]
              and not pulses(states(log, since_ms=t_exp + 200)), f"許可中 {n_in} 回")

        # ---- PC のプログラム終了: ALWAYS は M5Stack だけで続ける ----
        ext.set_keepalive_mode("ALWAYS", user_explicit=True)
        dev.close()
        t_close = last_ms(log)
        time.sleep(6.0)
        n_alone = len(pulses(states(log, since_ms=t_close)))
        check("PC のプログラムが終わっても ALWAYS は続く", n_alone >= 2, f"{n_alone} 回")

        # ---- PA 接続時（拡張なしの PC）: 追加の入力をしない。通信が止まれば再開 ----
        pa = pabb2.PABotBase2(port=url, log=logs.append)
        pa.open()                                   # 拡張の取り決めをしない ＝ PA と同じ扱い
        t_pa = last_ms(log)
        for _ in range(10):
            pa.get_status()
            time.sleep(0.5)
        check("拡張なしの PC（PA）が通信中は入力しない", not pulses(states(log, since_ms=t_pa + 100)))
        pa.close()
        t_pa_end = last_ms(log)
        time.sleep(6.0)
        ps = pulses(states(log, since_ms=t_pa_end))
        # 数え始めは最後のパケット（最後の get_status、切断の約 0.5 秒前）。3000ms＋落ち着き 500ms − 500ms。
        check("PA の通信が止まって pc_idle_release_ms 後に再開", len(ps) >= 1 and ps[0][0] - t_pa_end >= 2900,
              f"{ps[0][0] - t_pa_end if ps else '-'}ms 後")

        # 後片付け（OFF に戻す）
        dev, ext = open_ext(url, logs)
        ext.set_keepalive_mode("OFF")
        t_off2 = last_ms(log)
        time.sleep(3.0)
        check("OFF に戻せば入力しない", not pulses(states(log, since_ms=t_off2 + 100)))
        dev.close()
    finally:
        proc.kill()
        proc.wait()

    # ---- 緊急停止中 ----
    log2 = os.path.join(tmp, "estop.log")
    proc, url = base.start_device(exe, log2, estop_after=3)
    base.install_serial_factory(url)
    try:
        dev, ext = open_ext(url, logs)
        dev.set_controller_mode(pabb2.CONTROLLER_NS1_PRO)
        ext.set_keepalive_settings(**FAST)
        ext.set_keepalive_mode("ALWAYS", user_explicit=True)
        for k in range(6):
            dev.send_state(100, pabb2.BTN["A"] if k % 2 == 0 else 0)
        ok = dev.wait_all(timeout=3)
        check("拡張モードでは捨てたコマンドを DROPPED で知らせる（PC は待ちを消せる）", ok)
        t_stop = last_ms(log2)
        time.sleep(5.0)
        st = ext.keepalive_status()
        check("緊急停止中は入力しない", not pulses(states(log2, since_ms=t_stop))
              and st["emergency_stop"] and "緊急停止中" in st["inhibit_reasons"], str(st["inhibit_reasons"]))
        dev.close()
    finally:
        proc.kill()
        proc.wait()

    n_ng = sum(1 for _, ok, _ in base.results if not ok)
    print(f"\n{len(base.results) - n_ng}/{len(base.results)} OK  (log: {tmp})")
    return 0 if n_ng == 0 else 1


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(2)
    sys.exit(main(sys.argv[1]))
