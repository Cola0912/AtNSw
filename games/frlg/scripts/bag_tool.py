"""バッグの「どうぐ」のポケットを読み、道具を手持ちのポケモンに使う（実機）。画面を読んで確かめながら1つずつ押す。

  python scripts/bag_tool.py read --real --allow-real                       # どうぐのポケットを読んで bag.json を直す
  python scripts/bag_tool.py use ITEM_POTION 0 --real --allow-real          # キズぐすりを手持ちの 1 番目に使う

2026-12-09 ユーザー「傷薬とかの回復アイテムを適宜買ったり使ったりして」。
画面（実機 2026-12-09 で確かめた。GBA の座標）:
- バッグ: 右の一覧に 6 行（行の中心 y = 18 + 16*i）。名前は x 97〜190、個数は「×」の右の小さな数字（x 210〜232）。
  左の ▶ が選んでいる行。最後の行は「とじる」。ポケットは 左右 で切り替わり、端で止まる（どうぐ が左端）
- 道具を選ぶと右下に小メニュー（フィールド: つかう/もたせる/すてる/やめる、行の中心 y = 98, 114, 130, 146）
- つかう → 手持ち画面「どのポケモンに つかいますか?」→ 選ぶと文（「〜の HPが 20 かいふくした」「つかっても こうかが ないよ」）
- バッグを B で閉じると START メニューに戻る（フィールドから開いたとき）
期待と違う画面になったら、押さずに止まる（Stop）
"""
import argparse
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from battle import items as I  # noqa: E402
from recognition import hpdigits, menus, ocr  # noqa: E402
from recognition.localize import to_gba  # noqa: E402

ROW_Y = [18 + 16 * i for i in range(6)]
NAME_X = (97, 190)
COUNT_X = (210, 232)
ARROW_X = (88, 99)
CTX_Y = (98, 114, 130, 146)
JA_TO_ITEM = {v: k for k, v in I.NAME_JA.items()}


class Stop(Exception):
    pass


def _norm(s):
    return (s or "").replace(" ", "").replace("?", "")


def item_of(name):
    """画面の名前 → 道具（ITEM_...）。知らない名前は None"""
    n = _norm(name)
    if n in JA_TO_ITEM:
        return JA_TO_ITEM[n]
    for ja, it in JA_TO_ITEM.items():          # 末尾に ▲▼ の欠片が付くことがある（「つきのいし??」）
        if n.startswith(ja) and len(n) - len(ja) <= 2:
            return it
    return None


def read_count(gba, yc):
    y0 = yc - 2
    band = gba[y0 - 3:y0 + 10, COUNT_X[0] - 5:COUNT_X[1]]
    m = np.zeros(gba.shape[:2], bool)
    m[y0 - 3:y0 + 10, COUNT_X[0] - 5:COUNT_X[1]] = ocr.fg_mask(band)
    best = None
    for yy in (y0 - 1, y0, y0 + 1):
        t, s = hpdigits.read_digits(m, yy, COUNT_X[0], COUNT_X[1])
        if t and t.isdigit() and (best is None or s > best[1]):
            best = (t, s)
    return int(best[0]) if best and best[1] >= 0.8 else None


def bag_screen(gba):
    """バッグの一覧が開いていれば {"rows": [(名前, 個数), ...], "cursor": 行, "names": [...]}、無ければ None"""
    rows, cursor = [], None
    for i, yc in enumerate(ROW_Y):
        t, s = menus.read_dark_line(gba, NAME_X[0], NAME_X[1], yc)
        if s < 0.75 or not _norm(t):
            rows.append(("", None))
            continue
        rows.append((_norm(t), read_count(gba, yc)))
        a, sa = menus.read_dark_line(gba, ARROW_X[0], NAME_X[1], yc)
        if a.startswith("▶") and sa >= 0.7:
            cursor = i
    names = [r[0] for r in rows if r[0]]
    if len(names) < 1:
        return None
    if not any(r[1] is not None for r in rows) and "とじる" not in names:
        return None
    return {"rows": rows, "cursor": cursor, "names": names}


