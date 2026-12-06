"""ブラウザーの停止・再開ボタンの中身（debug_server から呼ぶ）。2026-12-06 ユーザーの指示。

- 停止: すぐには止めず、停止予約（logs/stop_request.json）を置く。自動操作がフィールドで戦闘外のときに止まる
- 再開: 前回の起動（logs/last_run.json。ev_train が実機で始めるときに書く）と同じ指定で、止まった位置
  （logs/last_pos.json）から ev_train を始める。自動操作が動いているあいだは始めない
- ボタンは押さない（COM4 には ev_train だけが触る）
"""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOGS = ROOT / "logs"
STOP_REQ = LOGS / "stop_request.json"          # controller.runner.stop_request_path(False) と同じ
LAST_RUN = LOGS / "last_run.json"
LAST_POS = LOGS / "last_pos.json"
CURRENT = LOGS / "current_run.json"            # いまの（最後に始めた）実行のログ
ONE_SHOT = {"--pc-first", "--heal-first"}      # 再開のときには付けない（始めるときだけの指示）


def running():
    """動いている ev_train（実機）のプロセス [(pid, コマンドライン)]"""
    if os.name != "nt":
        return []
    cmd = ("Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" | "
           "Where-Object { $_.CommandLine -match 'ev_train' -and $_.CommandLine -match '--real' } | "
           "ForEach-Object { \"$($_.ProcessId)`t$($_.CommandLine)\" }")
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-Command", cmd], capture_output=True, text=True,
                             timeout=15, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    res = []
    for line in out.splitlines():
        if "\t" in line:
            pid, cl = line.split("\t", 1)
            res.append((int(pid), cl))
    return res


def request_stop(reason=""):
    LOGS.mkdir(parents=True, exist_ok=True)
    STOP_REQ.write_text(json.dumps({"t": time.strftime("%Y-%m-%d %H:%M:%S"), "reason": reason}, ensure_ascii=False),
                        encoding="utf-8")


def cancel_stop():
    STOP_REQ.unlink(missing_ok=True)


def _read(p):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def resume_argv(last_run, last_pos, facing="DOWN"):
    """前回の指定から、再開の指定を作る。--start を止まった位置に、始めるときだけの指示は外す"""
    argv = list(last_run["argv"])
    out, i = [], 0
    while i < len(argv):
        x = argv[i]
        if x in ONE_SHOT:
            i += 1
            continue
        if x in ("--start", "--where") and i + 1 < len(argv):
            i += 2
            continue
        out.append(x)
        i += 1
    if last_pos and last_pos.get("map"):
        out += ["--where", last_pos["map"], "--start", f"{last_pos['map']},{last_pos['x']},{last_pos['y']},{facing}"]
    return out


def status():
    procs = running()
    return {"running": bool(procs), "pids": [p for p, _ in procs], "stop_requested": STOP_REQ.exists(),
            "stop_request": _read(STOP_REQ), "last_run": _read(LAST_RUN), "last_pos": _read(LAST_POS),
            "current": _read(CURRENT)}


def resume():
    """再開。(ok, 説明)"""
    if running():
        return False, "自動操作が動いている（止まってから再開する）"
    last = _read(LAST_RUN)
    if not last or not last.get("argv"):
        return False, "前回の起動の記録（logs/last_run.json）が無い"
    argv = resume_argv(last, _read(LAST_POS))
    cancel_stop()                     # 古い予約で、始めてすぐ止まらないように
    stamp = time.strftime("%Y%m%d_%H%M%S")
    log = LOGS / f"real_ev_train_web_{stamp}.txt"
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    flags = 0
    if os.name == "nt":
        # 配信サーバーを止めても自動操作は止まらないよう、別のプロセスグループで、窓を出さずに始める
        flags = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
    with log.open("w", encoding="utf-8") as f:
        p = subprocess.Popen([sys.executable, str(ROOT / "scripts" / "ev_train.py"), *argv], cwd=str(ROOT),
                             stdout=f, stderr=subprocess.STDOUT, env=env, creationflags=flags)
    CURRENT.write_text(json.dumps({"pid": p.pid, "log": str(log), "argv": argv, "t": time.strftime("%Y-%m-%d %H:%M:%S"),
                                   "by": "ブラウザーの再開ボタン"}, ensure_ascii=False), encoding="utf-8")
    return True, f"再開した（pid {p.pid}、ログ {log.name}）"
