"""もらうポケモン（ラプラスなど）の色違いを、乱数調整で自動で狙う（実機）。

2026-12-09 ユーザー「同じようなシステムを組み込んでこのまま自動で乱数調整で狙ってほしい」。
流れは Pokémon Automation の Gift RNG（MIT、external/ref/frlg_rng）と同じ考え方で、自前で書いた:
  1. ホームでゲームを終了 → 起動 → ユーザーを選ぶ → 起動の黒い画面でホームに戻る（ここまでは時間を問わない）
  2. ホームで A（ゲームに戻る）→ タイトルで決まった ms だけ待って A を 3 秒押す（初期シードが決まる）
  3. つづきからの画面で決まったフレームだけ待って A → B（前回までのあらすじを飛ばす）
  4. ゲームの中で決まった時間だけ待ち、研究員の話を進めて受け取る（ラプラス: A 3 回 → 待つ → A で受け取る → B で名前を付けない）
  5. 手持ちの最後のポケモンの つよさをみる で、性格と色違いの星（GBA 座標 106,40 の黄色い 8x8）を見る
  6. 色違いで性格が合えばレポートを書く。違えば、性格・性別から当たった消費の見当をつけてゲーム内の補正を直し、1 に戻る
  2〜4 は M5Stack のコマンドの列（押す ms・離す ms）でまとめて送るので、PC 側の待ちのぶれが入らない。

前提: autoplay を止めてある（COM4 を開くのはこのスクリプトだけ）。研究員の方を向いて立ち、レポートを書いてある
（--save-first で書く）。手持ちに空きがある（受け取ったポケモンを手持ちの最後で調べる）。

  python scripts/rng_gift.py --target lapras --plan            # 目標の候補と待ち時間を出すだけ（実機に触らない）
  python scripts/rng_gift.py --target lapras --probe           # ホーム → 終了 → 起動 → ホーム まで試し、画面を撮る
  python scripts/rng_gift.py --target lapras --save-first --resets 30
"""
import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import cv2  # noqa: E402
import numpy as np  # noqa: E402

from common.paths import DATA, LOGS  # noqa: E402
from rng import frlg  # noqa: E402

GIFTS = {
    # name: 種類・性別の割合・狙う性格・個体値の下限 (H,A,B,C,D,S)・受け取る前の A の回数・受け取りの固定の時間 ms・最小のゲーム内の時間 ms
    # ラプラス: 波乗り・冷凍ビームなど特殊技で戦う → ひかえめ（特攻↑攻撃↓）・れいせい（特攻↑素早さ↓）
    "lapras": {"species": "SPECIES_LAPRAS", "gender_ratio": 127, "natures": ["ひかえめ", "れいせい"],
               "min_ivs": (15, 0, 0, 20, 0, 10), "talk_a": 3, "fixed_ms": 7200, "min_ingame_ms": 7500,
               "script": "SilphCo_7F_EventScript_LaprasGuy", "pick": 3, "level": 25,
               "stand": ("MAP_SILPH_CO_7F", 1, 7, "LEFT"), "mash_ms": 7500},
    # コイキング売り（4 ばんどうろのポケモンセンター、500 円。リセットするのでお金は減らない）: ギャラドスは物理で戦う
    # → いじっぱり（攻撃↑特攻↓）・ようき（素早さ↑特攻↓）。日本語版は話を 3 回 A で進めてから はい（PA の collect_magikarp_after_delay）
    # 立つ位置は実機で確かめるまで決めない（売り手は (2,3)）
    "magikarp": {"species": "SPECIES_MAGIKARP", "gender_ratio": 127, "natures": ["いじっぱり", "ようき"],
                 "min_ivs": (0, 20, 0, 0, 0, 15), "talk_a": 4, "fixed_ms": 8700, "min_ingame_ms": 9000,
                 "script": "Route4_PokemonCenter_1F_EventScript_MagikarpSalesman", "pick": 0, "level": 5,
                 "stand": None, "mash_ms": 2000},
}
STATE = DATA / "story_replay" / "rng_state.json"
SHOTS = LOGS / "rng"
STAR_BOX = (100, 34, 112, 46)        # GBA 座標。色違いの星（スプライトの中心 106,40、8x8）