def bag_any(gba):
    """バッグが開いているか（どのポケットでも）。たいせつなもの は個数が無く bag_screen では分からないので、
    一覧の行（x 88〜215）が 3 行以上はっきり読め、どれかに ▶ があるかでも見る"""
    if bag_screen(gba):
        return True
    good, arrow = 0, False
    for yc in ROW_Y:
        t, sc = menus.read_dark_line(gba, 88, 215, yc)
        t = _norm(t)
        if sc >= 0.9 and len(t) >= 2:
            good += 1
            arrow = arrow or t.startswith("▶")
    return good >= 3 and arrow


def item_menu(gba):
    """道具の小メニュー（つかう/…/やめる）。{"items": [...], "cursor": i} または None"""
    items = []
    for yc in CTX_Y:
        t, s = menus.read_dark_line(gba, 182, 232, yc)
        items.append(_norm(t) if s >= 0.8 else "")
    while items and not items[0]:
        items.pop(0)
    if not items or items[-1] != "やめる" or "つかう" not in items:
        return None
    off = len(CTX_Y) - len(items)
    cur = None
    for i, yc in enumerate(CTX_Y[off:]):
        a, sa = menus.read_dark_line(gba, 168, 232, yc)
        if a.startswith("▶"):
            cur = i
    return {"items": items, "cursor": cur}


def msg_text(gba):
    """手持ち画面の下の文の枠（灰色の地に濃い字。2 行: 中心 y 130・146）"""
    out = []
    for yc in (130, 146):
        t, sc = menus.read_dark_line(gba, 30, 230, yc)
        if sc >= 0.75 and _norm(t):
            out.append(t.strip())
    return " ".join(out)


