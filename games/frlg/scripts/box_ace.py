"""ボックス名を使う任意コード実行（Switch 版ファイアレッド日本語版）の手作業を自動にする道具。

2026-12-10 ユーザー「名前の入力とか、わかってる操作はスクリプト組んで欲しい」。実機で確かめた操作だけを入れてある:
  names   … ボックスの見出しにいる状態から、ボックス名をまとめて書き換える（1 個ずつ名前欄を撮って logs/box_ace/ に残す）
  type    … 名前入力画面が開いている状態で、文字列を打つ（確定はしない）。ニックネームなどにも使える
  save    … フィールドでレポートを書く（メニューの ▶ を読んで レポート に合わせる。白い窓が見えなければ何も押さない）
  swap    … ボックス整理の見出しから、ボックス 3 の 2 番目（入れ替え役）と 3 番目（0xFFC9）を 2 回入れ替えて元に戻す
  ramwriter … flag3 の簡易版バイナリエディタに 0x180 バイトを、表示を読んで確かめながら入れる

ボックス名の組は data/research/ace/flag3_box_names.json（ゲーム由来のコードなので data/ 以下だけに置く）。
任意コード実行（swap）の前には必ず save を済ませること（2026-12-09 ユーザーの指示）。

名前入力画面で分かったこと（実機）:
  - 開いた直後はカナのページの左上、名前は空。−（SELECT）で カナ→かな→ABC。ページを変えた直後の入力は落ちやすいので 1 秒待つ
  - 4 段 × 18 列（5 文字ごとの切れ目も 1 列）。空白はかなページ 2 段目 15 列、゛ 16 列、゜ 17 列。その右に空きの 18 列がある
  - 8 文字目を打つと おわる へ飛ぶ。左を押すと (3 段, 18 列) に戻る。18 列で A を押すと最後の 1 文字が消える
  - 8 文字目の濁点・半濁点は、戻ってから ゛/゜ の上で A（カーソルの桃色の枠を読んで合わせる）
  - R はヘルプが開く（濁点にはならない）。確定は PLUS（おわる へ移るだけ）→ A
  - 末尾の空白は消えずに残る（pokefirered の SaveInputText）
"""
import argparse
import json
import os
import sys
import threading
import time
import unicodedata
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts")); sys.path.insert(0, str(ROOT / "src"))
from autoplay import RealSource  # noqa: E402
from controller.pad import RealPad  # noqa: E402
from recognition.localize import to_gba  # noqa: E402
from recognition.band import decode as band_decode  # noqa: E402
from telemetry.client import Telemetry  # noqa: E402

NAMES_JSON = ROOT / "data/research/ace/flag3_box_names.json"
RAM_TXT = ROOT / "data/research/ace/web/flag3_ramwriter.txt"
LOG = ROOT / "logs/box_ace"

K = ['アイウエオ_ナニヌネノ_ヤユヨ！？', 'カキクケコ_ハヒフヘホ_ワヲン　゛゜', 'サシスセソ_マミムメモ_ャュョッー', 'タチツテト_ラリルレロ_ァィゥェォ']
H = ['あいうえお_なにぬねの_やゆよ！？', 'かきくけこ_はひふへほ_わをん　゛゜', 'さしすせそ_まみむめも_ゃゅょっー', 'たちつてと_らりるれろ_ぁぃぅぇぉ']
A = ['ＡＢＣＤＥＦＧＨＩＪＫＬＭＮＯＰＱＲＳ', 'ＴＵＶＷＸＹＺ_０１２３４５６７８９', 'ａｂｃｄｅｆｇｈｉｊｋｌｍｎｏｐｑｒｓ', 'ｔｕｖｗｘｙｚ_。・…『』「」／♂♀']
PAGES = {'K': K, 'H': H, 'A': A}
ORDER = ['K', 'H', 'A']