def log(*a):
    s = " ".join(str(x) for x in a)
    print(s, flush=True)
    with open(LOGS / "rng_gift.log", "a", encoding="utf-8") as f:
        f.write(time.strftime("%H:%M:%S ") + s + "\n")


def load_state():
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_state(st):
    STATE.write_text(json.dumps(st, ensure_ascii=False, indent=1), encoding="utf-8")


def pick_target(g, idx=0):
    min_ingame_adv = int(g["min_ingame_ms"] * 2 / frlg.FRAME_MS) - frlg.INGAME_FIXED_ADVANCES + 60
    ts = frlg.search(g["natures"], min_ivs=g["min_ivs"], adv_range=(1500, 9000), min_ingame=min_ingame_adv, limit=20)
    if not ts:
        raise SystemExit("条件に合う目標が無い")
    return ts, ts[idx]


# ---------------------------------------------------------------- 実機

class Hw:
    def __init__(self, cam, port):
        from controller.pad import RealPad
        from autoplay import RealSource
        self.src = RealSource(cam)
        self.pad = RealPad(port, allow_real=True)
        self.d = self.pad.d
        SHOTS.mkdir(parents=True, exist_ok=True)

    def shot(self, name):
        f = self.src.frame()
        p = SHOTS / f"{time.strftime('%H%M%S')}_{name}.png"
        cv2.imwrite(str(p), f)
        return f

    def gba(self):
        from recognition import ocr
        return ocr.sample_gba(self.src.frame(), off=(0, 0))

    def press(self, b, ms=80, after=0.5):
        self.d.press(b, ms=ms, release_ms=50, wait=True)
        time.sleep(after)

    def _room(self, timeout=90.0):
        """M5Stack の列に空きができるまで待つ。send_state は 5 秒で諦めるが、タイトルで 34 秒待つ命令などがあるので長く待つ。
        空きを待つ間も、先に積んだ命令は M5Stack の中で途切れずに続く（時間はずれない）"""
        d = self.d
        end = time.monotonic() + timeout
        with d._cv:
            while len(d._cmd_pending) >= d._cq_limit:
                if time.monotonic() > end:
                    raise RuntimeError("M5Stack の命令の列が空かない")
                d._cv.wait(1.0)

    def queue(self, seq):
        """[(ボタン or None, 押す ms, 離す ms)] を M5Stack に積んで、終わるまで待つ"""
        from pabb2 import BTN
        total = 0
        for b, hold, rel in seq:
            mask = BTN[b] if b else 0
            for ms, m in ((hold, mask), (rel, 0)):
                while ms > 0:
                    step = min(ms, 60000)
                    self._room()
                    self.d.send_state(int(round(step)), m if m else 0)
                    ms -= step
                    total += step
        self.d.wait_all(timeout=total / 1000 + 30)


def reset_to_home(hw, launch_ms=950):
    """ホーム → ゲームを終了 → 起動 → ユーザー選択（1 番目）→ 起動の黒い画面でホームへ。時間を問わない部分"""
    hw.press("HOME", after=1.5)
    hw.shot("home")
    hw.press("X", after=1.0)                 # 終了の確認
    hw.shot("close_q")
    hw.press("A", after=3.0)                 # 終了する
    hw.shot("closed")
    hw.press("A", after=2.0)                 # ゲームを選ぶ → ユーザー選択
    hw.shot("user_select")
    hw.d.press("A", ms=50, release_ms=0, wait=True)    # 1 番目のユーザー（Switch 2 は左端に戻る）
    time.sleep(launch_ms / 1000)
    hw.d.press("HOME", ms=200, release_ms=0, wait=True)
    time.sleep(1.8)
    hw.shot("home_after_launch")


