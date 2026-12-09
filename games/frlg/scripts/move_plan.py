"""手持ちの技の組み合わせを、この先の強い相手（ジムリーダー・ライバル・サカキ）への効き目で見積もり、
これから覚える技を入れた「いちばん良い 4 つ」を出す。

  python scripts/move_plan.py                    # 手持ち全員（この先の相手は今のストーリーの位置から）
  python scripts/move_plan.py --beaten TRAINER_LEADER_LT_SURGE   # 倒した相手を足して見る
  python scripts/move_plan.py --tm MOVE_DIG       # わざマシンの技も候補に入れて見る（わざマシンは 1 回しか使えないので、
                                                  # 使うかどうかはユーザーに聞く）
2026-12-09 ユーザー「どの技を覚えさせておくのが1番ストーリー攻略に使えるかを考慮して育成して」
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from battle.brain import load_party  # noqa: E402
from battle.hm_plan import can_learn  # noqa: E402
from battle.moveplan import best_set, future_moves, score, upcoming  # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--beaten", nargs="*", default=[])
    ap.add_argument("--tm", nargs="*", default=[], help="候補に入れるわざマシンの技（MOVE_X）")
    ap.add_argument("--ahead", type=int, default=12, help="何レベル先まで覚える技を見るか")
    a = ap.parse_args(argv)
    tr = upcoming(a.beaten)
    print("この先の相手:", ", ".join(t.replace("TRAINER_", "") for t in tr))
    for p in load_party():
        now, _ = score(p, p["moves"], tr)
        fut = future_moves(p["species"], p["level"], p["level"] + a.ahead)
        tms = [m for m in a.tm if can_learn(p["species"], m)]
        s, best = best_set(p, list(p["moves"]) + [m for _, m in fut] + tms, tr)
        print(f"\n{p['species'][8:]} Lv{p['level']}  今の技 {[m[5:] for m in p['moves']]}  点 {now:.3f}")
        if fut:
            print("  これから覚える技: " + ", ".join(f"Lv{lv} {m[5:]}" for lv, m in fut))
        if best and set(best) != set(p["moves"]):
            print(f"  いちばん良い 4 つ: {[m[5:] for m in best]}  点 {s:.3f}")
        else:
            print("  今の技がいちばん良い")
    return 0


if __name__ == "__main__":
    sys.exit(main())
