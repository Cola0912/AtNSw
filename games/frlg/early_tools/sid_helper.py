"""FRLG 裏ID（SID）特定 — PA公式 PokemonFRLG_SidHelper.cpp（v0.71系）の移植

使い方:
  1. 「さいしょから」で始め、名前入力画面で名前を入力した状態（未確定）で止めておく
  2. python sid_helper.py --camera 4 [--target 3001] [--candidates 5]
処理:
  名前確定→ライバル名デフォルト→最後の会話を決まったタイミングで送ってSIDを確定（入力は画面を見ずに時間通り）
  →暗転明けを待つ→STARTメニュー→トレーナーカード→TIDを読む→TIDを種にした乱数からSID候補を出す
タイミング定数・計算式はすべてPA公式ソースの値をそのまま使用（ref/frlg_rng/PokemonFRLG_SidHelper.cpp）。
"""
import argparse, json, os, time, datetime
import cv2
import sys as _sys; from pathlib import Path as _Path; _sys.path.insert(0, str(_Path(__file__).resolve().parents[3] / "lib" / "autonsw"))  # lib/autonsw の pabb2・capture
from pabb2 import PABotBase2
from capture import Capture
from vision import small, is_black

HERE = os.path.dirname(os.path.abspath(__file__))
WORK = os.path.join(HERE, "..", "work")

FRLG_FRAMERATE = 59.999977                    # PokemonFRLG_RngCalibration.h
FRLG_FRAME_DURATION = 1000.0 / FRLG_FRAMERATE
FINAL_TEXT_FRAMES = {"ja": 194, "en": 249, "it": 236, "fr": 205, "de": 208, "es": 202}
FIXED_ADVANCES_OFFSET = 7                     # PA: 経験的に決定。環境非依存とのこと
EXTRA_PRESS_LANGS = {"de", "ja", "es", "fr"}


# ------------------------------------------------------------------ 乱数（Pokemon_AdvRng.cpp と同じ）
def lcrng(s):
    return (s * 0x41C64E6D + 0x6073) & 0xFFFFFFFF


def state_s0(seed, advances):
    """rngstate_from_seed(seed, advances).s0 ：1回進めてから advances 回進めた値"""
    s = lcrng(seed)
    for _ in range(advances):
        s = lcrng(s)
    return s


