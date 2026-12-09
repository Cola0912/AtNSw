"""手持ちの確認と並び替え（実機）。画面を読んで確かめながら1つずつ押す。レポートは選ばない。

  python scripts/party_tool.py read --real --allow-real              # 手持ち画面を読んで party.json を直す
  python scripts/party_tool.py swap 0 1 --real --allow-real          # 1番目と2番目を入れ替える（0 始まり）
  python scripts/party_tool.py lead SPECIES_CATERPIE --real --allow-real   # その種類を先頭にする

- フィールドで START → カーソルが「ポケモン」にあると読めたときだけ A（レポートには決して進まない）
- 手持ち画面は撮影画像を GBA の画素ごとに取って読む（ocr.sample_gba。縮小した画像より字がはっきりする）
- 読んだ結果（順番・種類・レベル・性別・HPの割合）を data/story_replay/party.json に反映する。
  記録の技・PP・努力値は、種類・性別・レベルの近いものを対応づけて引き継ぐ。記録に無いポケモンは新しく足す（技は野生の決め方の見込み）
- 読んだ画面は data/story_replay/party_screen.json に時刻・一致度つきで残す
- 期待と違う画面になったら、ボタンを押さずに止まる（Stop）。閉じるときは B で戻り、フィールドに戻ったことを確かめる
"""
import argparse
import datetime
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from battle import data as bdata  # noqa: E402
from battle.brain import PARTY, load_party, save_party  # noqa: E402
from common.paths import DATA  # noqa: E402
from recognition import menus, ocr  # noqa: E402
from recognition.localize import to_gba  # noqa: E402

SCREEN_LOG = DATA / "story_replay" / "party_screen.json"


class Stop(Exception):
    pass


def now():
    return datetime.datetime.now().isoformat(timespec="seconds")


