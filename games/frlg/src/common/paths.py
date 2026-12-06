"""プロジェクト内のパス定義（外部由来データと自作コードを分離）"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]          # games/frlg/
REPO = ROOT.parents[1]                              # リポジトリの最上位（AutoNSW/）
LIB_AUTONSW = REPO / "lib" / "autonsw"              # 共通のコントローラ（pabb2）・映像（capture）
EXTERNAL = REPO / "external"                        # 外部のもの（PA・ref など。リポジトリに含めない）
WORK = REPO / "work"                                # 実機の撮影画像などの作業用（リポジトリに含めない）
SOURCES = ROOT / "sources"
PFR = SOURCES / "pokefirered"                       # pret/pokefirered（主データソース）
DATA = ROOT / "data"
RAW = DATA / "raw"
PROCESSED = DATA / "processed"
MAPS_IMG = DATA / "maps"
TEMPLATES = DATA / "templates"
DB_DIR = DATA / "database"
DB_PATH = DB_DIR / "frlg_maps.sqlite"
LOGS = ROOT / "logs"

UNKNOWN = "UNKNOWN"   # 推測で補完しない値はこれで表す
