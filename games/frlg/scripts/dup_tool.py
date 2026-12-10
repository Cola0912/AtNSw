"""メールバグで道具を増やす（実機）。画面を読んで確かめながら 1 回ずつ押す。

  python scripts/dup_tool.py dup ITEM_NUGGET --times 10 --real --allow-real     # きんのたまを 10 個増やす
  python scripts/dup_tool.py dup ITEM_CARBOS --upto 5 --real --allow-real       # バッグの数が 5 になるまで

しくみ（pokefirered の party_menu.c / mail_data.c で確かめた。2026-12-10 実機で 1 個増えるのを確かめた）:
- メールの枠（手持ち用 6 個）が全部埋まっていると、メールを渡しても付かない（GiveMailToMon が失敗する）。
  道具を持っているポケモンにバッグからメールを渡すと、取り替えで前の道具がバッグに戻るのに、ポケモンは前の道具を持ったまま
  → 道具が 1 個増え、メールが 1 枚へる
- 増やす役はバリヤン（バリヤード）だけ。メールバグでメールの番号 0 を指したままなので、メールの画面には前のメール（アーボ）が出る。
  メールの番号を持たない（0xFF）ポケモンでやると範囲外に書き込む（日本語版はポケモンのデータが壊れる）ので、
  メールの画面の 1 語目が空（緑の線）なら押さずに止まる
- ほかの 5 匹はメールを持ったまま（外すと枠が空き、増えなくなる）

手順（どれも画面で確かめる。期待と違えば押さずに止まる）:
1. バッグ（どうぐ）で増やす道具 → もたせる → バリヤン（持っている道具と取り替え）。バリヤンが道具を持つ
2. レトロメール → もたせる → バリヤン →「すでに 〜を もっています」→「とりかえますか?」はい →
   メールの画面（1 語目が前のメール）→ START → はい → バッグに戻る。メールの数が 1 へる
3. 2 を回数だけくり返す。最後に道具の数を読む（バリヤンが 1 個持っているぶんは数に入らない）
"""
import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from battle import items as I  # noqa: E402
from battle.brain import load_party  # noqa: E402
from recognition import menus  # noqa: E402
from recognition.bag import CTX_Y, bag_screen  # noqa: E402
from bag_tool import BagTool, Stop, item_of, msg_text  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
LOG = ROOT / "data" / "research" / "dup_log.jsonl"
MAIL = "ITEM_RETRO_MAIL"
HOLDER = "SPECIES_MR_MIME"


def mail_screen(gba):
    """メールを書く画面なら {"first": "word" / "blank", "confirm": bool}、違えば None。
    2026-12-10 実機の画面（logs/dup_ref/mail_screen.png・mail_confirm.png）で決めた GBA の座標:
    空の欄は緑の線（y 28〜29）。2 つ目の欄（x 64〜106）が空の線なのでメールの画面と分かる。
    1 つ目の欄（x 22〜58）に濃い字があり緑の線が無ければ、前のメールの言葉が入っている。
    「これで いいですか?」の はい/いいえ の枠が出ると x 176〜220・y 72〜108 に濃い字が出る"""
    if gba is None:
        return None
    a = gba.astype(int)

    def ratio(x0, y0, x1, y1):
        r = a[y0:y1, x0:x1].reshape(-1, 3)
        dark = (r.sum(1) < 250).mean()
        green = ((r[:, 1] > r[:, 2] + 30) & (r[:, 1] > r[:, 0] + 10)).mean()
        return dark, green

    # 2 行目の 3 つの欄が空の線（y 44〜45）で、行のあいだ（y 35〜41）に緑が無いこと（草むらの緑と見分ける）
    if any(ratio(x, 44, x + 38, 46)[1] < 0.5 for x in (26, 82, 138)):
        return None
    if ratio(26, 35, 176, 41)[1] > 0.02:
        return None
    _, g2 = ratio(64, 27, 106, 30)
    if g2 < 0.3:
        return None
    d1, _ = ratio(22, 19, 58, 30)
    _, g1 = ratio(22, 27, 64, 30)
    first = "word" if (d1 > 0.05 and g1 < 0.1) else ("blank" if g1 > 0.3 else "unknown")
    dyn, _ = ratio(176, 72, 220, 108)
    return {"first": first, "confirm": dyn > 0.04}


def foot_text(gba):
    """手持ち画面の下の文（2 行）。「すでに」「とりかえますか?」など"""
    out = []
    for yc in (128, 145):
        t, s = menus.read_dark_line(gba, 25, 215, yc)
        if s >= 0.8 and t.strip():
            out.append(t.strip())
    return " ".join(out) or msg_text(gba)


def yes_cursor(gba):
    """はい/いいえ の ▶ が はい にあるか"""
    t, s = menus.read_dark_line(gba, 165, 225, 82)
    return s >= 0.8 and "はい" in t and "▶" in t[:2]


