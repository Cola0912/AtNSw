"""実行中の自動操作（ev_train など）に停止を予約する。区切りのよいところ（フィールドで戦闘外。戦闘・回復のあと）で止まる。

  python scripts/request_stop.py "コードを変えたので止める"     # 予約する
  python scripts/request_stop.py --cancel                        # 予約を取り消す
  python scripts/request_stop.py --status                        # 予約があるか

予約は logs/stop_request.json。止まったときに自動操作がこのファイルを消す（次の起動にはもちこさない）。
ボタンは押さない（COM4 に触らない）。2026-12-06 ユーザーの指示（プログラムを変えるたびに止めどきを待つのが大変）
"""
import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from controller.runner import stop_request_path  # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("reason", nargs="?", default="")
    ap.add_argument("--cancel", action="store_true")
    ap.add_argument("--status", action="store_true")
    ap.add_argument("--dry", action="store_true", help="DRY_RUN の実行に予約する")
    a = ap.parse_args(argv)
    p = stop_request_path(a.dry)
    if a.status:
        print(p.read_text(encoding="utf-8") if p.exists() else "予約なし")
        return 0
    if a.cancel:
        p.unlink(missing_ok=True)
        print("予約を取り消した")
        return 0
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"t": time.strftime("%Y-%m-%d %H:%M:%S"), "reason": a.reason}, ensure_ascii=False),
                 encoding="utf-8")
    print(f"停止を予約した（{p}）。フィールドで戦闘外になったら止まる")
    return 0


if __name__ == "__main__":
    sys.exit(main())
