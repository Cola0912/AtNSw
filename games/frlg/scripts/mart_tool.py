"""フレンドリィショップで買う（実機）。店員の前に立って店員の方を向いた状態から使う。レポートは選ばない。

  python scripts/mart_tool.py buy --index 0 --price 200 --qty 10,5,3,1 --real --allow-real   # 先頭の品（ニビ: モンスターボール）

流れ（pokefirered src/shop.c）:
  A（話す）→「かいにきた／うりにきた／なんでもない」→ A（かいにきた）→ 品の一覧（カーソルは先頭）→ 品へ下に index 回 → A
  →「いくつ？」個数の窓（1 から。上で +1・下で -1、最大を超えると回り込む）→ 下を1回（最大）→ A
  →「〜こで 〜えんに なりますが？」はい/いいえ → 文から最大の個数を読む。欲しい数以下なら はい、
    多ければ いいえ で一覧に戻り、上を 欲しい数-1 回 押して選び直す
  → お礼（10 こ以上のボールは プレミアボールのおまけ）→ B で一覧・メニューを閉じてフィールドへ
- 個数×値段＝合計 の組が文から読めないときは いいえ を選んで止まる
- 期待と違う画面になったら B で閉じて止まる（Stop）
"""
import argparse
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from recognition import ocr  # noqa: E402
from recognition.localize import to_gba  # noqa: E402
from recognition.screen import ScreenClassifier  # noqa: E402

ZEN = str.maketrans("０１２３４５６７８９", "0123456789")


class Stop(Exception):
    pass


def digits(text):
    return re.sub(r"[^0-9]", "", (text or "").translate(ZEN))


class MartTool:
    def __init__(self, src, pad, log=print, wait=0.5, pos=None, loc=None):
        """pos=(マップ, x, y): 立っている位置。あれば、その位置の地形と映像が合うことでフィールドに戻ったと判断する
        （一覧の画面は文の枠が無く、画面の分類だけではフィールドと見分けにくい）"""
        self.src, self.pad, self.log, self.wait = src, pad, log, wait
        self.cls = ScreenClassifier()
        self.texts = []
        self.pos = pos
        self.loc = loc
        if pos and loc is None:
            from recognition.localize import Localizer
            self.loc = Localizer()

    def press(self, b, settle=None):
        self.pad.press(b, ms=80)
        time.sleep(self.wait if settle is None else settle)

    def text(self):
        t, _, _ = ocr.read_text(self.src.frame())
        t = (t or "").replace("\n", "")
        if t:
            self.texts.append(t)
        return t

    def wait_text(self, want, timeout=4.0, press_a=False):
        """want（文字列の組）のどれかを含む文が出るまで待つ。press_a なら待つ間 A で文を送る"""
        t0, last = time.monotonic(), ""
        while time.monotonic() - t0 < timeout:
            last = self.text()
            if any(w in last for w in want):
                return last
            if press_a and last:
                self.press("A", settle=0.4)
            else:
                time.sleep(0.25)
        return None

    def kind(self):
        return self.cls.classify(to_gba(self.src.frame())).kind

    def at_field(self):
        g = to_gba(self.src.frame())
        if self.pos:
            # 文字が読めたら会話中とみなす。ただし床・棚の模様を低い確からしさで字と読むことがある
            # （2026-12-08 ニビの店 (2,5): 「?ワ?」0.57 と読んで、フィールドなのに止まった）ので、確からしさ 0.75 以上だけ
            text, score = ocr.read_gba(g)[:2]
            return self.loc.score_at(g, *self.pos) >= 0.7 and not (text.strip() and score >= 0.75)
        return self.cls.classify(g).kind.startswith("field")

    def close_all(self):
        """一覧・メニュー・文を B で閉じ、フィールドが 3 回続いたら終わり"""
        ok = 0
        for _ in range(16):
            if self.at_field():
                ok += 1
                if ok >= 3:
                    return True
                time.sleep(0.3)
                continue
            ok = 0
            self.press("B", settle=0.6)
        raise Stop("ショップの画面を閉じられない")

    def buy(self, index, price, qtys):
        """買えた個数を返す（買えなければ 0）"""
        # 向きを変えた直後は、撮影の遅れ・振り向きの途中で位置が合わないことがある（2026-12-08 ニビの店で、
        # (2,5) に立っていたのに始めの1回の確かめで止まった）。2 秒まで待つ
        t0 = time.monotonic()
        while not self.at_field():
            if time.monotonic() - t0 > 2.0:
                # 前の実行が店の画面（個数の確かめ・一覧）の途中で止まっていることがある。B で閉じて（はい/いいえ は
                # いいえ になる）フィールドに戻れたら続ける
                self.log("  フィールドでない。B で店の画面を閉じてみる")
                self.close_all()
                break
            time.sleep(0.2)
        self.press("A", settle=1.0)
        if not self.wait_text(("ごよう", "いらっしゃい", "なにを", "おもとめ", "ようこそ", "おさがし"), timeout=5.0):
            self.close_all()
            raise Stop(f"店員の文が出ない（読めた文: {self.texts[-3:]}）")
        time.sleep(0.8)                      # 文の最後まで出て、かいにきた のメニューが出るのを待つ
        self.press("A", settle=1.5)          # かいにきた（カーソルは先頭）
        for _ in range(index):
            self.press("DOWN", settle=0.3)
        want = max(qtys)
        # 個数の窓は 1 から始まり、上で +1・下で -1、最大（お金で買える数と 99 の小さいほう）を超えると回り込む。
        # 最大が分からないまま上を押すと回り込んで違う個数になる（2026-12-08 ニビ: 2952円で 20 こ を狙い 6 こ になった）。
        # まず下を1回押して最大の個数を出し、合計の文から最大を読む。それが欲しい数以下ならそのまま買い、
        # 多ければ いいえ で一覧に戻り、上を want-1 回（回り込まない）押して選び直す
        bought = 0
        target = None
        for attempt in range(2):
            self.press("A", settle=1.0)      # 品を選ぶ
            # 「〜を いくつ おかいあげに なりますか?」。「いくつ」の「つ」が読めないことがある（2026-12-09 実機「どくけしをいく ?」）
            t0 = self.wait_text(("いくつ", "おかいあげ", "たりない"), timeout=3.0)
            if t0 and "たりない" in t0:
                self.log("  お金が足りない（1 こ も買えない）")
                break
            if not t0:
                self.close_all()
                raise Stop(f"個数を聞く文が出ない（読めた文: {self.texts[-3:]}）")
            if target is None:
                self.press("DOWN", settle=0.3)    # 1 → 最大
            else:
                for _ in range(target - 1):
                    self.press("UP", settle=0.15)
            time.sleep(0.3)
            self.press("A", settle=1.0)
            t = self.wait_text(("よろしい", "なります"), timeout=3.0)
            n = qty_in_text(t, price)
            if n is None:
                self.log(f"  合計の文が読めない（{t!r}）。いいえ を選んで止める")
                self.say_no()
                self.close_all()
                raise Stop(f"個数の確かめの文が読めない（{t!r}）")
            if target is None:
                target = min(want, n)
                self.log(f"  買える最大は {n} こ → {target} こ 買う")
            if n != target:
                self.log(f"  文の個数 {n} が {target} と違う。いいえ を選んで選び直す")
                self.say_no()
                continue
            self.log(f"  {n} こ（{n * price} 円）で よいかを聞かれた → はい")
            self.press("A", settle=1.5)  # はい（カーソルは はい）
            th = self.wait_text(("ありがとう", "まいど", "おまけ"), timeout=3.0)
            if not th:
                self.close_all()
                raise Stop(f"買ったあとのお礼の文が出ない（読めた文: {self.texts[-3:]}）。買えたかは UNKNOWN")
            bought = n
            # お礼・おまけの文を送る（一覧に戻るまで）
            for _ in range(4):
                t2 = self.text()
                if not any(w in t2 for w in ("ありがとう", "まいど", "おまけ", "プレミア", "うけとった")):
                    break
                self.press("A", settle=0.8)
            break
        self.close_all()
        return bought


    def say_no(self):
        """はい/いいえ で いいえ（B）を選び、品の一覧に戻る。
        B 1回で一覧に戻り、下の枠には品の説明文が出る（2026-12-09 実機）。以前は説明文を「まだ文が出ている」と見て
        B をもう一度押し、店を閉じていた。確かめの文（なりますが・よろしい）か個数の窓が残っているときだけ押し直す"""
        self.press("B", settle=1.0)
        for _ in range(2):
            t3 = self.text() or ""
            if any(w in t3 for w in ("なります", "よろしい", "いくつ")):
                self.press("B", settle=0.8)
                continue
            break