def blind_sequence(hw, g, tm):
    """ホームで A を押してから受け取るまでを、まとめて送る"""
    seq = [("A", 80, 0),                                   # ゲームに戻る（ここから時間を数える）
           (None, 0, tm.seed_ms),                          # タイトル画面
           ("A", 3000, 0),                                 # 押した瞬間に初期シードが決まる。つづきからの画面まで押し続ける
           (None, 0, tm.csf_ms - 3000),
           ("A", 50, 1450),                                # つづきから
           ("B", 50, 2450)]                                # 前回までのあらすじを飛ばす
    talk = g["talk_a"]
    for k in range(talk):
        last = k == talk - 1
        seq.append(("A", 200, (tm.ingame_ms - g["fixed_ms"]) if last else 1300))
    seq.append(("A", 200, 3800))                           # 受け取る（このときの消費で決まる）
    for _ in range(int(g.get("mash_ms", 7500) / 100)):
        seq.append(("B", 50, 50))                          # 名前を付けない・話を閉じる
    hw.queue(seq)


def check_summary(hw, slot):
    """手持ちの slot 番目（0 始まり）の性格と色違いの星。(性格, 色違いか, メモの文)"""
    from party_tool import PartyTool
    from recognition import menus, ocr
    from recognition.nature import parse
    pt = PartyTool(hw.src, hw.pad, log=log)
    pt.open_party()
    pt.move_cursor(slot)
    pt.press("A", settle=0.6)
    pt.wait_for(lambda: menus.party_submenu(pt.gba()), what="小メニュー")
    pt.press("A", settle=1.6)
    nat, text, star = None, "", []
    for _ in range(8):
        g_ = hw.gba()
        x0, y0, x1, y1 = STAR_BOX
        r = g_[y0:y1, x0:x1].astype(int)
        yellow = ((r[..., 2] > 200) & (r[..., 1] > 160) & (r[..., 0] < 150)).sum()
        star.append(int(yellow))
        lines = ocr.read_box(g_, "memo")
        text = " / ".join(l["text"] for l in lines if l["text"])
        n = parse(lines[0]["text"]) if lines and lines[0]["text"] else None
        if n and lines[0]["score"] >= 0.85:
            nat = n
        time.sleep(0.3)
    if nat is None and text:
        # 点数が低くても、メモの文に性格の名前があれば採る（2026-12-09「おとなしいせいかく」を点数不足で落とした）
        nat = parse(text.split(" / ")[0].split(" ")[0])
    hw.shot("summary")
    # 2 枚目（のうりょく）: 実数値を読んで、当たった消費を絞る。読む位置は実機の画面で決める（決まるまでは画像だけ残す）
    pt.press("RIGHT", settle=1.2)
    g2 = hw.gba()
    cv2.imwrite(str(SHOTS / f"{time.strftime('%H%M%S')}_stats_gba.png"), g2)
    observed = read_stats(g2)
    gender = read_gender(g2)
    pt.press("B", settle=1.5)
    pt.press("B", settle=0.6)
    pt.close_party()
    shiny = max(star) >= 6
    return nat, shiny, text, star, observed, gender


# のうりょくのページ（GBA 座標）。数字は縦 9 点の決まった行に、隙間を空けて右寄せで並ぶ（2026-12-09 実機の画面で確かめた）
STAT_BANDS = {"HP": 23, "Attack": 41, "Defense": 54, "SpAttack": 67, "SpDefense": 80, "Speed": 93}   # 行の上の y
STAT_X = (190, 238)
EXP_BANDS = (106, 119)            # 経験値の 2 行（字の形を取るのに使う）
DIGITS = DATA / "templates" / "summary_digits.json"    # ゲームの画面から取った字の形（リポジトリに入れない）


def _glyphs(g, y0, x0=STAT_X[0], x1=STAT_X[1]):
    """行の中の字を左から [(x, 9 行 × 幅 の 0/1)]。隙間（暗い点の無い列）で分ける"""
    dark = g[y0:y0 + 9, x0:x1].mean(axis=2) < 110
    cols = dark.any(axis=0)
    out, x = [], 0
    while x < len(cols):
        if not cols[x]:
            x += 1
            continue
        e = x
        while e < len(cols) and cols[e]:
            e += 1
        out.append((x0 + x, dark[:, x:e].astype(np.uint8)))
        x = e
    return out