class Io:
    """撮影とパッド。動いている間は、デバッグ表示（scripts/debug_server.py）へ映像と状態も送る。

    送り先がいなくても失敗しても止まらない（telemetry は例外を握りつぶす）。
    これが無いと、ブラウザーの表示は道具を動かしている間ずっと DISCONNECTED のままになる。
    """

    def __init__(self, note="デバッグシステムの道具"):
        self.src = RealSource(3)
        self.pad = RealPad("COM4", allow_real=True)
        self.tm = Telemetry(mode="DEBUG")
        self.tm.set(system="RUNNING", mode="DEBUG", goal=note)
        self.tm.log(f"{note}を始めた", cat="debug")
        self._stop = threading.Event()
        self._th = threading.Thread(target=self._pump, daemon=True)
        self._th.start()

    def _pump(self):
        """5 回/秒 GBA 画面を、1 秒に 1 回は状態も送る（撮影は Capture のスレッドの写しを取るだけ）"""
        last_state = 0.0
        while not self._stop.wait(0.2):
            try:
                f = self.src.frame()
                g = to_gba(f)
                self.tm.image(g)
                if time.time() - last_state >= 1.0:
                    last_state = time.time()
                    extra = {}
                    b = band_decode(g)           # 状態表示の帯が出ていれば、そこから位置と乱数を取る
                    if b:
                        extra = {'pos': [f"{b['map_group']}-{b['map_num']}", b['x'], b['y']],
                                 'rng': f"{b['rng']:08X}", 'screen': '帯あり'}
                    self.tm.frame(frame=f, force=True, **extra)
            except Exception:
                pass

    def note(self, text):
        """いま何をしているかをデバッグ表示に出す"""
        self.tm.set(goal=text); self.tm.log(text, cat="debug")

    def close(self):
        self._stop.set()
        try:
            self._th.join(timeout=1.0)
            self.tm.log("道具を終えた", cat="debug")
        except Exception:
            pass
        self.pad.close(); self.src.close()

    def big(self):
        return cv2.resize(to_gba(self.src.frame()), None, fx=3, fy=3, interpolation=cv2.INTER_NEAREST)

    def gba(self):
        return to_gba(self.src.frame())

    def press(self, *keys, ms=70, gap=0.5):
        for k in keys:
            if isinstance(k, (int, float)):
                time.sleep(k); continue
            self.pad.press(k, ms=ms); self.tm.input(k, ms=ms); time.sleep(gap)

    def shot(self, name):
        LOG.mkdir(parents=True, exist_ok=True)
        im = self.big(); cv2.imwrite(str(LOG / name), im); return im


# ---------------------------------------------------------------- 名前入力
def _where(ch, cur):
    if ch == ' ': ch = '　'
    cands = [(p, r, row.find(ch)) for p, rows in PAGES.items() for r, row in enumerate(rows) if row.find(ch) >= 0]
    if not cands: raise SystemExit(f'キーボードに無い文字: {ch!r} U+{ord(ch):04X}')
    return next((x for x in cands if x[0] == cur), cands[0])


def plan(text):
    chars = []
    for ch in text:
        d = unicodedata.normalize('NFD', ch)
        chars.append((d[0], '゛' if d[1] == '゙' else '゜') if len(d) == 2 and d[1] in '゙゚' else (ch, None))
    if len(chars) > 8: raise SystemExit(f'8 文字を超えている: {text}')
    st = {'p': 'K', 'r': 0, 'c': 0}
    keys = []

    def goto(p, r, c):
        if st['p'] != p:
            if st['c'] > 17:
                keys.extend(['LEFT'] * (st['c'] - 17)); st['c'] = 17
            while st['p'] != p:
                keys.append('MINUS'); st['p'] = ORDER[(ORDER.index(st['p']) + 1) % 3]
        dr, dc = r - st['r'], c - st['c']
        keys.extend((['DOWN'] if dr > 0 else ['UP']) * abs(dr))
        keys.extend((['RIGHT'] if dc > 0 else ['LEFT']) * abs(dc))
        st['r'], st['c'] = r, c
        keys.append('A')

    for i, (base, mark) in enumerate(chars):
        goto(*_where(base, st['p']))
        if mark:
            if i == 7:
                keys.extend(['WAIT', 'LEFT', 'WAIT', 'FIX:%d' % (16 if mark == '゛' else 17)])
            else:
                goto(st['p'] if st['p'] != 'A' else 'K', 1, 16 if mark == '゛' else 17)
    return keys


