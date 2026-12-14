"""ひでんマシン・わざマシンを手持ちのポケモンに覚えさせる（実機）。画面を読んで確かめながら1つずつ押す。

  python scripts/teach_tool.py list --real --allow-real                    # わざマシンケースの中身を読む
  python scripts/teach_tool.py teach MOVE_CUT 5 0 --real --allow-real      # 6 番目に いあいぎり（1 番目の技を忘れる）

わざマシンは 1 回しか使えないので、ユーザーの許可なしに使わない（2026-12-09「バグで増やしてからなら良いよ」）。
ひでんマシンは何度でも使える。

画面（実機 2026-12-09 で確かめた。GBA の座標）:
- バッグの「たいせつなもの」: どうぐ から右へ 1 つ。行はどうぐと同じ（中心 y = 18 + 16*i、名前 x 88〜215）。
  タウンマップ・おしえテレビ・わざマシンケース・きのみぶくろ…（手に入れた順）
- わざマシンケースを選ぶと右下に「ひらく / とうろく / やめる」、左下の枠に「わざマシンケースを どうしますか?」
- わざマシンケース: 右の一覧に 5 行（中心 y = 18 + 16*i、x 80〜215 に「No28あなをほる ×1」、▶ が選んでいる行）。
  ひでんマシンが先頭、最後は「しまう」
- 選ぶと右下に「つかう / もたせる / やめる」→ つかう → 手持ち画面「どのポケモンに おしえますか?」（下の枠 y 146）
  覚えられるポケモンには「おぼえられる!」。B で戻るとわざマシンケースに戻る
- 選んだあとの文と「わすれさせますか?」→ はい → 技の画面（つよさをみる の技のページ）で忘れる技を選ぶ
"""
import argparse
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from bag_tool import BagTool, Stop, item_menu, msg_text, bag_any as bag_any_  # noqa: E402
from recognition import menus, names  # noqa: E402

ROW_Y = [18 + 16 * i for i in range(6)]
KEY_X = (88, 215)
TM_X = (80, 215)
TM_CASE_INDEX = 2          # たいせつなもの の 3 番目（タウンマップ・おしえテレビ の次。手に入れた順で変わらない）


def jp_of_move(move):
    inv = {v: k for k, v in names.moves_by_jp().items()}
    return inv.get(move)


def _n(s):
    return (s or "").replace(" ", "").replace("?", "")


def key_rows(gba):
    """たいせつなもの の一覧 [(名前, 選んでいるか)]"""
    out = []
    for yc in ROW_Y:
        t, s = menus.read_dark_line(gba, KEY_X[0], KEY_X[1], yc)
        out.append((_n(t).lstrip("▶"), _n(t).startswith("▶")) if s >= 0.75 else ("", False))
    return out


def tm_rows(gba):
    """わざマシンケースの一覧 [(読めた字, 選んでいるか)]。5 行"""
    out = []
    for yc in ROW_Y[:5]:
        t, s = menus.read_dark_line(gba, TM_X[0], TM_X[1], yc)
        t = _n(t)
        hm_badge = gba[yc - 6:yc + 6, 92:104].astype(int).mean() < 110     # 濃い「ひでん」の札（明るさ 82 前後。字の行は 150 以上）
        if s >= 0.75 and not hm_badge:
            out.append((t.lstrip("▶"), t.startswith("▶")))
            continue
        # ひでんマシンの行は字の前に濃い「ひでん」の札があって読めない（2026-12-13 ケースの上に ひでん が並んでいた）。
        # 札の右（x=106〜）から読み、▶ は札の左（x=80〜84）の濃い画素で見る
        t2, s2 = menus.read_dark_line(gba, 106, TM_X[1], yc)
        if s2 >= 0.8 and hm_badge:
            arrow = (gba[yc - 6:yc + 4, 80:85].astype(int).sum(axis=2) < 300).sum() >= 6
            out.append(("HM" + _n(t2), bool(arrow)))
        else:
            out.append(("", False))
    return out


