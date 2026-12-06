"""マップビューア起動。--selftest で画面を作って経路計算・全レイヤ描画を行い終了する"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from viewer.app import main

if __name__ == "__main__":
    ok = main(selftest="--selftest" in sys.argv)
    if "--selftest" in sys.argv:
        print("selftest", "OK" if ok else "NG"); sys.exit(0 if ok else 1)