def cursor(g):
    """名前入力の桃色の枠の (段, 列)。GBA 解像度。列は右の組（15〜18）だけ実測で合わせてある"""
    b = g.astype(int)
    m = (b[:, :, 2] > 185) & (b[:, :, 2] - b[:, :, 1] > 30) & (b[:, :, 2] - b[:, :, 0] > 12)
    m[:75, :] = False; m[:, 182:] = False
    ys, xs = np.nonzero(m)
    if len(xs) < 6: return None
    return (int(round((ys.min() - 80) / 16)), 16 + int(round((xs.min() - 150) / 7.5)))


def is_naming(im):
    b = im[0:30, 300:700].mean(axis=(0, 1))
    return b[0] > 120 and b[2] < 120   # 上の青い帯


def type_text(io, text):
    for k in plan(text):
        if k == 'WAIT':
            time.sleep(1.2); continue
        if k.startswith('FIX:'):
            want = (1, int(k[4:]))
            for _ in range(30):
                time.sleep(0.6)
                pos = cursor(io.gba())
                if pos is None: continue
                if pos == want:
                    io.pad.press('A', ms=70); time.sleep(0.6); break
                if pos[0] != want[0]: io.pad.press('UP' if pos[0] > want[0] else 'DOWN', ms=70)
                else: io.pad.press('LEFT' if pos[1] > want[1] else 'RIGHT', ms=70)
            else:
                raise SystemExit('8 文字目の濁点を付けられなかった')
            continue
        io.pad.press(k, ms=70)
        time.sleep(1.0 if k == 'MINUS' else 0.22)
    time.sleep(0.8)


def set_box_names(io, names, at):
    """見出しにいる（いま at 番のボックス）状態から、names {番号: 名前} を若い順に書き換える。最後は見出しに戻る"""
    cur = at
    for box in sorted(names, key=int):
        b = int(box)
        d = b - cur
        io.press(*(['RIGHT'] * d if d > 0 else ['LEFT'] * (-d)), gap=0.9)
        cur = b
        io.press('A', 0.3, 'DOWN', 'DOWN', 'A', gap=0.3); time.sleep(1.7)
        if not is_naming(io.big()):
            io.shot(f'fail_box{b}.png')
            raise SystemExit(f'ボックス {b} の名前入力が開かなかった（logs/box_ace/fail_box{b}.png）')
        type_text(io, names[box])
        im = io.shot(f'name_box{b}.png')
        cv2.imwrite(str(LOG / f'name_box{b}_crop.png'), cv2.resize(im[130:210, 180:560], None, fx=2, fy=2, interpolation=cv2.INTER_NEAREST))
        print(f'ボックス {b}: {names[box]}（logs/box_ace/name_box{b}_crop.png で確かめる）', flush=True)
        io.press('PLUS', 0.5, 'A', gap=0.1); time.sleep(2.5)
    return cur


# ---------------------------------------------------------------- レポート
MENU_ROWS = [45, 90, 133, 180, 225, 268, 315]   # ずかん … とじる（3 倍画像の y）


def _menu_arrow(im):
    if im[20:340, 550:690].mean() < 190: return None   # 白いメニューの窓が無い
    sc = [int((im[y - 12:y + 12, 520:545].astype(int).sum(axis=2) < 250).sum()) for y in MENU_ROWS]
    i = int(np.argmax(sc))
    return i if sc[i] > 15 else None


