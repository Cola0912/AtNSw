"""経路探索CLI。
例: python scripts/route.py MAP_PALLET_TOWN_PLAYERS_HOUSE_2F 4 6 MAP_PEWTER_CITY_POKEMON_CENTER_1F
    python scripts/route.py MAP_PALLET_TOWN 6 8 MAP_PALLET_TOWN --goal-xy 16 14 --in-map
オプション: --new-game --state STATE.json --surf --cut --rock-smash --run --npc block_all|block_unflagged|ignore --ignore-trainers --json OUT"""
import argparse, json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from navigation.world import World
from navigation.pathfind import find_route, find_path_in_map, State, Caps, Options, Costs

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("map"); ap.add_argument("x", type=int); ap.add_argument("y", type=int); ap.add_argument("goal_map")
    ap.add_argument("--goal-xy", type=int, nargs=2); ap.add_argument("--in-map", action="store_true")
    ap.add_argument("--elev", type=int, help="開始時の高さ（省略時は開始マスの高さ）")
    ap.add_argument("--surfing", action="store_true", help="波乗り中から開始")
    for f in ("surf", "cut", "rock-smash", "run"):
        ap.add_argument(f"--{f}", action="store_true")
    ap.add_argument("--npc", default="block_all"); ap.add_argument("--ignore-trainers", action="store_true")
    ap.add_argument("--costs", help='JSONでコスト上書き 例: {"encounter":5}')
    ap.add_argument("--new-game", action="store_true", help="ニューゲーム直後のフラグ・VARでNPC出現と座標イベントを判定")
    ap.add_argument("--state", help="GameState のJSONファイル（flags / vars / defeated_trainers）")
    ap.add_argument("--json")
    a = ap.parse_args()
    w = World()
    m = w.maps[a.map]
    elev = a.elev if a.elev is not None else int(m.elevation[a.y, a.x])
    caps = Caps(run=a.run, surf=a.surf, cut=a.cut, rock_smash=a.rock_smash)
    opts = Options(npc_policy=a.npc, ignore_trainers=a.ignore_trainers)
    if a.new_game or a.state:
        from navigation.gamestate import GameState
        gs = GameState.from_json(Path(a.state).read_text(encoding="utf-8")) if a.state else GameState.new_game()
        opts.npc_policy, opts.game_state = "state", gs
    costs = Costs(**json.loads(a.costs)) if a.costs else Costs()
    if a.in_map:
        r = find_path_in_map(w, a.map, (a.x, a.y), tuple(a.goal_xy), elev, a.surfing, costs, caps, opts)
    else:
        r = find_route(w, State(a.map, a.x, a.y, elev, a.surfing), a.goal_map, a.goal_xy, costs, caps, opts)
    if a.json:
        Path(a.json).write_text(json.dumps(r, ensure_ascii=False, indent=1), encoding="utf-8")
    if not r.get("found"):
        print("経路なし:", json.dumps({k: v for k, v in r.items() if k != "steps"}, ensure_ascii=False)); return 1
    print(f"コスト {r['cost']} / {r['num_steps']}手 / 展開 {r['expanded']}")
    print("経由マップ:", " → ".join(r["maps"]))
    for i in r["instructions"]:
        print(" ", i)
    for wv in r["coord_event_warnings"]:
        print("  [注意]", wv)
    return 0

if __name__ == "__main__":
    sys.exit(main())