def learn_digits(g, known):
    """見えている数字が分かっている画面から字の形を取る。known: {行の上の y: "107/107"}"""
    tm = {}
    for y0, text in known.items():
        gl = _glyphs(g, y0, 170 if y0 == STAT_BANDS["HP"] else STAT_X[0])
        if len(gl) != len(text):
            raise SystemExit(f"y={y0} の字の数 {len(gl)} が {text!r} と合わない")
        for ch, (_, m) in zip(text, gl):
            tm.setdefault(ch, m.tolist())
    DIGITS.parent.mkdir(parents=True, exist_ok=True)
    DIGITS.write_text(json.dumps(tm), encoding="utf-8")
    return tm


def _read_line(g, y0, tm, x0=STAT_X[0]):
    s = ""
    for _, m in _glyphs(g, y0, x0):
        best, bd = None, 1e9
        for ch, t in tm.items():
            t = np.array(t, np.uint8)
            if t.shape != m.shape:
                continue
            d = int((t != m).sum())
            if d < bd:
                best, bd = ch, d
        if best is None or bd > 4:
            return None
        s += best
    return s


GENDER_BOX = (95, 18, 118, 32)      # のうりょくのページの名前の右の ♂♀（GBA 座標）


def read_gender(g2):
    """"F"（赤い ♀）・"M"（青い ♂）・None。背景は紫なので、緑と、反対の色が暗い点だけを数える"""
    x0, y0, x1, y1 = GENDER_BOX
    r = g2[y0:y1, x0:x1].astype(int)
    b, gg, rr = r[..., 0], r[..., 1], r[..., 2]
    red = int(((rr > 120) & (gg < 70) & (b < 70)).sum())
    blue = int(((b > 120) & (gg < 110) & (rr < 70)).sum())
    if red >= 4 and red > 2 * blue:
        return "F"
    if blue >= 4 and blue > 2 * red:
        return "M"
    return None


