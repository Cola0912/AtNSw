"""ポケモンセンターのパソコンで、手持ちのポケモンをボックスにあずける（実機）。画面を読んで確かめながら1つずつ押す。

  python scripts/pc_tool.py deposit 3 4 --real --allow-real     # 4番目・5番目（0 始まり）をあずける（PC の前で上を向いて立っていること）

画面の流れ（2026-12-06 ニビのポケモンセンターで実機の画面を撮って確かめた）:
  A →「レッドは パソコンの スイッチを いれた!」→ A → メニュー（だれかのパソコン / レッドのパソコン / オーキドのパソコン / スイッチをきる）
  → だれかのパソコン → 「だれかの パソコンに せつぞく した!」→「ポケモンの あずかり システムを よびだした!」
  → メニュー（ポケモンを つれていく / ポケモンを あずける / ボックスを せいりする / どうぐを せいりする / さようなら）
  → ポケモンを あずける → あずける画面（左に選んだポケモンの名前、中央に手持ちの列。手のカーソルは 1番目）
  → 1番目から右で 2番目、下で 3〜6番目 → A → 小メニュー（あずける / ようすをみる / マーキング / にがす / やめる）
  → あずける → 「どの ボックスに あずけますか?」（ボックス1 n/30）→ A → 列からいなくなる
  → B →「ボックスそうさを つづけますか?」（はい / いいえ、いいえに矢印）→ A → メニュー → B → メニュー → B → フィールド
- 小メニューの「にがす」は決して選ばない（矢印が1行目の「あずける」にあるときだけ A）。
- 1番目（先頭）はあずけない（手持ちが空になるのを防ぐ。先頭は戦うポケモン）。
- 期待と違う画面になったら、押さずに止まる（Stop）。
"""
import argparse
import difflib
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from recognition import menus, ocr  # noqa: E402
from recognition.names import jp_of_species  # noqa: E402


class Stop(Exception):
    pass


# あずける画面の手持ちの列（GBA 座標）。枠の中の左端の画素が青なら、その枠にポケモンがいる
COLUMN_PROBE = [(92, 68)] + [(141, 20 + 24 * i) for i in range(5)]
NAME_LINE = (6, 76, 96)            # 左の欄の名前（x0, x1, 行の中心）
SUB_ARROW = (166, 176, 41, 121)    # 小メニューの矢印の範囲
SUB_FIRST_ROW = (44, 54)           # 1行目（あずける）の矢印の行の範囲
TOP_MENU = (18, 125, [17, 33, 49, 65], (6, 16))          # 文字の x0, x1, 行の中心, 矢印の x 範囲
STORAGE_MENU = (16, 150, [17, 33, 49, 65, 81], (6, 16))


