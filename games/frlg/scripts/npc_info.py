"""NPC・フラグの関係を調べるCLI。
例: python scripts/npc_info.py --map MAP_MT_MOON_B2F
    python scripts/npc_info.py --flag FLAG_HIDE_DOME_FOSSIL
    python scripts/npc_info.py --initial"""
import argparse, json, sqlite3, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from common.paths import DB_PATH

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--map"); ap.add_argument("--flag"); ap.add_argument("--initial", action="store_true")
    a = ap.parse_args()
    con = sqlite3.connect(DB_PATH); con.row_factory = sqlite3.Row
    if a.map:
        for r in con.execute("SELECT r.*, n.x, n.y FROM npc_relations r JOIN npcs n USING(map_id, npc_index) WHERE map_id=? ORDER BY npc_index", (a.map,)):
            print(f"#{r['npc_index']} ({r['x']},{r['y']}) {r['graphics_id']} 非表示フラグ={r['visibility_flag']} "
                  f"開始時非表示={bool(r['initially_hidden'])} スクリプト={r['script']}")
            eff = json.loads(r["effects"])
            for k, v in eff.items():
                print(f"    {k}: {v}")
        for r in con.execute("SELECT * FROM event_relations WHERE map_id=?", (a.map,)):
            if json.loads(r["effects"]):
                print(f"[{r['kind']}#{r['event_index']} ({r['x']},{r['y']})] {r['script']}: {r['effects']}")
        for r in con.execute("SELECT * FROM map_script_relations WHERE map_id=?", (a.map,)):
            print(f"[マップスクリプト] {r['script']}: {r['effects']}")
    if a.flag:
        r = con.execute("SELECT * FROM flag_relations WHERE flag=?", (a.flag,)).fetchone()
        print(dict(r) if r else "記録なし")
    if a.initial:
        print([r[0] for r in con.execute("SELECT flag FROM initial_flags ORDER BY flag")])

if __name__ == "__main__":
    main()