def sid_candidates(tid, target, n):
    start = -(n // 2)
    out = []
    adv = target + 2 * start
    s = state_s0(tid, adv)
    for i in range(n):
        out.append((adv, s >> 16))
        s = lcrng(lcrng(s)); adv += 2          # 2ずつ進む
    return out


def sid_delay_ms(target, lang):
    return int((target - 2 * FINAL_TEXT_FRAMES[lang] + FIXED_ADVANCES_OFFSET) * FRLG_FRAME_DURATION / 2)


# ------------------------------------------------------------------ 入力（PA set_sid_from_name_screen）
def set_sid_from_name_screen(d, sid_delay, extra_press_at_end):
    P = d.press
    P("PLUS", ms=200, release_ms=300)       # おわる を選択
    P("A", ms=200, release_ms=1800)         # 名前確定（ここからSID遅延が始まる）
    P("A", ms=200, release_ms=2300)         # ライバル名へ（デフォルト名を選ぶ）
    P("A", ms=200, release_ms=1050)
    P("A", ms=200, release_ms=1550)
    P("DOWN", ms=200, release_ms=300)       # PA: 左スティック {0,-1}（下）
    P("A", ms=200, release_ms=1050)
    P("A", ms=200, release_ms=1550)
    P("A", ms=200, release_ms=2300)
    delay = sid_delay - 13700 if sid_delay > 13700 else 0
    if extra_press_at_end:
        P("A", ms=200, release_ms=1300)
        delay = delay - 1500 if delay > 1500 else 0
    P("A", ms=200, release_ms=delay)
    P("A", ms=200, release_ms=0)            # 会話を終えてSID確定
    d.wait_all(120)


def is_name_screen(f):
    """FRLG名前入力画面: 上部の青帯＋黄緑がかった縞模様の背景（960x540）"""
    f = small(f)
    top = f[3:18, 200:800].reshape(-1, 3).mean(0)
    stripe = f[60:70, 100:140].reshape(-1, 3).mean(0)
    return (top[0] > 140 and top[2] < 70 and
            abs(stripe[0] - 179) < 30 and stripe[1] > 200 and stripe[2] > 200)


def wait_until(cap, fn, timeout):
    t = time.monotonic() + timeout
    while time.monotonic() < t:
        if fn(cap.frame(max_age=0.2)):
            return True
        time.sleep(0.03)
    return False


def finish_intro_animations(cap):
    if not wait_until(cap, is_black, 10):
        raise RuntimeError("SID確定後10秒以内に暗転を検出できませんでした")
    if not wait_until(cap, lambda f: not is_black(f), 10):
        print("暗転明けを10秒以内に検出できず（続行）")
    time.sleep(2.0)


def menu_row(f):
    """STARTメニューの▶の行（0=一番上）。gensen.py と同じ判定"""
    best, row = 0, -1
    for i in range(7):
        y = 35 + 50 * i
        dark = (f[y:y + 25, 662:678].max(axis=2) < 110).mean()
        if 0.15 < dark < 0.85 and dark > best:
            best, row = dark, i
    return row if best > 0.15 else -1


def is_trainer_card(f):
    """トレーナーカード（赤版）: 外周の青緑の縞（960x540で実測 BGR≈(146,167,66)）"""
    m = small(f)[8:18, 95:110].reshape(-1, 3).mean(0)
    return abs(m[0] - 146) < 30 and abs(m[1] - 167) < 30 and m[2] < 110


def navigate_to_trainer_card(d, cap):
    """ポケモン・図鑑入手前のメニュー: 0=バッグ 1=プレイヤー名(トレーナーカード) …"""
    for attempt in range(5):
        d.press("PLUS", ms=200, release_ms=800, wait=True)
        time.sleep(0.3)
        row = menu_row(small(cap.frame(max_age=0.2)))
        if row < 0:
            d.press("B", ms=100, release_ms=600, wait=True); continue
        for _ in range(abs(row - 1)):
            d.press("DOWN" if row < 1 else "UP", ms=100, release_ms=250, wait=True)
        time.sleep(0.3)
        if menu_row(small(cap.frame(max_age=0.2))) != 1:
            d.press("B", ms=100, release_ms=600, wait=True); continue
        d.press("A", ms=200, release_ms=2300, wait=True)
        f = small(cap.frame(max_age=0.2))
        if is_trainer_card(f):
            return f
        d.press("B", ms=100, release_ms=1500, wait=True)
    raise RuntimeError("トレーナーカードを5回開けませんでした")


def tid_crop(f):
    """PA TrainerIdReader の日本語版の枠（GBA画面内の相対座標）を960x540に換算"""
    gx, gy, gw, gh = 90, 0, 780, 520
    x, y, w, h = 0.712981, 0.118836, 0.207212, 0.077373
    return f[int(gy + y * gh):int(gy + (y + h) * gh), int(gx + x * gw):int(gx + (x + w) * gw)]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--camera", type=int, default=None)
    ap.add_argument("--port", default="COM4")
    ap.add_argument("--lang", default="ja")
    ap.add_argument("--target", type=int, default=3001)
    ap.add_argument("--candidates", type=int, default=5)
    ap.add_argument("--tid", type=int, help="TIDが分かっている場合に候補計算だけ行う")
    a = ap.parse_args()
    if a.target % 2 == 0 or a.target < 2275:
        raise SystemExit("--target は 2275 以上の奇数にしてください（PAの制約）")

    if a.tid is not None:
        for adv, sid in sid_candidates(a.tid, a.target, a.candidates):
            print(f"{adv} Advances: SID {sid}")
        return

    os.makedirs(WORK, exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    delay = sid_delay_ms(a.target, a.lang)
    print(f"SID遅延: {delay} ms（target={a.target}）")
    cap = Capture(a.camera)
    with PABotBase2(a.port) as d:
        d.open(); d.wait_connected()
        time.sleep(1.0)
        f0 = small(cap.frame(max_age=0.2)); cv2.imwrite(os.path.join(WORK, f"sid_{stamp}_0name.png"), f0)
        # 画面を見ずに入力するので、開始前に名前入力画面であることを必ず確認する
        # （2026-12-05: 映像が止まっていてSwitch本体設定に入力が入り、明るさを変えてしまった事故の対策）
        if not is_name_screen(f0):
            cap.close()
            raise SystemExit("名前入力画面を検出できないため、入力を送らずに中止しました")
        t0 = time.monotonic()
        set_sid_from_name_screen(d, delay, a.lang in EXTRA_PRESS_LANGS)
        print(f"入力完了 {time.monotonic() - t0:.2f}s")
        finish_intro_animations(cap)
        card = navigate_to_trainer_card(d, cap)
        time.sleep(0.5)
        card = small(cap.frame(max_age=0.2))
    cap.close()
    p_card = os.path.join(WORK, f"sid_{stamp}_card.png")
    p_tid = os.path.join(WORK, f"sid_{stamp}_tid.png")
    cv2.imwrite(p_card, card)
    crop = tid_crop(card)
    cv2.imwrite(p_tid, cv2.resize(crop, None, fx=4, fy=4, interpolation=cv2.INTER_NEAREST))
    tid = None
    try:
        from ocr import ocr
        txt = "".join(ocr(card, (int(90 + 0.6 * 780), 50, 860, 115), 4, "ja"))
        digs = "".join(ch for ch in txt.translate(str.maketrans("０１２３４５６７８９OoIl", "0123456789001l")) if ch.isdigit())
        if len(digs) >= 5:
            tid = int(digs[-5:])
        print("OCR:", txt, "->", tid)
    except Exception as e:
        print("OCR失敗:", e)
    rec = {"t": stamp, "target": a.target, "delay_ms": delay, "card": p_card, "tid_crop": p_tid, "tid_ocr": tid}
    if tid is not None:
        rec["sids"] = sid_candidates(tid, a.target, a.candidates)
        for adv, sid in rec["sids"]:
            print(f"{adv} Advances: SID {sid}")
    with open(os.path.join(WORK, "sid_result.jsonl"), "a", encoding="utf-8") as fp:
        fp.write(json.dumps(rec, ensure_ascii=False) + chr(10))
    print("カード画像:", p_card)


if __name__ == "__main__":
    main()