class PCTool:
    def __init__(self, src, pad, log=print, wait=0.45):
        self.src, self.pad, self.log, self.wait = src, pad, log, wait
        self.cursor = 0
        self.deposited = []            # あずけ終えた [(slot, species)]（あずける前の番号）

    def gba(self):
        return ocr.sample_gba(self.src.frame(), off=(0, 0))

    def press(self, b, settle=None):
        self.pad.press(b, ms=80)
        time.sleep(self.wait if settle is None else settle)

    def wait_for(self, fn, timeout=4.0, what=""):
        t0 = time.monotonic()
        while time.monotonic() - t0 < timeout:
            r = fn()
            # 画像（numpy の配列）を返す関数もある。配列の真偽は決まらないので「得られた」とみなす
            # （2026-12-06 実機で、あずけた直後の確認がこの例外で止まった）
            if r is not None and (isinstance(r, np.ndarray) or r):
                return r
            time.sleep(0.15)
        raise Stop(f"画面が期待どおりにならない: {what}")

    # ---------- 画面を読む ----------
    def dialog(self, g=None):
        g = self.gba() if g is None else g
        return " ".join(l["text"] for l in ocr.read_box(g, "dialog") if l["text"])

    @staticmethod
    def menu(g, spec):
        """白地のメニュー。(項目, 矢印の行の番号 or None)"""
        x0, x1, rows, (ax0, ax1) = spec
        items = [menus.read_dark_line(g, x0, x1, yc) for yc in rows]
        items = [(t.replace("▶", "").strip(), s) for t, s in items]
        if any(s < 0.8 for _, s in items):
            return None, None
        ar = menus._arrow_rows(g, ax0, ax1, rows[0] - 8, rows[-1] + 8)
        cur = None
        if ar:
            c = (ar[0] + ar[1]) / 2
            cur = min(range(len(rows)), key=lambda i: abs(rows[i] - c))
            if abs(rows[cur] - c) > 5:
                cur = None
        return [t for t, _ in items], cur

    @staticmethod
    def column(g):
        """手持ちの列の6枠が埋まっているか（青い枠 = いる）"""
        out = []
        for x, y in COLUMN_PROBE:
            b, gg, r = (int(v) for v in g[y, x])
            out.append(b > gg + 50)
        return out

    @staticmethod
    def cursor_species(g):
        """左の欄の名前を読み、種類に照らす。(種類 or None, 読んだ字)"""
        x0, x1, yc = NAME_LINE
        t, s = menus.read_dark_line(g, x0, x1, yc)
        if not t:
            return None, t
        jp = jp_of_species()
        best = max(((difflib.SequenceMatcher(None, t, n).ratio(), sp) for sp, n in jp.items()), default=(0, None))
        return (best[1] if best[0] >= 0.75 else None), t

    @staticmethod
    def sub_arrow_row(g):
        x0, x1, y0, y1 = SUB_ARROW
        return menus._arrow_rows(g, x0, x1, y0, y1)

    # ---------- 操作 ----------
    def _select(self, spec, want, what):
        """メニューで want を含む項目に矢印を合わせて A"""
        items, cur = self.wait_for(lambda: (lambda r: r if r[0] else None)(self.menu(self.gba(), spec)), what=what)
        idx = next((i for i, t in enumerate(items) if want in t), None)
        if idx is None:
            raise Stop(f"{what} に「{want}」が無い: {items}")
        for _ in range(8):
            if cur == idx:
                break
            if cur is None:
                raise Stop(f"{what} の矢印が読めない")
            self.press("DOWN" if idx > cur else "UP")
            items, cur = self.menu(self.gba(), spec)
        if cur != idx:
            raise Stop(f"{what} で「{want}」に合わせられない")
        self.press("A", settle=0.8)

    def open_deposit(self):
        """PC の前（上向き）から、あずける画面まで"""
        self.press("A", settle=0.8)
        self.wait_for(lambda: "スイッチ" in self.dialog(), what="「パソコンの スイッチを いれた」")
        self.press("A", settle=0.8)
        self._select(TOP_MENU, "だれかの", "パソコンのメニュー")
        self.wait_for(lambda: "せつぞく" in self.dialog(), what="「せつぞく した」")
        self.press("A", settle=0.8)
        self.wait_for(lambda: "よびだした" in self.dialog() or "あずかり" in self.dialog(), what="「あずかり システムを よびだした」")
        self.press("A", settle=0.8)
        self._select(STORAGE_MENU, "あずける", "あずかりシステムのメニュー")
        time.sleep(1.2)
        self.wait_for(lambda: (lambda g: self.column(g)[0] and self.cursor_species(g)[0])(self.gba()),
                      timeout=5.0, what="あずける画面")
        self.cursor = 0

    def move_to(self, slot):
        """手のカーソルを slot 番目へ（0: 左の枠、1..5: 右の列）"""
        if slot == self.cursor:
            return
        if self.cursor == 0:
            self.press("RIGHT")
            self.cursor = 1
        while self.cursor < slot:
            self.press("DOWN")
            self.cursor += 1
        while self.cursor > slot:
            self.press("UP")
            self.cursor -= 1

    def deposit_one(self, slot, species):
        if slot == 0:
            raise Stop("先頭はあずけない")
        g = self.gba()
        col = self.column(g)
        if not col[slot]:
            raise Stop(f"{slot + 1}番目の枠が空: {col}")
        self.move_to(slot)
        sp, raw = self.cursor_species(self.gba())
        if sp != species:
            raise Stop(f"{slot + 1}番目は {species} のはずが、画面の名前は {raw!r}（{sp}）")
        n_before = sum(col)
        self.press("A", settle=0.7)
        ar = self.wait_for(lambda: self.sub_arrow_row(self.gba()), what="小メニュー")
        if not (SUB_FIRST_ROW[0] <= (ar[0] + ar[1]) / 2 <= SUB_FIRST_ROW[1]):
            raise Stop(f"小メニューの矢印が「あずける」に無い（行 {ar}）。にがすを選ばないよう止まる")
        self.press("A", settle=0.9)             # あずける → どの ボックスに
        self.press("A", settle=1.6)             # ボックス1
        g = self.wait_for(lambda: (lambda g_: g_ if sum(self.column(g_)) == n_before - 1 else None)(self.gba()),
                          timeout=5.0, what="あずけた後の手持ちの列")
        self.deposited.append((slot, species))
        self.log(f"  PC: {slot + 1}番目の {species} をあずけた（手持ち {sum(self.column(g))} 匹）")
        # 最後の枠をあずけると、カーソルは1つ上へ動く
        if not self.column(g)[self.cursor]:
            self.cursor = max(1, self.cursor - 1)

    def close(self):
        self.press("B", settle=1.2)            # 「ボックスそうさを つづけますか?」いいえ に矢印
        self.press("A", settle=1.2)
        self.wait_for(lambda: self.menu(self.gba(), STORAGE_MENU)[0], what="あずかりシステムのメニュー")
        self.press("B", settle=1.0)
        self.wait_for(lambda: self.menu(self.gba(), TOP_MENU)[0], what="パソコンのメニュー")
        self.press("B", settle=1.0)

    def deposit(self, targets):
        """targets: [(slot, species)]。後ろの番号から順にあずける（前の番号がずれない）"""
        targets = sorted(targets, reverse=True)
        self.open_deposit()
        try:
            for slot, sp in targets:
                self.deposit_one(slot, sp)
        finally:
            self.close()


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=("deposit",))
    ap.add_argument("slots", nargs="+", type=int)
    ap.add_argument("--real", action="store_true")
    ap.add_argument("--allow-real", action="store_true")
    ap.add_argument("--cam", type=int, default=int(__import__("os").environ.get("AUTONSW_CAM", 3)))
    a = ap.parse_args(argv)
    if not (a.real and a.allow_real):
        sys.exit("実機専用（--real --allow-real）")
    from autoplay import RealSource
    from controller.pad import RealPad
    from battle.brain import load_party, save_party
    party = load_party()
    if 0 in a.slots:
        sys.exit("先頭はあずけない")
    src, pad = RealSource(a.cam), RealPad("COM4", allow_real=True)
    try:
        PCTool(src, pad).deposit([(s, party[s]["species"]) for s in a.slots])
    finally:
        pad.close()
        src.close()
    # あずけ終わった（途中で止まれば Stop で上に抜けて、記録は変えない）: 手持ちの記録から除き、box.json に足す
    import json
    import time
    from common.paths import DATA
    box_path = DATA / "story_replay" / "box.json"
    try:
        box = json.loads(box_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        box = []
    for s in sorted(a.slots, reverse=True):
        mon = party.pop(s)
        box.append({**mon, "box": 1, "deposited_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                    "note": (mon.get("note", "") + " / pc_tool であずけた").strip(" /")})
        print(f"記録: {mon['species']} を手持ちからボックスへ")
    box_path.write_text(json.dumps(box, ensure_ascii=False, indent=1), encoding="utf-8")
    save_party(party)


if __name__ == "__main__":
    main()
