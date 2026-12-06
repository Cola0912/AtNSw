"""ヒトカゲ厳選（研究所でボールを選ぶ直前のレポートから）
python gensen.py [--trials N] [--min-spe 14]
各試行: ソフトリセット→(ランダム待ち)→つづきから→ヒトカゲ受取→つよさをみる→OCRで性格・素早さ判定。
結果は work/gensen.csv に追記。当たりで停止（リセットしない）。"""
import argparse, csv, os, random, time, datetime, cv2
import sys as _sys; from pathlib import Path as _Path; _sys.path.insert(0, str(_Path(__file__).resolve().parents[3] / "lib" / "autonsw"))  # lib/autonsw の pabb2・capture
from pabb2 import PABotBase2
from capture import Capture
from vision import small, is_dialog
from ocr import ocr
import walk
import digits

SPEED_UP = {"おくびょう", "せっかち", "むじゃき", "ようき"}
GOOD = {"おくびょう", "せっかち", "むじゃき"}   # ようきはとくこう↓なので除外
NATURES = ["がんばりや","さみしがり","ゆうかん","いじっぱり","やんちゃ","ずぶとい","すなお","のんき","わんぱく","のうてんき",
           "おくびょう","せっかち","まじめ","ようき","むじゃき","ひかえめ","おっとり","れいせい","てれや","うっかりや",
           "おだやか","おとなしい","なまいき","しんちょう","きまぐれ"]
HERE = os.path.dirname(os.path.abspath(__file__)); WORK = os.path.join(HERE, "..", "work")


def seq(d, toks):
    for t in toks:
        name, ms, rel = (t.split(":") + ["80", "300"])[:3]
        if name == "WAIT": d.send_state(int(ms), 0)
        else: d.press(*name.split("+"), ms=int(ms), release_ms=int(rel))
    d.wait_all(120)


def talk(d, cap, key="B", quiet=2.5, maxn=60):
    last = time.monotonic(); n = 0
    while n < maxn:
        if is_dialog(cap.frame(max_age=0.2)):
            last = time.monotonic(); d.press(key, ms=60, release_ms=200, wait=True); n += 1
        elif time.monotonic() - last > quiet: break
        else: time.sleep(0.1)


def is_title(f):
    m = small(f)[8:25, 100:240].reshape(-1, 3).mean(0)
    return m[2] > 200 and 50 < m[1] < 130 and m[0] < 60


def is_continue_menu(f):
    m = small(f)[100:500, 95:140].reshape(-1, 3).mean(0)
    return abs(m[0] - 131) < 25 and abs(m[1] - 78) < 25 and abs(m[2] - 71) < 25


def wait_for(cap, fn, timeout):
    t = time.monotonic() + timeout
    while time.monotonic() < t:
        if fn(cap.frame(max_age=0.2)): return True
        time.sleep(0.05)
    return False


def menu_row(f):
    """STARTメニューの▶の行（0=一番上）。見つからなければ-1"""
    best, row = 0, -1
    for i in range(7):
        y = 35 + 50 * i
        dark = (f[y:y + 25, 662:678].max(axis=2) < 110).mean()
        if 0.15 < dark < 0.85 and dark > best: best, row = dark, i
    return row if best > 0.15 else -1


_SMALL = str.maketrans("っゃゅょぁぃぅぇぉ", "つやゆよあいうえお")


def find_nature(lines):
    s = "".join(lines).translate(_SMALL)
    for n in NATURES:
        if n.translate(_SMALL) in s: return n
    return "?:" + s[:20]


def trial(d, cap, i, log):
    extra = random.randint(0, 3000)
    # ソフトリセット→タイトル（オレンジ帯を検出）→ランダム待ち→つづきから（紺背景を検出）→あらすじスキップ
    seq(d, ["A+B+PLUS+MINUS:300:300", "WAIT:5000", "PLUS:100:300"])
    if not wait_for(cap, is_title, 15):
        return {"err": "title not found"}
    seq(d, [f"WAIT:{500 + extra}", "PLUS:100:300"])
    if not wait_for(cap, is_continue_menu, 8):
        return {"err": "continue menu not found"}
    seq(d, ["WAIT:300", "A:80:300", "WAIT:2500", "B:80:300", "WAIT:3000"])
    r = walk.run(["D1", "R4"], None, d, cap, log=lambda *a: None)
    if any(x[2] != "ok" for x in r):
        return {"err": f"walk {r}"}
    seq(d, ["UP:50:300", "A:80:900", "A:80:900", "A:80:1200"])
    talk(d, cap, "B", quiet=3)
    seq(d, ["PLUS:80:800"])
    row = menu_row(small(cap.frame()))
    if row < 0:
        return {"err": "start menu not found"}
    seq(d, [f"UP:80:200"] * row + ["A:80:1500", "A:80:700", "A:80:1500"])
    f1 = small(cap.frame()); nat = find_nature(ocr(f1, (110, 390, 840, 475)))
    seq(d, ["RIGHT:80:1000"])
    f2 = small(cap.frame())
    stats = {}
    for k, y in (("atk", 125), ("def", 167), ("spa", 209), ("spd", 251), ("spe", 293)):
        t = digits.read(f2[y + 5:y + 40, 745:865])
        stats[k] = int(t) if t.isdigit() else (12 if t == "1?" else -1)  # 2の手本が無いので1?は12とみなす
    cv2.imwrite(os.path.join(WORK, "gensen_last1.png"), f1); cv2.imwrite(os.path.join(WORK, "gensen_last2.png"), f2)
    return {"nature": nat, "extra": extra, **stats}


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--trials", type=int, default=1); ap.add_argument("--min-spe", type=int, default=14)
    a = ap.parse_args()
    cap = Capture(); d = PABotBase2("COM4", log=lambda *x: None); d.open(); assert d.wait_connected(10)
    path = os.path.join(WORK, "gensen.csv"); new = not os.path.exists(path)
    try:
        for i in range(a.trials):
            t0 = time.monotonic()
            res = trial(d, cap, i, print)
            res["sec"] = round(time.monotonic() - t0, 1); res["t"] = datetime.datetime.now().isoformat(timespec="seconds")
            hit = res.get("nature") in GOOD and res.get("spe", 0) >= a.min_spe
            res["hit"] = hit
            print(i + 1, res, flush=True)
            with open(path, "a", newline="", encoding="utf-8") as fp:
                w = csv.DictWriter(fp, fieldnames=["t", "nature", "atk", "def", "spa", "spd", "spe", "extra", "sec", "hit", "err"])
                if new: w.writeheader(); new = False
                w.writerow(res)
            if hit:
                cv2.imwrite(os.path.join(WORK, f"gensen_HIT_{res['t'].replace(':','')}.png"), small(cap.frame()))
                print("HIT! 停止します"); break
    finally:
        d.close(); cap.close()


if __name__ == "__main__":
    main()
