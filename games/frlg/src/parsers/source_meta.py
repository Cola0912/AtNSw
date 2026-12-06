"""取得元リポジトリのメタデータ（コミット・取得日時・ライセンス・対象版）を記録する"""
import datetime
import subprocess
from pathlib import Path

from common.paths import PFR


def git_info(repo: Path) -> dict:
    def g(*args):
        return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True).stdout.strip()
    return {
        "remote": g("config", "--get", "remote.origin.url"),
        "commit": g("rev-parse", "HEAD"),
        "commit_date": g("log", "-1", "--format=%cI"),
    }


def pokefirered_meta() -> dict:
    info = git_info(PFR)
    lic = [p.name for p in PFR.glob("LICENSE*")]
    builds = {}
    for p in sorted(PFR.glob("*.sha1")):
        builds[p.stem] = p.read_text().split()[0]
    return {
        "name": "pret/pokefirered",
        **info,
        "retrieved_at": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
        "license": ", ".join(lic) if lic else "LICENSEファイルなし（ゲーム由来素材を含むため再配布不可として扱う）",
        "target_language": "English（README: decompilation of English Pokémon FireRed and LeafGreen）",
        "target_builds": builds,   # firered / leafgreen / rev1 / switch(REVISION 10) のSHA1
        "notes": "日本語版はこのリポジトリの対象外。日本語版・Switch日本語版との一致は未検証。",
    }
