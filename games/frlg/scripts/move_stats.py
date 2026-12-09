"""技ごとの成績（当たった割合・急所・倒した割合・削った HP）を表にする。

  python scripts/move_stats.py                 # 全部
  python scripts/move_stats.py CHARMELEON      # そのポケモンだけ（SPECIES_ は省いてよい）

当たり外れは logs/ocr_stream.jsonl（画面の文の記録。前の戦闘から全部）、削った HP と見積もりとの差は
logs/move_log.jsonl（2026-12-09 から Runner が書く）から数える。
2026-12-09 ユーザー「戦闘時のログを残して、技が有用だったかどうかを記録しよう」
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from battle.move_log import from_stream, summarize  # noqa: E402
from common.paths import LOGS  # noqa: E402


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    want = ("SPECIES_" + argv[0].upper().replace("SPECIES_", "")) if argv else None
    stream = LOGS / "ocr_stream.jsonl"
    uses = from_stream(stream.open(encoding="utf-8")) if stream.exists() else []
    live = []
    ml = LOGS / "move_log.jsonl"
    if ml.exists():
        for ln in ml.open(encoding="utf-8"):
            try:
                live.append(json.loads(ln))
            except Exception:
                pass
    hit = summarize(uses)
    dmg = summarize([u for u in live if u.get("used")])
    print("ポケモン        技               回数  当たり(表)    急所  倒した  威力 | 記録あり 削ったHP 見積もりの真ん中")
    rows = sorted(hit.items(), key=lambda kv: (str(kv[0][0]), -kv[1]["n"]))
    for (sp, mv), a in rows:
        if want and sp != want:
            continue
        d = dmg.get((sp, mv)) or {}
        est = [((u.get("est") or {}).get("min", 0) + (u.get("est") or {}).get("max", 0)) / 2
               for u in live if (u.get("species"), u.get("move")) == (sp, mv) and u.get("est") and u["est"].get("min") is not None]
        exp = f"{a['acc_table']:.2f}" if a["acc_table"] else " -- "
        print(f"{str(sp)[8:]:<15} {str(mv)[5:]:<16} {a['n']:>4}  {a['hit_rate']:.2f}({exp})  {a['crit']:>4}  {a['ko_rate']:.2f}  "
              f"{str(a['power'] or '-'):>4} | {d.get('n', 0):>6}  {str(d.get('dmg_mean') or '-'):>7}  "
              f"{(sum(est) / len(est)) if est else '-'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