class Dup(BagTool):
    def __init__(self, src, pad, log=print):
        super().__init__(src, pad, log=log)
        party = load_party()
        idx = [i for i, p in enumerate(party) if p["species"] == HOLDER]
        if len(idx) != 1:
            raise Stop(f"手持ちにバリヤードが 1 匹いない（{idx}）")
        self.slot = idx[0]
        self.level = party[self.slot].get("level")
        others = [p["species"] for i, p in enumerate(party) if i != self.slot and p.get("item") != MAIL]
        if others or len(party) != 6:
            raise Stop(f"ほかの 5 匹がメールを持っていない（記録: {others}）。枠が埋まらないので増えない")

    # ---------- ポケット ----------
    def to_pocket(self, item):
        """item の入っているポケットへ（ボールは どうぐ → たいせつなもの → ボール の右端。端で止まる）"""
        if item.endswith("_BALL"):
            for _ in range(2):
                self.press("RIGHT", settle=0.7)
            bs = self.wait_for(self.screen, timeout=3.0, what="バッグ（ボール）")
            if not any("ボール" in n for n in bs["names"]):
                raise Stop(f"ボールのポケットに移れない: {bs['names']}")
            return bs
        return self.to_items_pocket()

    def count(self, item):
        """バッグの数（バリヤンに持たせて 0 個になると一覧から消える。そのときは 0）"""
        try:
            return self.select(item)[1]
        except Stop as e:
            if "無い" in str(e):
                return 0
            raise

    # ---------- 小さな手順 ----------
    def select(self, item):
        """いまのカーソルの行が item ならそのまま（毎回いちばん上から探すと遅い）。違えば上から探す"""
        bs = self.screen()
        if bs and bs["cursor"] is not None:
            name, cnt = bs["rows"][bs["cursor"]]
            if item_of(name) == item:
                return name, cnt
        return super().select(item)

    def give_menu(self):
        """道具の小メニューで もたせる を選ぶ（小メニューは開いたとき先頭の行にいる）"""
        rows = []
        t0 = time.monotonic()
        while time.monotonic() - t0 < 2.5:            # 開いた直後は上の行しか読めない（2026-12-10 実機）。やめる まで出るのを待つ
            g = self.crisp()                          # to_gba だと 2 行目から下が読めない（2026-12-10 実機）
            rows = []
            for yc in CTX_Y:
                t, s = menus.read_dark_line(g, 168, 232, yc)
                rows.append(t if s >= 0.8 else "")
            if any("やめる" in t for t in rows) and any("もたせる" in t for t in rows):
                break
            time.sleep(0.15)
        filled = [i for i, t in enumerate(rows) if t.strip()]
        k = next((i for i in filled if "もたせる" in rows[i]), None)
        if not filled or k is None:
            raise Stop(f"道具の小メニューに もたせる が無い: {rows}")
        for _ in range(filled.index(k)):
            self.press("DOWN", settle=0.25)
        self.press("A", settle=1.2)
        ps = self.wait_for(lambda: menus.party_screen(self.crisp()), timeout=4.0, what="もたせる相手の手持ち画面")
        if "もたせ" not in (ps.get("message") or ""):
            raise Stop(f"手持ち画面の文が「もたせますか」でない: {ps.get('message')!r}")
        return ps

    def to_holder(self, ps):
        for _ in range(8):
            if ps["selected"] == self.slot:
                break
            self.press("DOWN", settle=0.3)
            ps = menus.party_screen(self.crisp()) or ps
        sl = ps["slots"][self.slot] if ps and ps.get("slots") else {}
        if ps["selected"] != self.slot or (self.level and sl.get("level") != self.level):
            raise Stop(f"手持ちの {self.slot + 1} 番目（バリヤン Lv{self.level}）に合わせられない: "
                       f"{ps['selected']} / Lv{sl.get('level')}")
        self.press("A", settle=1.2)

    def wait_text(self, words, timeout=4.0):
        t0 = time.monotonic()
        last = ""
        while time.monotonic() - t0 < timeout:
            last = foot_text(self.crisp())
            if any(w in last for w in words):
                return last
            time.sleep(0.15)
        raise Stop(f"文 {words} が出ない（読めた文: {last!r}）")

    def swap_yes(self):
        """「すでに 〜を もっています」→ A →「とりかえますか?」はい"""
        self.wait_text(("すでに", "もっています"))
        self.press("A", settle=0.9)
        self.wait_text(("とりかえ", "かえますか"))
        if not yes_cursor(self.crisp()):
            raise Stop("「とりかえますか?」の はい にカーソルが無い")
        self.press("A", settle=0.3)

    def back_to_bag(self, timeout=6.0):
        t0 = time.monotonic()
        while time.monotonic() - t0 < timeout:
            bs = self.screen()
            if bs and bs["cursor"] is not None:
                return bs
            t = foot_text(self.crisp())
            if t and ("もたせ" in t or "あずか" in t):
                self.press("A", settle=0.6)
                continue
            time.sleep(0.2)
        raise Stop("バッグに戻らない")

    # ---------- 道具をバリヤンに持たせる ----------
    def give_item(self, item):
        name, cnt = self.select(item)
        self.press("A", settle=0.8)
        ps = self.give_menu()
        self.to_holder(ps)
        t = self.wait_text(("すでに", "もっています", "もたせた"), timeout=4.0)
        if "もたせた" in t:
            self.press("A", settle=0.8)
        else:
            self.swap_yes()
        self.back_to_bag()
        self.log(f"  バリヤンに {name} を持たせた（バッグ {cnt} → {cnt - 1 if cnt else '?'}）")

    # ---------- 1 回増やす ----------
    def dup_once(self):
        name, mails = self.select(MAIL)
        if not mails or mails < 1:
            raise Stop("レトロメールが無い")
        self.press("A", settle=0.8)
        ps = self.give_menu()
        self.to_holder(ps)
        self.swap_yes()
        ms = None
        t0 = time.monotonic()
        while time.monotonic() - t0 < 5.0 and not ms:
            ms = mail_screen(self.crisp())
            if not ms:
                time.sleep(0.2)
        if not ms:
            raise Stop("メールの画面が出ない")
        time.sleep(0.4)
        ms = mail_screen(self.crisp()) or ms
        if ms["first"] != "word":
            self.snap("dup_mail_not_stale")
            raise Stop(f"メールの画面の 1 語目が前のメールでない（{ms['first']}）。メールの枠が空いている?"
                       " 押さずに止まる（手で やめる を選ぶ）")
        self.press("PLUS", settle=0.8)
        ms2 = mail_screen(self.crisp())
        if not ms2 or not ms2["confirm"]:
            raise Stop(f"「これで いいですか?」が出ない（{ms2}）")
        self.press("A", settle=1.5)
        bs = self.back_to_bag()
        row = bs["rows"][bs["cursor"]]
        if item_of(row[0]) != MAIL or row[1] != mails - 1:
            raise Stop(f"戻ったバッグでメールの数が 1 へっていない（{mails} → {row}）")
        return mails - 1