def save_report(io):
    im = io.big()
    if _menu_arrow(im) is None:
        io.press('PLUS', 1.0, gap=0.1); im = io.big()
    for _ in range(10):
        a = _menu_arrow(im)
        if a is None: raise SystemExit('メニューが見えない（何も押さずに止める）')
        if a == 4: break
        io.press('DOWN' if a < 4 else 'UP', gap=0.4); im = io.big()
    io.press('A', 2.0, 'A', 1.8, gap=0.1)
    io.shot('save_question.png')
    io.press('A', 6.0, gap=0.1)
    io.shot('save_done.png')
    io.press('B', 1.0, gap=0.1)
    print('レポートを書いた（logs/box_ace/save_question.png に時間）', flush=True)


# ---------------------------------------------------------------- 入れ替え（0xFFC9）
def swap_ffc9(io, at):
    """見出し（いま at 番）から、ボックス 3 の 2 番目と 3 番目を入れ替えて（コードが走る）もう一度入れ替えて戻す。
    最後はボックス 1 の見出しで画面を残す"""
    d = 3 - at
    io.press(*(['RIGHT'] * d if d > 0 else ['LEFT'] * (-d)), gap=0.9)
    io.press('DOWN', 0.4, gap=0.4)
    io.press('LEFT', 'A', 'A', 0.4, 'RIGHT', 'A', gap=0.9)
    io.shot('swap_menu.png')
    io.press('A', 2.0, gap=0.5)        # いれかえる（ここでコードが走る）
    io.press('A', 'A', 2.0, gap=0.9)   # もう一度いれかえる（元に戻す）
    io.press('LEFT', 'A', 'A', 1.0, 'UP', 'LEFT', 'LEFT', 1.0, gap=0.9)
    io.shot('swap_box1.png')
    print('入れ替えた（logs/box_ace/swap_box1.png でボックス 1 を確かめる）', flush=True)


# ---------------------------------------------------------------- 簡易版バイナリエディタ
HEX = '0123456789ABCDEF'
GLYPHS = ROOT / "data/research/ace/ramwriter_glyphs.npz"


def editor_glyphs(big):
    """表示の行から字を 1 つずつ切り出す（GBA の字は幅が違うので、決まった位置では読めない。A の後ろの字は左へずれる）"""
    g = cv2.cvtColor(big, cv2.COLOR_BGR2GRAY)[366:410, 55:290].astype(np.float32)
    dark = g < 160
    cols = dark.any(axis=0)
    out = []; x = 0
    while x < len(cols):
        if not cols[x]: x += 1; continue
        s = x
        while x < len(cols) and cols[x]: x += 1
        if x - s < 2: continue
        rows = np.nonzero(dark[:, s:x].any(axis=1))[0]
        c = np.full((34, 26), 255, np.float32)
        piece = g[rows.min():rows.max() + 1, s:x][:34, :26]
        c[:piece.shape[0], :piece.shape[1]] = piece
        out.append(c)
    return out


def _corr(a, b):
    a = a - a.mean(); b = b - b.mean()
    return float((a * b).sum() / (np.sqrt((a * a).sum() * (b * b).sum()) + 1e-6))


def editor_read(io, tpl):
    """表示（入力位置 4 けた, 中身 2 けた）を 2 回続けて同じに読めたら返す"""
    last = None
    for _ in range(12):
        gl = editor_glyphs(io.big())
        if len(gl) == 6:
            ks, worst = [], 0.0
            for c in gl:
                sc = {}
                for k, t in tpl.items():
                    sc[k[0]] = max(sc.get(k[0], -1.0), _corr(c, t))
                o = sorted(((v, k) for k, v in sc.items()), reverse=True)
                worst = max(worst, (1 - o[0][0]) * 100 + (100 if o[0][0] - o[1][0] < 0.03 else 0))
                ks.append(o[0][1])
            if worst <= 15:
                r = (int(''.join(ks[:4]), 16), int(''.join(ks[4:]), 16))
                if r == last: return r
                last = r
        time.sleep(0.08)
    return None