def tm_case_open(gba):
    rows = tm_rows(gba)
    return any(r[0] for r in rows) and (any(r[1] for r in rows) or any("しまう" in r[0] for r in rows)) \
        and any(("×" in r[0] or "メ" in r[0] or "しまう" in r[0] or r[0].startswith("HM")) for r in rows)


def case_menu(gba):
    """わざマシンケースを選んだときの「ひらく / とうろく / やめる」"""
    items = [_n(menus.read_dark_line(gba, 168, 232, yc)[0]) for yc in (114, 130, 146)]
    return items if any("ひらく" in t for t in items) and any("やめる" in t for t in items) else None


def forget_screen(gba):
    """技を忘れる画面（「おぼえているわざ」。左上に紫の枠、その下に緑の説明の枠）か。
    2026-12-13 実機のニドリーノの画面で測った色（BGR）: 紫 (176,122,157)・緑 (175,186,155)"""
    import numpy as np
    g = np.asarray(gba, dtype=float)
    purple = g[30:60, 10:110].reshape(-1, 3).mean(0)
    green = g[80:150, 5:120].reshape(-1, 3).mean(0)
    return bool(np.abs(purple - (176, 122, 157)).max() < 22 and np.abs(green - (175, 186, 155)).max() < 22)


class TeachTool(BagTool):
    def open_tm_case(self):
        """フィールドから バッグ → たいせつなもの → わざマシンケース → ひらく"""
        self.open_from_field()
        self.press("RIGHT", settle=0.8)
        rows = self.wait_for(lambda: (lambda r: r if any(x[0] for x in r) else None)(key_rows(self.crisp())),
                             what="たいせつなもの のポケット")
        names_ = [r[0] for r in rows]
        if "タウンマップ" not in names_[0] and "マシンケース" not in "".join(names_):
            # 一覧のいちばん上が見えていない（前に下の方を選んでいた）: 上へ送る
            for _ in range(12):
                self.press("UP", settle=0.15)
            rows = key_rows(self.crisp())
        for _ in range(12):
            self.press("UP", settle=0.15)
        for _ in range(TM_CASE_INDEX):
            self.press("DOWN", settle=0.25)
        rows = key_rows(self.crisp())
        cur = next((r[0] for r in rows if r[1]), "")
        if "マシンケース" not in cur:
            raise Stop(f"たいせつなもの で わざマシンケース を選べない（選んでいる行 {cur!r}、一覧 {[r[0] for r in rows]}）")
        self.press("A", settle=0.9)
        cm = self.wait_for(lambda: case_menu(self.crisp()), timeout=2.5, what="わざマシンケースの小メニュー")
        self.press("A", settle=1.8)               # ひらく（カーソルは最初 ひらく）
        self.wait_for(lambda: tm_case_open(self.crisp()), timeout=4.0, what=f"わざマシンケース（小メニュー {cm}）")
        return tm_rows(self.crisp())

    def list_tms(self):
        """わざマシンケースの中身 [字]（上から）。いちばん下の しまう まで送って読む"""
        seen = []
        for _ in range(45):       # 前に選んだ所を覚えている。わざマシンが増えて 12 回では上まで戻らない（2026-12-13）
            self.press("UP", settle=0.12)
        for _ in range(70):
            rows = tm_rows(self.crisp())
            cur = next((r[0] for r in rows if r[1]), None)
            if cur is None:
                raise Stop(f"わざマシンケースのカーソルが読めない: {rows}")
            if "しまう" in cur:
                return seen
            seen.append(cur)
            self.press("DOWN", settle=0.2)
        raise Stop("わざマシンケースの終わりが見つからない")

    def select_tm(self, move):
        jp = jp_of_move(move)
        if not jp:
            raise Stop(f"{move} の日本語名が分からない")
        for _ in range(45):       # 前に選んだ所を覚えている。わざマシンが増えて 12 回では上まで戻らない（2026-12-13）
            self.press("UP", settle=0.12)
        for _ in range(70):
            rows = tm_rows(self.crisp())
            cur = next((r[0] for r in rows if r[1]), None)
            if cur is None:
                raise Stop(f"わざマシンケースのカーソルが読めない: {rows}")
            if jp in cur:
                return cur
            if "しまう" in cur:
                raise Stop(f"わざマシンケースに {jp} が無い")
            self.press("DOWN", settle=0.2)
        raise Stop(f"わざマシンケースで {jp} が見つからない")

    def teach(self, move, slot, forget_idx=None):
        """わざマシンケースで move を選び、手持ちの slot 番目に覚えさせる。4 つ覚えていれば forget_idx 番目を忘れる。
        覚えたら True。わざマシンケースの一覧に戻って終わる"""
        jp = jp_of_move(move)
        self.select_tm(move)
        self.press("A", settle=0.9)
        im = self.wait_for(lambda: item_menu(self.crisp()), timeout=2.5, what="つかう/もたせる/やめる")
        if im["items"][0] != "つかう":
            raise Stop(f"小メニューの先頭が「つかう」でない: {im}")
        self.press("A", settle=1.8)
        self.wait_for(lambda: "おしえ" in msg_text(self.crisp()), timeout=4.0, what="「どのポケモンに おしえますか?」")
        for _ in range(slot):
            self.press("DOWN", settle=0.3)
        ps = menus.party_screen(self.crisp())
        if ps and ps.get("selected") is not None and ps["selected"] != slot:
            raise Stop(f"手持ち画面のカーソルを {slot} 番目に合わせられない（{ps['selected']}）")
        self.press("A", settle=1.5)
        learned, asked, seen = False, False, []
        t0 = time.monotonic()
        while time.monotonic() - t0 < 40:
            g = self.crisp()
            if tm_case_open(g):
                break
            t = msg_text(g)
            if t and (not seen or seen[-1] != t):
                seen.append(t)
                self.log(f"  文: {t}")
            if t and "おぼえられない" in t:
                raise Stop(f"{jp} を覚えられない（{t}）")
            if forget_idx is not None and not asked and forget_screen(g):
                # 「わすれさせますか?」の文を読み落としたまま技の画面に来た（2026-12-13 実機: A を押し続けて
                # 1 番目の いあいぎり で「たいせつなわざです」になり止まった）。カーソルは 1 番目から
                asked = True
                self.log("  技を忘れる画面（文は読めなかった）")
                time.sleep(0.6)
                for _ in range(forget_idx):
                    self.press("DOWN", settle=0.5)
                time.sleep(0.4)
                self.press("A", settle=1.5)
                continue
            if t and "わすれさせ" in t and not asked:
                # 「〜を わすれさせますか?」→ はい（カーソルは最初 はい）→ 技の画面
                if forget_idx is None:
                    raise Stop(f"4 つ覚えているが、忘れる技が決まっていない（{t}）")
                asked = True
                time.sleep(0.6)
                self.press("A", settle=2.0)
                # はい のあと「どの わざを わすれさせたい?」が出て、A を押してから技の画面になる
                # （2026-12-13 実機。ここで押した DOWN が抜け、1 番目の技を忘れた）
                if "わすれさせたい" in (msg_text(self.crisp()) or ""):
                    self.press("A", settle=2.5)
                for _ in range(forget_idx):
                    self.press("DOWN", settle=0.5)
                time.sleep(0.4)
                self.press("A", settle=1.5)
                continue
            if t and "あきらめ" in t:
                raise Stop(f"「あきらめますか?」が出た（忘れる技を選べなかった）: {t}")
            t_ = (t or "").replace(" ", "")
            if re.search(r"おぼえた[!！]?$", t_) and "おぼえたい" not in t_ and (jp in t_ or jp[-3:] + "を" in t_ or jp[-2:] + "をおぼえた" in t_):
                # 文の頭が欠けて読めることがある（2026-12-09 実機:「いぎりを おぼえた!」）。技の名前の終わりの 3 字でも認める
                learned = True
            self.press("A", settle=0.9)
        else:
            self.snap("teach_timeout")
            raise Stop(f"覚えさせたあと わざマシンケースに戻らない（文: {seen[-4:]}）")
        self.log(f"  {jp} を {slot + 1} 番目に覚えさせた: {learned}（文: {seen[-3:]}）")
        return learned

    def register_key(self, name="じてんしゃ"):
        """たいせつなもの の name を SELECT ボタンに登録する（じてんしゃ。小メニューの「とうろく」）。
        フィールドから開いて、登録したらフィールドに戻る"""
        self.open_from_field()
        self.press("RIGHT", settle=0.8)
        for _ in range(14):
            self.press("UP", settle=0.15)
        for _ in range(30):
            rows = key_rows(self.crisp())
            cur = next((r[0] for r in rows if r[1]), None)
            if cur is None:
                raise Stop(f"たいせつなもの のカーソルが読めない: {rows}")
            if name in cur:
                break
            if "とじる" in cur:
                raise Stop(f"たいせつなもの に {name} が無い")
            self.press("DOWN", settle=0.25)
        else:
            raise Stop(f"たいせつなもの で {name} が見つからない")
        self.press("A", settle=0.9)
        items = []
        for _ in range(10):
            g = self.crisp()
            items = [(_n(menus.read_dark_line(g, 168, 232, yc)[0]), yc) for yc in (98, 114, 130, 146)]
            if any("とうろく" in t for t, _ in items):
                break
            time.sleep(0.2)
        else:
            raise Stop(f"{name} の小メニューに「とうろく」が無い: {items}")
        # 行は つかう / とうろく / やめる（上に読み取りのゴミの行が入ることがある。2026-12-09 実機 ['キキキキキキ', '01▶つかう', …]）。
        # ▶ のある行から とうろく の行までの差だけ下げる
        rows_ = [t for t, _ in items if t and any(k in t for k in ("つかう", "とうろく", "やめる", "▶"))]
        cur = next((i for i, t in enumerate(rows_) if "▶" in t), None)
        want = next(i for i, t in enumerate(rows_) if "とうろく" in t)
        if cur is None:
            raise Stop(f"{name} の小メニューのカーソルが読めない: {rows_}")
        for _ in range(max(0, want - cur)):
            self.press("DOWN", settle=0.3)
        self.press("A", settle=1.2)
        text = msg_text(self.crisp())
        self.log(f"  {name} を SELECT に登録した（小メニュー {rows_}、文 {text!r}）")
        for _ in range(2):
            if bag_any_(self.crisp()):
                break
            self.press("A", settle=0.8)
        self.close_to_field()
        return True

    def close_case(self):
        """わざマシンケース → バッグ → START → フィールド"""
        for _ in range(4):
            if tm_case_open(self.crisp()):
                self.press("B", settle=1.5)
                continue
            break
        self.close_to_field()


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["list", "teach", "register"])
    ap.add_argument("move", nargs="?")
    ap.add_argument("slot", nargs="?", type=int)
    ap.add_argument("forget", nargs="?", type=int)
    ap.add_argument("--real", action="store_true")
    ap.add_argument("--allow-real", action="store_true")
    a = ap.parse_args(argv)
    if not (a.real and a.allow_real):
        print("実機だけ（--real --allow-real）")
        return 2
    if a.cmd == "teach" and not (a.move or "").startswith("MOVE_"):
        print("teach MOVE_X 手持ちの番号 [忘れる技の番号]")
        return 2
    from autoplay import RealSource
    from controller.pad import RealPad
    src, pad = RealSource(int(__import__("os").environ.get("AUTONSW_CAM", 3))), RealPad("COM4", allow_real=True)
    try:
        tt = TeachTool(src, pad)
        if a.cmd == "register":
            print(tt.register_key(a.move or "じてんしゃ"))
            return 0
        tt.open_tm_case()
        if a.cmd == "list":
            print(tt.list_tms())
        else:
            print(tt.teach(a.move, a.slot, a.forget))
        tt.close_case()
    finally:
        pad.close()
        src.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
