"""Cache two public BSS listing pages; keep the IDs stable for reproducibility."""
import json
import time
import requests
from pathlib import Path

out = Path(__file__).resolve().parent
fmt = "gen9championsbssregmd"
base = "https://replay.pokemonshowdown.com"
def fetch(url):
    for attempt in range(3):
        try:
            with requests.get(url, timeout=15) as response:
                response.raise_for_status()
                return response.json()
        except OSError:
            if attempt == 2:
                raise
            time.sleep(1+attempt)

manifest = out / "ids.json"
if not manifest.exists():
    ids = {}
    for page in [1,2]:
        for row in fetch(f"{base}/search.json?format={fmt}" + ("" if page==1 else f"&page={page}")):
            if not row["private"] and row["id"].startswith(fmt+"-"):
                ids[row["id"]] = True
    manifest.write_text(json.dumps(list(ids)), encoding="utf-8")
cache = out / "logs"
cache.mkdir(exist_ok=True)
for key in json.loads(manifest.read_text()):
    path = cache / (key+".json")
    if path.exists():
        continue
    data = fetch(f"{base}/{key}.json")
    assert data["id"] == key and data["formatid"] == fmt
    path.write_text(json.dumps({k:data[k] for k in ["id","formatid","players","log"]}), encoding="utf-8")
print(len(list(cache.glob("*.json"))),"cached")