def qty_in_text(text, price):
    """「〜 ですね 6こで 1200円に なりますが?」から個数を読む。個数×値段＝合計になる数の組だけを信じる"""
    nums = [int(x) for x in re.findall(r"[0-9]+", (text or "").translate(ZEN))]
    for i in range(len(nums) - 1):
        if nums[i] >= 1 and nums[i] * price == nums[i + 1]:
            return nums[i]
    return None


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["buy"])
    ap.add_argument("--index", type=int, default=0, help="品の一覧での位置（0 始まり）")
    ap.add_argument("--price", type=int, required=True)
    ap.add_argument("--qty", default="10,5,3,1", help="試す個数（多い順。お金が足りなければ次）")
    ap.add_argument("--item", default="ITEM_POKE_BALL", help="記録用の道具名（ボールなら ev_tally の balls に足す）")
    ap.add_argument("--at", help="立っている位置 MAP,x,y（フィールドに戻ったかを地形で確かめる）")
    ap.add_argument("--real", action="store_true")
    ap.add_argument("--allow-real", action="store_true")
    ap.add_argument("--cam", type=int, default=3)
    ap.add_argument("--port", default="COM4")
    a = ap.parse_args(argv)
    if not (a.real and a.allow_real):
        print("実機だけで動く（--real --allow-real）")
        return 2
    from autoplay import RealSource
    from controller.pad import RealPad
    src = RealSource(a.cam)
    pad = RealPad(a.port, allow_real=True)
    try:
        pos = None
        if a.at:
            m_, x_, y_ = a.at.split(",")
            pos = (m_, int(x_), int(y_))
        n = MartTool(src, pad, pos=pos).buy(a.index, a.price, [int(x) for x in a.qty.split(",")])
        print(f"買った: {a.item} × {n}")
        if n and a.item == "ITEM_POKE_BALL":
            add_balls(n)
        return 0
    except Stop as e:
        print("停止:", e)
        return 1
    finally:
        pad.close()
        src.close()


def add_balls(n):
    import json
    from common.paths import DATA
    p = DATA / "story_replay" / "ev_tally.json"
    t = json.loads(p.read_text(encoding="utf-8"))
    t["balls"] = (t.get("balls") or 0) + n
    p.write_text(json.dumps(t, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"ボールの記録: {t['balls']} 個")


if __name__ == "__main__":
    sys.exit(main())
