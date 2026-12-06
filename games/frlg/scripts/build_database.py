"""全マップのデータベース・JSON・NumPy・CSVを生成する: python scripts/build_database.py"""
import json, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from common.paths import LOGS
from database.build import build

if __name__ == "__main__":
    t = time.time()
    LOGS.mkdir(exist_ok=True)
    s = build()
    s["seconds"] = round(time.time() - t, 1)
    (LOGS / "build_database.json").write_text(json.dumps(s, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print("完了", s["seconds"], "秒")