class PartyTool:
    def __init__(self, src, pad, log=print, wait=0.45):
        self.src, self.pad, self.log, self.wait = src, pad, log, wait

    # ---------- 画面 ----------
    def gba(self):
        return to_gba(self.src.frame())

    def crisp(self):
        f = self.src.frame()
        return ocr.sample_gba(f, off=(0, 0))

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

    # ---------- 開く・閉じる ----------
    def party_open(self):
        return menus.party_screen(self.crisp())

    def open_party(self):
        """フィールド（または START メニュー）から手持ち画面を開く"""
        ps = self.party_open()
        if ps:
            return ps
        sm = menus.start_menu(self.gba())
        if sm is None:
            self.press("PLUS", settle=0.6)
            sm = self.wait_for(lambda: menus.start_menu(self.gba()), what="START メニュー")
        for _ in range(8):
            if sm["cursor_text"] == "ポケモン":
                break
            if sm["cursor"] is None:
                raise Stop(f"START メニューのカーソルが読めない: {sm}")
            target = sm["items"].index("ポケモン") if "ポケモン" in sm["items"] else None
            if target is None:
                raise Stop(f"START メニューに「ポケモン」が無い: {sm['items']}")
            self.press("DOWN" if target > sm["cursor"] else "UP")
            sm = self.wait_for(lambda: menus.start_menu(self.gba()), what="START メニュー")
        if sm["cursor_text"] != "ポケモン":
            raise Stop(f"カーソルを「ポケモン」に合わせられない: {sm}")
        self.press("A", settle=1.2)
        return self.wait_for(self.party_open, timeout=4.0, what="手持ち画面")

    def close_party(self):
        """手持ち画面 → START メニュー → フィールド"""
        # 手持ち画面から START メニューへ戻る途中の画面（どちらにも見えない）で「閉じた」としないよう、
        # 何も開いていない画面が 0.35 秒あけて2回続いたら閉じたとする（2026-12-06 実機で START メニューが残って止まった）
        clear = 0
        for _ in range(24):
            g = self.gba()
            if menus.party_submenu(g):
                self.press("B")
                clear = 0
                continue
            if self.party_open():
                self.press("B", settle=1.0)
                clear = 0
                continue
            if menus.start_menu(g):
                self.press("B", settle=0.6)
                clear = 0
                continue
            h_, w_ = g.shape[:2]
            if float(g.mean()) < 60 and float(g[h_ // 2 - 24:h_ // 2 + 24, w_ // 2 - 24:w_ // 2 + 24].mean()) < 40:
                # 画面の真ん中（主人公のまわり）まで暗い。小さな部屋は周りが真っ黒で全体の平均だけでは暗転と区別できない
                # （2026-12-09 実機: サントアンヌ号の客室で閉じられなかった）
                clear = 0             # 画面の切り替え（暗転）の途中。閉じたかはまだ分からない
                time.sleep(0.25)
                continue
            clear += 1
            if clear >= 3:
                return True
            time.sleep(0.35)
        raise Stop("メニューを閉じられない")

    # ---------- 読む ----------
    def read(self):
        ps = self.open_party()
        # 2回読んで同じなら確定（アイコンの動きなどで1回だけ読み違えることがある）
        time.sleep(0.3)
        ps2 = self.party_open()
        key = lambda p: [(s.get("species"), s.get("level"), s.get("gender")) for s in p["slots"]]  # noqa: E731
        if not ps2 or key(ps) != key(ps2):
            raise Stop(f"手持ち画面の読み取りが2回で合わない: {key(ps)} / {key(ps2) if ps2 else None}")
        self._save_shot(ps)
        return ps

    def _save_shot(self, ps):
        """手持ち画面の画像を data/dataset/party_screen/ に残す（HP の数字の位置を合わせるため。2026-12-06 時点で未実装）。
        data/ は公開リポジトリに入らない。最新の 20 枚だけ残す"""
        try:
            import cv2
            d = DATA / "dataset" / "party_screen"
            d.mkdir(parents=True, exist_ok=True)
            stem = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
            cv2.imwrite(str(d / f"{stem}_gba.png"), self.crisp())
            (d / f"{stem}.json").write_text(json.dumps([{k: s_.get(k) for k in ("species", "level", "hp_frac")}
                                                        for s_ in ps["slots"] if s_.get("present")], ensure_ascii=False),
                                            encoding="utf-8")
            for old in sorted(d.glob("*_gba.png"))[:-20]:
                old.unlink(missing_ok=True)
                old.with_name(old.name.replace("_gba.png", ".json")).unlink(missing_ok=True)
        except Exception:
            pass

    # ---------- 入れ替え ----------
    def move_cursor(self, slot):
        ps = self.party_open()
        for _ in range(8):
            if ps is None:
                raise Stop("手持ち画面でなくなった")
            if ps["selected"] == slot:
                # 押した直後の読みが先に進んで見えることがある（2026-12-10 実機: 6 番目に合わせたつもりが 5 番目と入れ替えた）。
                # 少し待って読み直し、同じなら確定
                time.sleep(0.35)
                ps2 = self.party_open()
                if ps2 is not None and ps2["selected"] == slot:
                    return ps2
                ps = ps2
                continue
            if ps["selected"] is None:
                raise Stop("手持ち画面のカーソルが読めない")
            self.press("DOWN" if slot > ps["selected"] else "UP")
            ps = self.party_open()
        raise Stop(f"カーソルを {slot} 番目に合わせられない")

    def swap(self, a, b):
        """a 番目と b 番目（0 始まり）を入れ替える。入れ替え後の画面を読んで確かめ、読んだ結果を返す"""
        if a == b:
            return self.read()
        before = self.read()
        n = sum(1 for s in before["slots"] if s.get("present"))
        if not (0 <= a < n and 0 <= b < n):
            raise Stop(f"入れ替える番号が手持ちの範囲外: {a}, {b}（{n} 匹）")
        self.move_cursor(a)
        self.press("A", settle=0.6)
        sub = self.wait_for(lambda: menus.party_submenu(self.gba()), what="小メニュー")
        if "ならびかえ" not in sub["items"]:
            raise Stop(f"小メニューに「ならびかえ」が無い: {sub['items']}")
        for _ in range(8):
            if sub["cursor_text"] == "ならびかえ":
                break
            t = sub["items"].index("ならびかえ")
            if sub["cursor"] is None:
                raise Stop(f"小メニューのカーソルが読めない: {sub}")
            self.press("DOWN" if t > sub["cursor"] else "UP")
            sub = self.wait_for(lambda: menus.party_submenu(self.gba()), what="小メニュー")
        if sub["cursor_text"] != "ならびかえ":
            raise Stop(f"カーソルを「ならびかえ」に合わせられない: {sub}")
        self.press("A", settle=0.6)
        ps = self.wait_for(lambda: (lambda p: p if p and "いどう" in p["message"] else None)(self.party_open()),
                           what="「どこに いどうしますか?」")
        self.move_cursor(b)
        self.press("A", settle=1.5)          # 入れ替えのアニメーション
        after = self.wait_for(lambda: (lambda p: p if p and "えらんで" in p["message"] else None)(self.party_open()),
                              timeout=5.0, what="入れ替えの後の手持ち画面")
        def k(s):
            # ニックネームのポケモン（交換で来たもの）は、先頭の枠と右の枠で名前の読みが違う種類になる
            # （2026-12-10 実機: バリヤン → 'ポリゴン' / 'アサナン'）。名前の一致が低い枠は種類を比べない
            # 実機の値: 本当の名前は 一致 0.55〜0.77・次点との差 0.07〜0.24、ニックネームは 0.31〜0.52・差 0.03〜0.05
            sc_ = s.get("scores") or {}
            sc, gap = sc_.get("name"), sc_.get("name_gap")
            nick = (sc is not None and sc < 0.45) or (gap is not None and gap < 0.06)
            sp = None if nick else s.get("species")
            return (sp, s.get("level"), s.get("gender"))
        exp = [k(s) for s in before["slots"]]
        exp[a], exp[b] = exp[b], exp[a]
        got = [k(s) for s in after["slots"]]
        # 読めなかった値（None）は比べない（選択枠の色などで性別が読めないことがある）
        same = len(got) == len(exp) and all(
            all(x is None or y is None or x == y for x, y in zip(g_, e_)) for g_, e_ in zip(got, exp))
        if not same:
            raise Stop(f"入れ替えの結果が期待と違う: 期待 {exp} / 画面 {got}")
        return after


    # ---------- フィールドで使う技（フラッシュ など） ----------
    def pick_submenu(self, name):
        """開いている小メニューで name にカーソルを合わせる（読めた小メニューを返す）"""
        sub = self.wait_for(lambda: menus.party_submenu(self.gba()), what="小メニュー")
        if name not in sub["items"]:
            raise Stop(f"小メニューに「{name}」が無い: {sub['items']}")
        for _ in range(10):
            if sub["cursor_text"] == name:
                return sub
            if sub["cursor"] is None:
                raise Stop(f"小メニューのカーソルが読めない: {sub}")
            self.press("DOWN" if sub["items"].index(name) > sub["cursor"] else "UP")
            sub = self.wait_for(lambda: menus.party_submenu(self.gba()), what="小メニュー")
        raise Stop(f"カーソルを「{name}」に合わせられない: {sub}")

    def field_move(self, slot, name):
        """フィールドで slot 番目（0 始まり）のポケモンの技 name（小メニューの表示、例 フラッシュ）を使う。
        小メニューでは、覚えているフィールドの技が つよさをみる より上に並ぶ（pokefirered party_menu.c SetPartyMonFieldSelectionActions）"""
        self.open_party()
        self.move_cursor(slot)
        self.press("A", settle=0.6)
        self.pick_submenu(name)
        self.press("A", settle=1.0)
        # 手持ち画面が閉じて技の演出 → フィールドに戻る。メニューが残っていれば B で閉じる
        return self.close_party()

    def fly(self, slot, moves, name="そらをとぶ"):
        """slot 番目のポケモンの そらをとぶ で、地図のカーソルを moves（十字キーの列）の通りに動かして A で決める。
        地図のカーソルは十字キー 1 回で 1 マス動く（region_map.c HandleRegionMapInput: 押された最初のフレームで
        動き始め、4 フレームで 1 マス）。短く押して、動き終わるまで間をあける。
        決めたあとは とぶ演出 → 着地先のフィールド。着地の確かめは呼ぶ側（位置推定）で行う"""
        self.open_party()
        self.move_cursor(slot)
        self.press("A", settle=0.6)
        self.pick_submenu(name)
        self.press("A", settle=2.5)            # 手持ち画面が閉じて地図が開く（暗転をはさむ）
        for d in moves:
            self.pad.press(d, ms=50)
            time.sleep(0.2)
        time.sleep(0.3)
        self.press("A", settle=1.0)

    # ---------- 性格（つよさをみる → トレーナーメモ） ----------
    def nature(self, slot):
        """slot 番目（0 始まり）の性格を、つよさをみる の画面のトレーナーメモで読む。読んだら手持ち画面へ戻る。
        返り値 (性格, メモの文)"""
        from recognition.nature import parse
        self.move_cursor(slot)
        self.press("A", settle=0.6)
        sub = self.wait_for(lambda: menus.party_submenu(self.gba()), what="小メニュー")
        if sub["cursor_text"] != "つよさをみる":
            raise Stop(f"小メニューのカーソルが「つよさをみる」に無い: {sub}")
        self.press("A", settle=1.5)
        found, text = None, ""
        t0 = time.monotonic()
        while time.monotonic() - t0 < 4.0:
            lines = ocr.read_box(self.crisp(), "memo")
            text = " / ".join(l["text"] for l in lines if l["text"])
            n = parse(lines[0]["text"]) if lines and lines[0]["text"] else None
            if n and lines[0]["score"] >= 0.85:
                if found == n:
                    break                      # 2回続けて同じ性格なら確定
                found = n
            time.sleep(0.3)
        else:
            found = None
        self.press("B", settle=1.5)            # 手持ち画面へ戻る（小メニューが開いたまま）
        self.wait_for(lambda: menus.party_submenu(self.gba()), timeout=4.0, what="小メニュー（つよさをみる から戻る）")
        self.press("B", settle=0.6)            # 小メニューを閉じる
        self.wait_for(self.party_open, timeout=4.0, what="手持ち画面")
        if not found:
            raise Stop(f"性格を読めない（メモ: {text!r}）")
        return found, text


# ---------- 記録（party.json）との突き合わせ ----------

def reconcile(party, screen):
    """画面の並び（screen["slots"]）に記録を合わせる。戻り値 (新しい記録, 変更点の説明 [str])"""
    left = list(enumerate(party))
    out, notes = [], []
    for i, s in enumerate(screen["slots"]):
        if not s.get("present"):
            continue
        sp, lv, gd = s.get("species"), s.get("level"), s.get("gender")
        if sp is None:
            raise Stop(f"{i + 1} 番目の種類が読めない（{s.get('name')}）")
        cands = [(j, r) for j, r in left if r["species"] == sp and (gd is None or r.get("gender") in (None, gd))]
        if not cands:
            # ゲームの中の人と交換したポケモンはニックネームが付いていて、名前から種類を引くと別の種類になる
            # （2026-12-09 任意コード実行の準備のカモネギ・バリヤード）。同じ並びの交換のポケモンでレベルが合えばそれとみなす
            tr = [(j, r) for j, r in left if r.get("ot") and (lv is None or abs((r.get("level") or 0) - lv) <= 3)
                  and (gd is None or r.get("gender") in (None, gd))]
            if len(tr) > 1:
                # 交換のポケモンが何匹も合うときは、同じ並びのもの。無ければレベルがいちばん近いもの（2 匹が同じ近さなら決めない）
                # （2026-12-10 実機: 並べ替えのあと先頭のカモネギ Lv22 を ハッサム と読み、カモネギ Lv22・バリヤード Lv24 の
                # どちらとも決められず、記録に無いハッサムを足してカモネギを消した）
                same = [t for t in tr if t[0] == i]
                if same:
                    tr = same
                elif lv is not None:
                    tr.sort(key=lambda t: ((t[1].get("level") or 0) > lv, abs((t[1].get("level") or 0) - lv)))
                    d0 = abs((tr[0][1].get("level") or 0) - lv)
                    d1 = abs((tr[1][1].get("level") or 0) - lv)
                    tr = tr[:1] if d0 < d1 else []
                else:
                    tr = []
            if tr:
                notes.append(f"{i + 1}番目: 名前の読み {s.get('name')!r}（{sp}）は交換の {tr[0][1]['species']} のニックネームとみなす")
                sp = tr[0][1]["species"]
                cands = tr
        if cands:
            # レベルが画面以下で最も近いもの（レベルは下がらない）
            cands.sort(key=lambda t: (lv is not None and t[1]["level"] > lv, abs((lv or t[1]["level"]) - t[1]["level"])))
            j, r = cands[0]
            left = [t for t in left if t[0] != j]
            r = dict(r)
            if lv is not None and lv != r["level"]:
                notes.append(f"{i + 1}番目 {sp}: レベル {r['level']} → {lv}（画面）")
                r["level"] = lv
            if gd and r.get("gender") != gd:
                notes.append(f"{i + 1}番目 {sp}: 性別 {r.get('gender')} → {gd}（画面）")
                r["gender"] = gd
        else:
            moves = bdata.wild_moves(sp, lv or 5)
            r = {"species": sp, "level": lv, "gender": gd, "moves": moves,
                 "pp": [bdata.moves().get(m, {}).get("pp") for m in moves],
                 "note": f"{now()[:10]} 手持ち画面で初めて確認。技は野生の決め方からの見込み（未確認）"}
            notes.append(f"{i + 1}番目 {sp} Lv{lv} {gd or ''}: 記録に無いので足した")
        r["hp_frac_seen"] = s.get("hp_frac")
        r["screen_seen_at"] = now()
        out.append(r)
    for j, r in left:
        notes.append(f"記録の {r['species']} Lv{r['level']} {r.get('gender') or ''} は手持ちに無い（預けた・逃がした?）。記録から外した")
    return out, notes


def save_screen(screen, path=SCREEN_LOG):
    path.write_text(json.dumps({"t": now(), "source": "手持ち画面（実機の撮影を ocr.sample_gba で読んだ）", **screen},
                               ensure_ascii=False, indent=1), encoding="utf-8")


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["read", "swap", "lead"])
    ap.add_argument("args", nargs="*")
    ap.add_argument("--real", action="store_true")
    ap.add_argument("--allow-real", action="store_true")
    ap.add_argument("--cam", type=int, default=3)
    ap.add_argument("--port", default="COM4")
    ap.add_argument("--keep-open", action="store_true", help="終わっても手持ち画面を閉じない")
    ap.add_argument("--no-save", action="store_true", help="party.json を書き換えない")
    a = ap.parse_args(argv)
    if not (a.real and a.allow_real):
        print("実機だけで動く（--real --allow-real）。仮想ゲームには手持ち画面が無い")
        return 2
    from autoplay import RealSource
    from controller.pad import RealPad
    src = RealSource(a.cam)
    pad = RealPad(a.port, allow_real=True)
    tool = PartyTool(src, pad)
    try:
        if a.cmd == "read":
            screen = tool.read()
        elif a.cmd == "swap":
            x, y = int(a.args[0]), int(a.args[1])
            screen = tool.swap(x, y)
        else:
            sp = a.args[0]
            cur = tool.read()
            idx = [i for i, s in enumerate(cur["slots"]) if s.get("species") == sp]
            if not idx:
                raise Stop(f"{sp} が手持ちに無い")
            screen = tool.swap(0, idx[0]) if idx[0] != 0 else cur
        for i, s in enumerate(screen["slots"]):
            if s.get("present"):
                print(f"  {i + 1}: {s['name']} Lv{s['level']} {s['gender'] or '-'} HP {s['hp_frac']:.0%}"
                      f"  （名前の一致 {s['scores']['name']}）")
        save_screen(screen)
        if not a.no_save:
            party, notes = reconcile(load_party(), screen)
            bak = PARTY.with_name(f"party.json.bak_{datetime.datetime.now():%Y%m%d_%H%M%S}")
            bak.write_text(PARTY.read_text(encoding="utf-8"), encoding="utf-8")
            save_party(party)
            for n in notes:
                print("  記録:", n)
            print(f"party.json を更新した（前の版: {bak.name}）")
        if not a.keep_open:
            tool.close_party()
        return 0
    except Stop as e:
        print("停止:", e)
        try:
            pad.cancel()
        except Exception:
            pass
        return 1
    finally:
        pad.close()
        src.close()


if __name__ == "__main__":
    sys.exit(main())