def read_stats(g2):
    """のうりょくの画面から実数値（HP 最大・攻撃・防御・特攻・特防・素早さ = Mon.ivs と同じ並び）。読めない所は None"""
    try:
        tm = json.loads(DIGITS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    out = []
    for k in frlg.STAT_KEYS:
        t = _read_line(g2, STAT_BANDS[k], tm, 170 if k == "HP" else STAT_X[0])
        if k == "HP" and t and "/" in t:
            t = t.split("/")[-1]
        out.append(int(t) if t and t.isdigit() else None)
    return tuple(out) if any(v is not None for v in out) else None


def save_report(hw):
    """START → レポート → 「かきこみますか?」はい →（あれば「うわがき しますか?」はい）→ 書き終わりの文を待って B で閉じる。
    画面の文を読んで押す。書き終わったあとに A を押すと、目の前の研究員に話しかけてしまう"""
    from recognition import menus, ocr

    def dialog():
        return "".join(l["text"] for l in ocr.read_box(hw.gba(), "dialog") if l["text"])

    t = dialog()
    if "かきこみますか" not in t and "かいても" not in t:
        hw.press("PLUS", after=0.8)
        for _ in range(8):
            sm = menus.start_menu(hw.gba())
            if sm is None:
                raise SystemExit("START メニューが開かない")
            if sm["cursor_text"] == "レポート":
                break
            hw.press("DOWN", after=0.3)
        else:
            raise SystemExit("START メニューで レポート に合わせられない")
        hw.press("A", after=1.5)               # レポート →「かきこみますか?」はい/いいえ（カーソルは はい）
        t = dialog()
    asked = 0
    for _ in range(60):
        if ("かきこみますか" in t or "かいても" in t or "うわがき" in t) and asked < 3:
            log(f"  レポート: {t} → はい")
            hw.press("A", after=1.5)
            asked += 1
        elif "のこした" in t:
            break
        else:
            time.sleep(0.5)
        t = dialog()
    else:
        hw.shot("save_unknown")
        raise SystemExit(f"レポートを書き終えた文が読めない（最後に読んだ文: {t!r}）")
    log(f"  レポート: {t}")
    hw.shot("saved")
    hw.press("B", after=1.2)       # 文を閉じる（B は話しかけない）
    hw.press("B", after=1.0)


def calibrate(t, g, nat, seeds, observed=None, gender=None):
    """外れたポケモンの性格（と読めれば実数値）から、当たった (シードのずれ, 消費のずれ) の候補（近い順）。
    実数値があればほぼ 1 つに絞れる。性格だけだと 25 消費おきに候補があるので粗い"""
    from battle import data
    base = data.species()[g["species"]]["base"]
    if observed:
        # 2026-12-09 1 回目はシードが表の 14 個後ろ・消費が 572 多かった。広く探す（実数値まで合う偶然はほぼ無い）
        # 性格が読めないときは偶然の一致が増えるので、近くだけ探す
        span = (40, 2000) if nat else (5, 600)
        c = frlg.identify(t, nat, observed, base, g["level"], gender=gender, ratio=g["gender_ratio"], seeds=seeds,
                          seed_span=span[0], adv_span=span[1])
        if len(c) == 1 or (c and nat):
            return [(di, dn) for di, dn, _ in c[:5]], True
    if not nat:
        return [], False
    c = frlg.identify(t, nat, seeds=seeds, seed_span=0, adv_span=600)
    return [(di, dn) for di, dn, _ in c[:5]], False


def com4_users():
    """autoplay など、COM4 を開くこのリポジトリのスクリプトが動いていれば、そのコマンドの行"""
    import subprocess
    names = ("autoplay.py", "pc_tool.py", "party_tool.py", "goto.py", "teach_tool.py", "replay_story.py", "ev_train.py",
             "collect_items.py", "SerialPrograms")
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-Command",
                              "Get-CimInstance Win32_Process | % { $_.CommandLine }"],
                             capture_output=True, text=True, timeout=30).stdout
    except (OSError, subprocess.SubprocessError):
        return ["プロセスの一覧が取れない"]
    import re
    pat = re.compile(r"(scripts[/\\](%s)|SerialPrograms\.exe)" % "|".join(re.escape(n) for n in names if n.endswith(".py")))
    return [l.strip()[:120] for l in out.splitlines() if pat.search(l) and "Get-CimInstance" not in l]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--target", default="lapras", choices=sorted(GIFTS))
    ap.add_argument("--pick", type=int, default=None, help="候補の何番目を狙うか（既定: 記録の続き、無ければ 0）")
    ap.add_argument("--plan", action="store_true")
    ap.add_argument("--probe", action="store_true")
    ap.add_argument("--save-first", action="store_true")
    ap.add_argument("--resets", type=int, default=20)
    ap.add_argument("--slot", type=int, default=None, help="受け取ったポケモンが入る手持ちの位置（0 始まり。既定: 記録の手持ちの数）")
    ap.add_argument("--cam", type=int, default=int(__import__("os").environ.get("AUTONSW_CAM", 3)))
    ap.add_argument("--port", default="COM4")
    a = ap.parse_args()
    g = GIFTS[a.target]
    st = load_state().get(a.target, {})
    seeds = frlg.load_seeds()
    ts, _ = pick_target(g)
    idx = a.pick if a.pick is not None else st.get("pick", g.get("pick", 0))
    t = ts[idx]
    calib = dict(frlg.CALIB, **st.get("calib", {}))
    tm = frlg.timings(t, calib)
    log(f"目標 {a.target}: {t.describe()}")
    log(f"  待ち時間: タイトル {tm.seed_ms:.0f}ms / つづきから {tm.csf_ms:.0f}ms / ゲーム内 {tm.ingame_ms:.0f}ms 補正 {calib}"
        + (f" 注意 {tm.notes}" if tm.notes else ""))
    if a.plan:
        for k, x in enumerate(ts[:10]):
            log(f"  候補 {k}: {x.describe()}")
        return
    busy = com4_users()
    if busy:
        raise SystemExit("COM4 を使うプロセスが動いている（同時に開かない）: " + " / ".join(busy))
    if g.get("stand") is None and not a.probe:
        log("注意: 立つ位置がまだ確かめられていない。売り手・研究員の方を向いて立っていることを先に確かめる")
    hw = Hw(a.cam, a.port)
    try:
        from m5stack_ext import M5StackExt
        ext = M5StackExt.attach(hw.d)
    except Exception:
        ext = None
    if a.save_first:                 # ゲームを終了する前に（--probe でも終了する）
        save_report(hw)
    if a.probe:
        reset_to_home(hw)
        log(f"試し: 画面は {SHOTS} に保存した")
        return
    from battle.brain import load_party
    slot = a.slot if a.slot is not None else len(load_party())
    if slot >= 6:
        raise SystemExit("手持ちが 6 匹。受け取ったポケモンは PC に送られて調べられないので、先に手持ちを空ける")
    for n in range(a.resets):
        tm = frlg.timings(t, calib)
        log(f"[{n + 1}/{a.resets}] リセット。補正 {calib}")
        reset_to_home(hw)
        lock = ext.rng_locked() if ext else None
        if lock:
            with lock:
                blind_sequence(hw, g, tm)
        else:
            blind_sequence(hw, g, tm)
        time.sleep(1.0)
        nat, shiny, text, star, observed, gender = check_summary(hw, slot)
        log(f"  結果: 性格 {nat} 色違い {shiny}（星の黄色 {star}） メモ「{text}」 実数値 {observed} 性別 {gender}")
        if shiny and nat in g["natures"]:
            save_report(hw)
            log("  色違いで性格も合った。レポートを書いた")
            st.update({"done": True, "pick": idx, "calib": calib, "result": {"nature": nat}})
            all_ = load_state()
            all_[a.target] = st
            save_state(all_)
            return
        if shiny:
            log("  色違いだが性格が違う。性格を優先してやり直す（レポートは書かない）")
        if nat or observed:
            d, sure = calibrate(t, g, nat, seeds, observed, gender)
            log(f"  当たった (シードのずれ, 消費のずれ) の候補（近い順、{'実数値で絞った' if sure else '性格だけ'}）: {d}")
            if d and sure:
                di, dn = d[0]
                # 当たったシード・消費から「この回にちょうど当たったはずの補正」を出して記録し、その中央値を使う。
                # タイトルで押す時間は 1〜2 フレームぶれる（2026-12-09 実機: 表の隣・2 つ前に当たった）ので、毎回全部直すと行き来する
                si = next(i for i, (ms, sd) in enumerate(seeds) if ms == t.delay_ms and sd == t.seed)   # idx（目標の番号）と別
                imp = {"seed": calib["seed"] - (seeds[si + di][0] - seeds[si][0]) / frlg.FRAME_MS,
                       "ingame": calib["ingame"] - dn}
                st.setdefault("implied", []).append(imp)
                # タイトル: 当たるシードは表の飛び飛びの値なので、中央値だと前後の 2 つの値を行き来した → 平均。
                # ゲーム内: たまに外れ値が出るので中央値
                calib["seed"] = float(np.mean([x["seed"] for x in st["implied"]]))
                calib["ingame"] = float(np.median([x["ingame"] for x in st["implied"]]))
                log(f"  ちょうど当たる補正の見積もり {imp}。これまで {len(st['implied'])} 回から（タイトルは平均・ゲーム内は中央値）→ タイトル {calib['seed']:.2f} / ゲーム内 {calib['ingame']:.1f}")
            elif d and not d[0][0] and abs(d[0][1]) <= 300:
                calib["ingame"] = calib["ingame"] - d[0][1]
                log(f"  （性格だけの見当で）ゲーム内の補正を {calib['ingame']:.1f} に直す")
            st.setdefault("misses", []).append({"nature": nat, "observed": observed, "cands": d[:3], "calib": dict(calib)})
        st.update({"pick": idx, "calib": calib})
        all_ = load_state()
        all_[a.target] = st
        save_state(all_)
    log("決めた回数のリセットで当たらなかった")


if __name__ == "__main__":
    main()
