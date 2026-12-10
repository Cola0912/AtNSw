"""任意コード実行（日本語版 FR のメインルート）のドナーを調べる。

pomeg-letterbombers/ace-setup-tools（MIT、© 2025 Luong Truong）の species-word-finder・adjustment-calc を
Python に書き直したもの。表（言葉の番号・バグポケモンの番号）はゲーム由来なので data/research/ace/ に置き、
リポジトリには入れない。

ドナーになれる条件:
  - PID % 24 が 6,7,12,13,18,19（経験値で合わせる）か 8,22（努力値で合わせる）
  - 暗号のかぎ k = (PID ^ TID) & 0xFFFF として、ACE を起こせるバグポケモンの番号 s について s ^ k がメールの言葉の番号
メールで種族を書き換えるとチェックサムがずれるので、別の言葉（チェックサムの言葉）で戻す。そのために
前もって経験値（または努力値 2 つ）を決まった値にしておく。

  python scripts/ace_donor.py --pid 0x12345678 [--tid 36768] [--species 123] [--exp 1000]
"""
import argparse
import csv
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from common.paths import DATA  # noqa: E402

ACE = DATA / "research" / "ace"
TID = 36768
EV_ORDERS = {8, 22}
EXP_ORDERS = {6, 7, 12, 13, 18, 19}
STORAGE = 0x0202924C        # GBA 版の gPokemonStoragePtr の先（入口のボックスの位置の目安。Switch 版は未確認）
UNLOCKABLE_GROUPS = {0x0, 0x11, 0x12, 0x13, 0x15}


def species_index(name):
    """SPECIES_X の内部番号（pokefirered の include/constants/species.h）"""
    import re
    src = ROOT / "sources" / "pokefirered" / "include" / "constants" / "species.h"
    m = re.search(rf"#define {name}\s+(\d+)", src.read_text(encoding="utf-8"))
    return int(m.group(1))


def load_words(unlockable=False):
    out = {}
    with open(ACE / "JPN_EasyChatSystem.csv", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            i = int(row["Index"], 16)
            if not unlockable and (i >> 9) in UNLOCKABLE_GROUPS:
                continue
            out[i] = (row["Group"], row["Word"])
    return out


def load_species():
    with open(ACE / "FireRed_Species.csv", encoding="utf-8") as f:
        return {int(r["Index"], 16): int(r["Entrypoint"], 16) for r in csv.DictReader(f)}


def adjust_type(pid):
    m = (pid & 0xFFFFFFFF) % 24
    return "exp" if m in EXP_ORDERS else "ev" if m in EV_ORDERS else None


def species_words(pid, tid=TID, words=None, species=None):
    """(バグポケモンの番号, 言葉の番号) の一覧。ドナーになれなければ空"""
    if adjust_type(pid) is None:
        return []
    words = words if words is not None else load_words()
    species = species if species is not None else load_species()
    k = (pid ^ tid) & 0xFFFF
    return [(s, s ^ k) for s in species if (s ^ k) in words]


def box_of(entry):
    off = (entry & 0x0203FFFF) - (STORAGE + 4 + 124)
    return off // 80 // 30 + 1, off // 80 % 30 + 1


def adjustment(kind, key, old, new, word, exp=0):
    a = (max(old, new) - min(old, new) + (word ^ key)) & 0xFFFF
    if kind == "exp":
        while a < exp:
            a += 0x10000
        return a
    return (a & 0xFF, (a >> 8) & 0xFF)


def best_checksum(kind, key, old, new, exp=0, words=None):
    words = words if words is not None else load_words()
    best = None
    for w in words:
        v = adjustment(kind, key, old, new, w, exp)
        score = v if kind == "exp" else sum(v)
        if best is None or score < best[0]:
            best = (score, w, v)
    return best[1], best[2]


def exp_at(level, growth="GROWTH_MEDIUM_FAST"):
    """レベル level のちょうどの経験値（pokefirered の gExperienceTables と同じ式）"""
    n = level
    if growth == "GROWTH_MEDIUM_FAST":
        return n ** 3
    if growth == "GROWTH_MEDIUM_SLOW":
        return 6 * n ** 3 // 5 - 15 * n ** 2 + 100 * n - 140 if n > 1 else 0
    if growth == "GROWTH_FAST":
        return 4 * n ** 3 // 5
    if growth == "GROWTH_SLOW":
        return 5 * n ** 3 // 4
    raise ValueError(growth)


def plan(pid, old_species, level, growth="GROWTH_MEDIUM_FAST", tid=TID, words=None, species=None):
    """ふしぎなアメ（経験値）かドーピング薬（努力値、10 ずつ・100 まで）だけで合わせられる案。無ければ None。
    返り値: {"glitch", "entry_box", "species_word", "checksum_word", "kind", "candies"/"evs", "exp"}。
    入口のボックスが後ろの案（空けるボックスが少ない）・手間の少ない案を先に。
    合わせる値 a = (種族の差 + (チェックサムの言葉 ^ かぎ)) & 0xFFFF なので、a の候補から言葉を逆に出す"""
    words = words if words is not None else load_words()
    species = species if species is not None else load_species()
    kind = adjust_type(pid)
    if kind is None:
        return None
    key = (pid ^ tid) & 0xFFFF
    if kind == "exp":
        goals = [(exp_at(lv, growth) & 0xFFFF, lv - level, {"candies": lv - level, "to_level": lv,
                                                            "exp": exp_at(lv, growth)}) for lv in range(level + 1, 101)]
    else:
        goals = [(e1 | e2 << 8, (e1 + e2) // 10, {"evs": (e1, e2)}) for e1 in range(0, 101, 10) for e2 in range(0, 101, 10)]
    cands = []
    for s_, w in species_words(pid, tid, words, species):
        diff = max(old_species, s_) - min(old_species, s_)
        for a, cost, extra in goals:
            cw = ((a - diff) & 0xFFFF) ^ key
            if cw in words:
                cands.append(dict({"glitch": s_, "entry_box": box_of(species[s_]), "species_word": w,
                                   "checksum_word": cw, "kind": kind, "cost": cost}, **extra))
    if not cands:
        return None
    cands.sort(key=lambda c: (-c["entry_box"][0], c["cost"]))
    return cands[0]


def report(pid, tid=TID, species=None, exp=0):
    words = load_words()
    kind = adjust_type(pid)
    key = (pid ^ tid) & 0xFFFF
    print(f"PID {pid:#010x}  並び {pid % 24}  かぎ {key:#06x}  合わせ方 {kind or 'なし（ドナーにならない）'}")
    res = species_words(pid, tid, words)
    for s, w in res:
        line = f"  バグ {s:#06x}  入口 ボックス{box_of(load_species()[s])}  言葉 {w:#06x} {words[w][0]}/{words[w][1]}"
        if species is not None and kind:
            cw, v = best_checksum(kind, key, species, s, exp, words)
            line += f"  チェックサムの言葉 {words[cw][1]}（{cw:#06x}）→ {'経験値 ' + str(v) if kind == 'exp' else '努力値 ' + str(v)}"
        print(line)
    return res


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--pid", required=True, type=lambda s: int(s, 0))
    ap.add_argument("--tid", type=int, default=TID)
    ap.add_argument("--species", type=lambda s: int(s, 0), help="ドナーの種族の番号（内部）")
    ap.add_argument("--exp", type=int, default=0, help="ドナーの今の経験値（経験値で合わせるとき）")
    a = ap.parse_args(argv)
    report(a.pid, a.tid, a.species, a.exp)


if __name__ == "__main__":
    main()