class BagTool:
    def __init__(self, src, pad, log=print, wait=0.45):
        self.src, self.pad, self.log, self.wait = src, pad, log, wait

    def gba(self):
        return to_gba(self.src.frame())

    def crisp(self):
        return ocr.sample_gba(self.src.frame(), off=(0, 0))

    def press(self, b, settle=None):
        self.pad.press(b, ms=80)
        time.sleep(self.wait if settle is None else settle)

    def wait_for(self, fn, timeout=3.0, what=""):
        t0 = time.monotonic()
        while time.monotonic() - t0 < timeout:
            r = fn()
            if r:
                return r
            time.sleep(0.15)
        raise Stop(f"画面が期待どおりにならない: {what}")

    def screen(self):
        return bag_screen(self.crisp())

    def snap(self, tag):
        """調べるために、いまの画面を logs/ に保存する（ゲームの画像なので公開リポジトリには入れない。logs は git に入らない）"""
        try:
            import cv2
            out = Path(__file__).resolve().parents[1] / "logs" / f"{tag}_{time.strftime('%Y%m%d_%H%M%S')}.png"
            cv2.imwrite(str(out), self.src.frame())
            self.log(f"  画面を保存した: {out.name}")
        except Exception:
            pass

    # ---------- 開く・閉じる ----------
    def open_from_field(self):
        """フィールドから START → バッグ。どうぐ のポケットにして一覧を返す"""
        bs = self.screen()
        if not bs:
            sm = menus.start_menu(self.gba())
            if sm is None:
                self.press("PLUS", settle=0.6)
                sm = self.wait_for(lambda: menus.start_menu(self.gba()), what="START メニュー")
            for _ in range(8):
                if sm["cursor_text"] == "バッグ":
                    break
                if sm["cursor"] is None or "バッグ" not in sm["items"]:
                    raise Stop(f"START メニューで「バッグ」を選べない: {sm}")
                self.press("DOWN" if sm["items"].index("バッグ") > sm["cursor"] else "UP")
                sm = self.wait_for(lambda: menus.start_menu(self.gba()), what="START メニュー")
            if sm["cursor_text"] != "バッグ":
                raise Stop(f"カーソルを「バッグ」に合わせられない: {sm}")
            self.press("A", settle=1.5)
            # バッグは前に開いていたポケットで開く。たいせつなもの（個数が無い）だと一覧と判定できないので、
            # 先に左へ送ってから確かめる（2026-12-09 実機: わざマシンケースを見たあとに開いて止まった）
        return self.to_items_pocket()

    def to_items_pocket(self):
        """ポケットの切り替えは端で止まるので、左を 2 回で どうぐ（左端）"""
        for _ in range(2):
            self.press("LEFT", settle=0.7)
        return self.wait_for(self.screen, timeout=3.0, what="バッグ（どうぐ）")

    def open_in_battle(self):
        """戦闘コマンドの画面から バッグ → どうぐ のポケット"""
        self.press("UP", settle=0.15)
        self.press("LEFT", settle=0.15)
        self.press("RIGHT", settle=0.15)       # バッグ（2x2 の右上）
        self.press("A", settle=1.5)
        self.wait_for(self.screen, timeout=4.0, what="戦闘中のバッグ")
        return self.to_items_pocket()

    def back_to_battle(self):
        """戦闘中のバッグ・小メニュー・手持ち画面から B で戦闘コマンドへ戻る（使うのをやめる）"""
        for _ in range(5):
            g = self.gba()
            if item_menu(g) or self.screen() or menus.party_screen(self.crisp()):
                self.press("B", settle=0.8)
                continue
            return True
        return False

    def close_to_field(self):
        """バッグ → START メニュー → フィールド"""
        for _ in range(12):
            g = self.gba()
            if item_menu(g):
                self.press("B", settle=0.6)
                continue
            if self.screen() or bag_any(self.crisp()):
                self.press("B", settle=1.2)
                continue
            if menus.start_menu(g):
                self.press("B", settle=0.6)
                continue
            if menus.party_screen(self.crisp()):
                self.press("B", settle=1.0)
                continue
            time.sleep(0.3)
            if not (self.screen() or bag_any(self.crisp()) or menus.start_menu(self.gba())):
                return True
        raise Stop("バッグを閉じられない")

    # ---------- 読む ----------
    def top(self):
        """一覧のいちばん上へ（上を押し続け、カーソルが 0 行目で変わらなくなるまで）"""
        bs = self.screen()
        prev = None
        for _ in range(40):
            if bs and bs["cursor"] == 0 and prev is not None and prev["rows"] == bs["rows"]:
                return bs
            prev = bs
            self.press("UP", settle=0.18)
            bs = self.screen()
        raise Stop("バッグの一覧のいちばん上に戻れない")

    def read_all(self):
        """どうぐ のポケットの [(ITEM か名前, 個数)]（一覧の順）。いちばん上から下へ送って読む"""
        bs = self.top()
        seen = []
        idx = 0                     # 一覧での位置（0 始まり）= カーソルの位置
        for _ in range(60):
            row = bs["rows"][bs["cursor"]] if bs and bs["cursor"] is not None else None
            if row is None:
                raise Stop(f"バッグのカーソルが読めない: {bs}")
            name, cnt = row
            if name == "とじる":
                return seen
            seen.append((item_of(name) or name, cnt, idx))
            self.press("DOWN", settle=0.2)
            idx += 1
            bs = self.screen()
        raise Stop("バッグの一覧の終わりが見つからない")

    # ---------- 使う ----------
    def select(self, item):
        """一覧で item を選ぶ（いちばん上から下へ探す）。見つかれば (名前, 個数)"""
        want = I.NAME_JA.get(item, item)
        bs = self.top()
        for _ in range(60):
            name, cnt = bs["rows"][bs["cursor"]]
            if item_of(name) == item or name == want:
                return name, cnt
            if name == "とじる":
                raise Stop(f"バッグに {want} が無い")
            self.press("DOWN", settle=0.2)
            bs = self.screen()
            if not bs or bs["cursor"] is None:
                raise Stop(f"バッグのカーソルが読めない: {bs}")
        raise Stop(f"バッグで {want} が見つからない")

    def use_on(self, item, slot, in_battle=False):
        """item を手持ちの slot 番目（0 始まり）に使う。結果の文を返す（「こうかが ない」なら道具は減らない）。
        バッグの一覧に戻って終わる"""
        name, cnt = self.select(item)
        self.press("A", settle=0.8)
        im = self.wait_for(lambda: item_menu(self.gba()), timeout=2.5, what="道具の小メニュー")
        if im["items"][im["cursor"] or 0] != "つかう":
            raise Stop(f"道具の小メニューのカーソルが「つかう」でない: {im}")
        self.press("A", settle=1.4)
        ps = self.wait_for(lambda: menus.party_screen(self.crisp()), timeout=4.0, what="使う相手を選ぶ手持ち画面")
        for _ in range(8):
            if ps["selected"] == slot:
                break
            self.press("DOWN", settle=0.3)
            ps = menus.party_screen(self.crisp()) or ps
        if ps["selected"] != slot:
            raise Stop(f"手持ち画面のカーソルを {slot} 番目に合わせられない（{ps['selected']}）")
        before = (ps["slots"][slot] or {}).get("hp_frac")
        self.press("A", settle=1.2)
        text = ""
        t0 = time.monotonic()
        retried = False
        seen = []
        while time.monotonic() - t0 < 8.0:            # HP のバーが伸び終わってから文が出る（実機で 4 秒では足りないことがあった）
            t = msg_text(self.crisp())
            if t and (not seen or seen[-1] != t):
                seen.append(t)
            # フィールドでは「いいキズぐすりを ニドリーノに つかった!」と出る（2026-12-09 実機）
            if t and any(w in t for w in ("かいふく", "なおった", "こうかが", "もとに", "げんき", "つかった")):
                text = t
                break
            if not retried and time.monotonic() - t0 > 2.5 and "どのポケモン" in (t or ""):
                # 選んだはずなのに「どのポケモンに つかいますか?」のまま（A が効かなかった）。もう一度だけ押す
                self.log(f"  手持ちを選んだあとも「{t}」のまま。A を押し直す")
                retried = True
                self.press("A", settle=1.0)
            time.sleep(0.2)
        if not text:
            self.log(f"  使ったあとの文が読めない（読めた文: {seen[-4:]}）")
            self.snap("bag_use_notext")
        time.sleep(1.2)                       # HP のバーが伸び終わるのを待つ
        ps2 = menus.party_screen(self.crisp())
        after = (ps2["slots"][slot] or {}).get("hp_frac") if ps2 else None
        if in_battle:
            # 戦闘中: 使うと戦闘の画面に戻り、ターンが進む（文送りは runner が続ける）
            self.log(f"  （戦闘中）{name} を {slot + 1} 番目に使った: {text!r}（HP {before} → {after}）")
            return {"text": text, "hp_before": before, "hp_after": after,
                    "used": bool(text) and "こうかが" not in text}
        # 文を閉じてバッグへ。文がまだ途中・2 つ続くことがあるので、バッグが見えるまで A を押す（2026-12-09 実機:
        # A を1回押しただけでバッグを 4 秒待ち、使えたのに「使えなかった」と判断した）
        for _ in range(6):
            self.press("A", settle=1.2)
            if self.screen():
                break
        else:
            self.snap("bag_use_nobag")
            raise Stop(f"画面が期待どおりにならない: 使ったあとのバッグ（読めた文: {seen[-4:]}）")
        used = (bool(text) and "こうかが" not in text) or (before is not None and after is not None and after > before + 0.01)
        self.log(f"  {name} を {slot + 1} 番目に使った: {text!r}（HP {before} → {after}）")
        return {"text": text, "hp_before": before, "hp_after": after, "used": used}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["read", "use"])
    ap.add_argument("item", nargs="?")
    ap.add_argument("slot", nargs="?", type=int)
    ap.add_argument("--real", action="store_true")
    ap.add_argument("--allow-real", action="store_true")
    a = ap.parse_args(argv)
    if not (a.real and a.allow_real):
        print("実機だけ（--real --allow-real）")
        return 2
    from autoplay import RealSource
    from controller.pad import RealPad
    src, pad = RealSource(int(__import__("os").environ.get("AUTONSW_CAM", 3))), RealPad("COM4", allow_real=True)
    try:
        bt = BagTool(src, pad)
        bt.open_from_field()
        if a.cmd == "read":
            got = bt.read_all()
            print(got)
            bag = {it: n for it, n, _ in got if isinstance(it, str) and it.startswith("ITEM_") and n}
            I.save_bag(bag)
        else:
            print(bt.use_on(a.item, a.slot))
        bt.close_to_field()
    finally:
        pad.close()
        src.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