def ramwriter_program():
    L = [l.strip() for l in open(RAM_TXT, encoding='utf-8')]
    i = L.index('入力位置') + 2
    out = {}
    ishex = lambda a: len(a) == 4 and all(ch in HEX for ch in a)
    while i < len(L) and len(out) < 0x180:
        if not ishex(L[i]): i += 1; continue
        addr = int(L[i], 16); i += 1; vals = []
        while i < len(L) and not ishex(L[i]) and L[i] != 'バイナリエディタ':
            vals.append(L[i]); i += 1
        if len(vals) == 1 and len(vals[0]) == 2:
            out[addr] = int(vals[0], 16)
        else:
            pick = [v.split('：')[1] for v in vals if v.startswith(('FR Switch版：', 'Switch版：'))]
            if not pick: raise SystemExit(f'{addr:04X} の Switch 版の値が無い')
            out[addr] = int(pick[-1], 16)
    assert sorted(out) == list(range(0x180))
    return [out[a] for a in range(0x180)]


def _moves(v, t):
    best = None
    for d in ((t - v) % 256, (t - v) % 256 - 256):
        for b in range(-8, 8):
            if (d - b) % 16: continue
            a = (d - b) // 16
            if best is None or abs(a) + abs(b) < best[0]: best = (abs(a) + abs(b), a, b)
    _, a, b = best
    return (['RIGHT'] * a if a > 0 else ['LEFT'] * (-a)) + (['DOWN'] * b if b > 0 else ['UP'] * (-b))


def ramwriter_input(io, start):
    """操作: A 位置+1 / ↓ +1 / ↑ -1 / → +0x10 / ← -0x10。短く押す（ms=30）と 1 回ずつ確実に変わる"""
    d = np.load(GLYPHS); tpl = {k: d[k] for k in d.files}
    prog = ramwriter_program()
    LOG.mkdir(parents=True, exist_ok=True)
    log = open(LOG / 'ramwriter.txt', 'a', encoding='utf-8')
    for addr in range(start, 0x180):
        t = prog[addr]
        for _ in range(8):
            r = editor_read(io, tpl)
            if r is None: raise SystemExit(f'{addr:04X}: 読めない')
            if r[0] == addr - 1 and r[1] == prog[addr - 1]:   # A の取りこぼし（前の位置は入れ終えている）
                io.pad.press('A', ms=30); time.sleep(0.7); continue
            if r[0] != addr: raise SystemExit(f'位置がずれた: 表示 {r[0]:04X} 予定 {addr:04X}')
            if r[1] == t: break
            for k in _moves(r[1], t):
                io.pad.press(k, ms=30); time.sleep(0.22)
            time.sleep(0.6)
        else:
            raise SystemExit(f'{addr:04X}: {t:02X} にできない')
        print(f'{addr:04X} {t:02X}', file=log, flush=True)
        io.pad.press('A', ms=30); time.sleep(0.7)
    print('簡易版エディタへの入力が終わった', flush=True)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest='cmd', required=True)
    p = sub.add_parser('names'); p.add_argument('--set', required=True, nargs='+'); p.add_argument('--at', type=int, required=True,
                                                                                               help='いま見出しに出ているボックスの番号')
    p.add_argument('--only', type=int, nargs='*')
    p = sub.add_parser('type'); p.add_argument('text')
    sub.add_parser('save')
    p = sub.add_parser('swap'); p.add_argument('--at', type=int, required=True)
    p = sub.add_parser('ramwriter'); p.add_argument('--from', dest='start', default='0000')
    a = ap.parse_args(argv)
    io = Io()
    try:
        if a.cmd == 'names':
            sets = json.load(open(NAMES_JSON, encoding='utf-8'))
            names = {}
            for s in a.set: names.update(sets[s])
            if a.only: names = {k: v for k, v in names.items() if int(k) in a.only}
            set_box_names(io, names, a.at)
        elif a.cmd == 'type':
            type_text(io, a.text); io.shot('typed.png')
        elif a.cmd == 'save':
            save_report(io)
        elif a.cmd == 'swap':
            swap_ffc9(io, a.at)
        elif a.cmd == 'ramwriter':
            ramwriter_input(io, int(a.start, 16))
    finally:
        io.close()


if __name__ == '__main__':
    main()
