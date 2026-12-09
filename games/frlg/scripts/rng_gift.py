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
               "script": "SilphCo_7F_EventScript_LaprasGuy", "pick": 3,
               "stand": ("MAP_SILPH_CO_7F", 1, 7, "LEFT")},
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

    def queue(self, seq):
        """[(ボタン or None, 押す ms, 離す ms)] を M5Stack に積んで、終わるまで待つ"""
        from pabb2 import BTN
        total = 0
        for b, hold, rel in seq:
            mask = BTN[b] if b else 0
            for ms, m in ((hold, mask), (rel, 0)):
                while ms > 0:
                    step = min(ms, 60000)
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
    for _ in range(int(7500 / 100)):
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
    hw.shot("summary")
    pt.press("B", settle=1.5)
    pt.press("B", settle=0.6)
    pt.close_party()
    shiny = max(star) >= 6
    return nat, shiny, text, star


def save_report(hw):
    """START → レポート → はい → (上書き) はい → 書き終わり。カーソルを読んで確かめてから押す"""
    from recognition import menus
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
    hw.press("A", after=1.5)       # レポートを かきますか? はい/いいえ（カーソルは はい）
    hw.press("A", after=2.0)       # まえの レポートに うわがき しますか?（あれば）
    hw.press("A", after=6.0)
    hw.shot("saved")
    hw.press("B", after=1.0)
    hw.press("B", after=1.0)


def calibrate(t, g, nat, seeds):
    """外れたポケモンの性格から、当たった消費の見当（ゲーム内の消費のずれ）。目標のシードのまま近い消費で同じ性格のもの"""
    cands = [(abs(dn), dn) for di, dn, m in frlg.neighbors(t, seeds, seed_span=0, adv_span=600) if m.nature == nat]
    cands.sort()
    return [dn for _, dn in cands[:5]]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--target", default="lapras", choices=sorted(GIFTS))
    ap.add_argument("--pick", type=int, default=None, help="候補の何番目を狙うか（既定: 記録の続き、無ければ 0）")
    ap.add_argument("--plan", action="store_true")
    ap.add_argument("--probe", action="store_true")
    ap.add_argument("--save-first", action="store_true")
    ap.add_argument("--resets", type=int, default=20)
    ap.add_argument("--slot", type=int, default=None, help="受け取ったポケモンが入る手持ちの位置（0 始まり。既定: 記録の手持ちの数）")
    ap.add_argument("--cam", type=int, default=4)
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
    hw = Hw(a.cam, a.port)
    try:
        from m5stack_ext import M5StackExt
        ext = M5StackExt.attach(hw.d)
    except Exception:
        ext = None
    if a.probe:
        reset_to_home(hw)
        log(f"試し: 画面は {SHOTS} に保存した")
        return
    if a.save_first:
        save_report(hw)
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
        nat, shiny, text, star = check_summary(hw, slot)
        log(f"  結果: 性格 {nat} 色違い {shiny}（星の黄色 {star}） メモ「{text}」")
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
        if nat:
            d = calibrate(t, g, nat, seeds)
            log(f"  同じシードで同じ性格になる消費のずれ（近い順）: {d}")
            if d and abs(d[0]) <= 300:
                calib["ingame"] = calib["ingame"] - d[0]
                log(f"  ゲーム内の補正を {calib['ingame']} に直す")
        st.update({"pick": idx, "calib": calib})
        all_ = load_state()
        all_[a.target] = st
        save_state(all_)
    log("決めた回数のリセットで当たらなかった")


if __name__ == "__main__":
    main()
