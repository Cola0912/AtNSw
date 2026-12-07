"""AutoNSW 拡張ファーム（M5Stack GRAY）の実機の確かめ

書き込んだ後に、PC から次を順に確かめる（firmware/m5stack-pabb2/docs/実機確認手順.md の 3〜5）。
  1. pabb2 でつながり、機器名・版・拡張の取り決め（スリープ防止・診断）が返る
  2. コントローラーの種類（NS1 の Pro コントローラー）
  3. Switch との接続の段階（診断）。--wait で操作できる（READY）まで待つ
  4. --watch で診断を 1 秒ごとに表示（再接続・送る間隔・未知のサブコマンドを見る）
  5. --stick で右スティックをわずかに倒す（FRLG で画面に影響しないと確かめた入力。他のゲームの画面では使わない）

使い方:
  python firmware/m5stack-pabb2/tools/hw_check.py --port COM4
  python firmware/m5stack-pabb2/tools/hw_check.py --port COM4 --set-pro --wait 120 --watch 30

注意:
  - FRLG の自動操作（games/frlg/scripts/ev_train.py）が動いている間は COM4 を開かない。動いていたら何もせずに終わる。
  - Pokémon Automation など、ほかに COM4 を開いているものは閉じておく。
  - ペアリングを消す操作（PA の Reset Ctrl. を Shift を押しながら）はこの道具ではしない。
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.normpath(os.path.join(HERE, "..", "..", "..", "lib", "autonsw")))

import m5stack_ext  # noqa: E402
import pabb2  # noqa: E402

BLOCKING_SCRIPTS = ("ev_train.py",)


def automation_running() -> list[str]:
    """COM4 を使う自動操作が動いていないか（Windows のプロセスの一覧から探す）。"""
    if os.name != "nt":
        return []
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "Get-CimInstance Win32_Process | Where-Object { $_.CommandLine } | "
             "ForEach-Object { $_.CommandLine }"],
            capture_output=True, text=True, timeout=30, encoding="utf-8", errors="replace").stdout
    except Exception as e:  # noqa: BLE001
        raise SystemExit(f"NG: プロセスの一覧を取れませんでした（{e}）。安全のため COM4 を開きません。")
    return [line.strip() for line in out.splitlines() if any(s in line for s in BLOCKING_SCRIPTS)]


def show_diag(d: dict | None, short: bool = False):
    if d is None:
        print("  診断: このファームは返さない")
        return
    if short:
        print(f"  {d['uptime_s']:8.1f}s {d['bt_state']:<12} lights={d['player_lights']:#04x} "
              f"mode={d['input_mode']} 接続={d['connects']} 切断={d['disconnects']} "
              f"再接続={d['reconnect_attempts']}/{d['reconnect_failures']}失敗 "
              f"0x30={d['input_reports']} 0x21={d['replies_sent']} "
              f"間隔最大={d['report_gap_max_ms']:.1f}ms >30ms={d['report_gaps_over_30ms']} "
              f"未知={d['unknown_subcommands']}")
        return
    print(f"  段階: {d['bt_state']}（{d['bt_state_text']}）")
    print(f"  ペアリング済み={d['paired']}  見つけてもらえる={d['discoverable']}  "
          f"プレイヤーランプ={d['player_lights']:#04x}  入力の形式={d['input_mode']}")
    print(f"  Switch が機器情報を聞いた={d['device_info_queried']}  IMU={d['imu_enabled']}  "
          f"振動={d['vibration_enabled']}")
    print(f"  接続 {d['connects']} 回・切断 {d['disconnects']} 回（最後の切断の理由 {d['last_disconnect_reason']:#04x}）・"
          f"つなぎに行った {d['reconnect_attempts']} 回（失敗 {d['reconnect_failures']}、最後の結果 {d['last_connect_status']:#04x}）")
    print(f"  送った 0x30={d['input_reports']}  0x21={d['replies_sent']}（溢れ {d['replies_dropped']}）  "
          f"サブコマンド {d['subcommands']}（未知 {d['unknown_subcommands']}、最後の未知 {d['last_unknown_subcommand']:#04x}）")
    print(f"  0x30 の間隔の最大 {d['report_gap_max_ms']:.1f}ms・30ms 超え {d['report_gaps_over_30ms']} 回")
    print(f"  起動から {d['uptime_s']:.1f}s・空きメモリ {d['free_heap']}（最小 {d['min_free_heap']}）")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", default="COM4")
    ap.add_argument("--set-pro", action="store_true", help="種類が NS1 Pro でなければ NS1 Pro にする（ペアリング待ちに入る）")
    ap.add_argument("--wait", type=float, default=0, help="操作できる（READY）まで待つ秒数")
    ap.add_argument("--watch", type=float, default=0, help="診断を 1 秒ごとに表示する秒数")
    ap.add_argument("--stick", action="store_true", help="右スティックをわずかに倒す（FRLG の画面でだけ使う）")
    a = ap.parse_args()

    running = automation_running()
    if running:
        print("NG: 自動操作が動いているので COM4 を開きません:")
        for line in running:
            print("   ", line[:200])
        return 2

    dev = pabb2.PABotBase2(a.port, verbose=False)
    dev.open()
    ok = True
    try:
        i = dev.info
        print(f"[1] 機器: '{i.name}' fw={i.firmware} protocol={i.protocol} id={i.device_id:#x} "
              f"種類={[hex(c) for c in i.controllers]} キュー={i.cq_capacity}")
        ext = m5stack_ext.M5StackExt.attach(dev)
        if ext is None:
            print("    拡張なし（公式ファーム、または取り決めに失敗）")
        else:
            caps = []
            if ext.capabilities & m5stack_ext.CAP_KEEPALIVE:
                caps.append("スリープ防止")
            if ext.capabilities & m5stack_ext.CAP_DIAGNOSTICS:
                caps.append("診断")
            print(f"    拡張: 版 {ext.version}・機能 {caps}")

        mode = dev.read_controller_mode()
        print(f"[2] 種類: {mode:#x}" + ("（NS1 Pro）" if mode == pabb2.CONTROLLER_NS1_PRO else "（NS1 Pro ではない）"))
        if mode != pabb2.CONTROLLER_NS1_PRO:
            if a.set_pro:
                dev.set_controller_mode(pabb2.CONTROLLER_NS1_PRO)
                time.sleep(0.5)
                print(f"    NS1 Pro にした → {dev.read_controller_mode():#x}")
            else:
                print("    --set-pro で NS1 Pro にできる")

        st = dev.get_status()
        print(f"[3] 状態: connected={st['connected']} ready={st['ready']} paired={st['paired']} "
              f"lights={st['player_lights']:#04x}")
        if ext:
            show_diag(ext.diagnostics())

        if a.wait > 0:
            print(f"    操作できるまで最大 {a.wait:.0f} 秒待つ（未ペアリングなら Switch の「持ちかた/順番を変える」を開く）")
            if dev.wait_connected(a.wait):
                print("    OK: 操作できる")
            else:
                print("    NG: 時間内に操作できる状態にならなかった")
                ok = False
            if ext:
                show_diag(ext.diagnostics())

        if a.watch > 0 and ext:
            print(f"[4] 診断を {a.watch:.0f} 秒表示")
            end = time.monotonic() + a.watch
            while time.monotonic() < end:
                show_diag(ext.diagnostics(), short=True)
                time.sleep(1.0)

        if a.stick:
            st = dev.get_status()
            if not (st["connected"] and st["ready"]):
                print("[5] つながっていないのでスティックの確認をしない")
                ok = False
            else:
                # m5stack_ext.KEEPALIVE_PROFILES["frlg"] と同じ（右に 614/2047・60ms）
                x = 0x800 + 614
                dev.send_state(60, rx=x, ry=0x800)
                dev.send_state(60)
                done = dev.wait_all(5)
                print(f"[5] 右スティックをわずかに倒した: {'OK' if done else 'NG（実行の完了が返らない）'}")
                ok = ok and done
    finally:
        dev.close()
    print("結果:", "OK" if ok else "NG あり")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