def log_event(rec):
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def set_holder_item(item):
    from battle.brain import save_party
    party = load_party()
    for p in party:
        if p["species"] == HOLDER:
            p["item"] = item
    save_party(party)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["dup"])
    ap.add_argument("item")
    ap.add_argument("--times", type=int)
    ap.add_argument("--upto", type=int, help="バッグの数がこの数になるまで（バリヤンが持つ 1 個は数えない）")
    ap.add_argument("--keep-mail", type=int, default=5, help="メールをこの枚数は残す")
    ap.add_argument("--real", action="store_true")
    ap.add_argument("--allow-real", action="store_true")
    a = ap.parse_args(argv)
    if not (a.real and a.allow_real):
        print("実機だけ（--real --allow-real）")
        return 2
    if a.item == MAIL:
        print("レトロメールは増やせない（増やす道具に使う）")
        return 2
    from autoplay import RealSource
    from controller.pad import RealPad
    src, pad = RealSource(int(__import__("os").environ.get("AUTONSW_CAM", 3))), RealPad("COM4", allow_real=True)
    party = load_party()
    held = next((p.get("item") for p in party if p["species"] == HOLDER), None)
    try:
        d = Dup(src, pad)
        d.open_from_field()
        d.to_pocket(a.item)
        if held != a.item:
            d.give_item(a.item)
            set_holder_item(a.item)
            held = a.item
        cnt = d.count(a.item)
        d.to_pocket(MAIL)
        n_target = a.times if a.times is not None else max(0, (a.upto or 0) - (cnt or 0))
        print(f"{I.NAME_JA.get(a.item, a.item)}: バッグ {cnt}・バリヤンが 1 個。{n_target} 回増やす")
        done = 0
        mails = None
        t0 = time.monotonic()
        for k in range(n_target):
            _, mails = d.select(MAIL)
            if mails is not None and mails <= a.keep_mail:
                print(f"レトロメールが {mails} 枚になった。止める")
                break
            mails = d.dup_once()
            done += 1
            if done % 5 == 0 or k == n_target - 1:
                print(f"  {done} 回（メール {mails} 枚、{time.monotonic() - t0:.0f} 秒）", flush=True)
        d.to_pocket(a.item)
        cnt2 = d.count(a.item)
        print(f"{I.NAME_JA.get(a.item, a.item)}: バッグ {cnt} → {cnt2}（{done} 回）・メール {mails}")
        bag = I.load_bag()
        if cnt2 is not None:
            bag[a.item] = cnt2
        if mails is not None:
            bag[MAIL] = mails
        I.save_bag(bag)
        log_event({"t": time.strftime("%Y-%m-%dT%H:%M:%S"), "item": a.item, "times": done,
                   "bag_before": cnt, "bag_after": cnt2, "mail_after": mails})
        d.close_to_field()
    finally:
        pad.close()
        src.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
