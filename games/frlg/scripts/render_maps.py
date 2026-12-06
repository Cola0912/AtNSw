"""全マップ画像・認識テンプレート・接続結合画像を生成する。
使い方: python scripts/render_maps.py [MAP_ID ...]"""
import json, sqlite3, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from common.paths import DB_PATH, MAPS_IMG, TEMPLATES, PROCESSED, LOGS
from parsers.maps import load_maps
from parsers.tilesets import load_tilesets
from rendering.render import render_all, stitch_connected, MetatileRenderer, _save

def main(argv):
    t0 = time.time()
    maps = load_maps(); ts = load_tilesets()
    only = set(argv) or None
    st = render_all(maps, ts, PROCESSED / "npy", DB_PATH, MAPS_IMG, TEMPLATES, only=only)
    if not only:
        con = sqlite3.connect(DB_PATH)
        mr = MetatileRenderer(ts)
        done, groups, variants = set(), [], []
        for mid, m in maps.items():
            if mid in done or m.layout is None or m.layout.grid is None:
                continue
            n = con.execute("select count(*) from map_connections where map_id=?", (mid,)).fetchone()[0]
            if n == 0:
                continue
            img, pl = stitch_connected(maps, mr, mid, con)
            new = set(pl) - done
            if len(new) * 2 < len(pl):
                # 既出グループとほぼ重なる = 一方向接続の別版マップ（例: SAFFRON_CITY と SAFFRON_CITY_CONNECTION）
                variants.append({"map": mid, "new_maps": sorted(new), "overlaps": len(pl) - len(new)})
                done |= new
                continue
            done |= set(pl)
            name = f"world_{len(groups):02d}_{mid}"
            _save(MAPS_IMG / "_stitched" / f"{name}.png", img)
            (MAPS_IMG / "_stitched" / f"{name}.json").write_text(json.dumps(pl, indent=1), encoding="utf-8")
            groups.append({"name": name, "maps": len(pl), "size_px": [img.shape[1], img.shape[0]]})
        st["stitched"] = groups
        st["stitch_variants"] = variants
        st["images"] += len(groups)
    st["seconds"] = round(time.time() - t0, 1)
    LOGS.mkdir(exist_ok=True)
    (LOGS / "render_maps.json").write_text(json.dumps(st, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: v for k, v in st.items() if k != "failed"}, ensure_ascii=False)[:1500])
    print("失敗:", len(st["failed"]), st["failed"][:5])

if __name__ == "__main__":
    main(sys.argv[1:])
