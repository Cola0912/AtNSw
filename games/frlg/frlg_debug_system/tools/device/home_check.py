"""Pokémon HOME の「GBA シリーズれんどう」で、箱ごとに送れない個体（🚫）を読み取り、自分の記録と照らし合わせる。

  python frlg_debug_system/tools/device/home_check.py                 # 箱選びの画面から、箱 1〜14 を見る
  python frlg_debug_system/tools/device/home_check.py --boxes 5-11
  python frlg_debug_system/tools/device/home_check.py --open          # HOME のメインメニュー（ポケモン が選ばれている）から開く
  python frlg_debug_system/tools/device/home_check.py --offline       # 実機に触らず、記録だけで見込みを出す

2026-12-13 ユーザー「ホームに移そうとしたら大半が不正個体の判定だった。ホームに確認しに行く仕組みも作って」。

- 押すのは十字だけ（--open のときだけ、れんどうを始めるまでの A）。箱の上で A は押さない
  （押すと送る手続きに進む。送ったポケモンは戻せない）。終わっても箱選びの画面のまま置いておく。
- 箱選びの画面: 左に 14 個の箱（6 個ずつ 3 段）、選んだ箱の上に赤い三角、右にその箱の 30 匹（6×5）。
  送れない個体は右上に🚫（桃色の輪）が付く。タマゴの絵で出る個体もある（home_rules.py の「出身」の決まり）。
- 読み取りは 640×480 に縮めた画面で行う（カメラの 16:9 をそのまま縮める）。
- 結果は logs/home_check/<時刻>/ に、箱ごとの画像・result.json・summary.md。
- 照らし合わせる記録は logs/box_ace/shiny_dex_written.json（自分が書いた枠の 80 バイト）。記録の無い枠は「記録なし」。
"""
import argparse
import json
import sys
import time
from pathlib import Path

GAME = Path(__file__).resolve().parents[3]
SYS = GAME / 'frlg_debug_system'
sys.path[:0] = [str(GAME / 'scripts'), str(GAME / 'src'), str(SYS / 'tools' / 'installer')]
import cv2  # noqa: E402
import numpy as np  # noqa: E402
import home_rules as HR  # noqa: E402
import pokemon as P  # noqa: E402

OUT = GAME / 'logs' / 'home_check'
WRITTEN = GAME / 'logs' / 'box_ace' / 'shiny_dex_written.json'
W, H = 640, 480
# 右の 30 匹の🚫の中心（640×480）。2026-12-13 の実機の画面から測った
BADGE_X = [387.5, 424, 461.5, 497.5, 535, 571.5]
BADGE_Y = [124.3, 165, 205, 245, 286]
# 左の箱の並び（三角の中心）
BOX_X = [47, 93, 140, 186, 232, 278]
BOX_ARROW_Y = [76, 126, 176]
_yy, _xx = np.mgrid[-9:10, -9:10]
_D = np.hypot(_yy, _xx)


def small(frame):
    return cv2.resize(frame, (W, H), interpolation=cv2.INTER_AREA)


def _pink(im):
    hsv = cv2.cvtColor(im, cv2.COLOR_BGR2HSV)
    return (hsv[..., 0] >= 150) & (hsv[..., 0] <= 176) & (hsv[..., 1] > 90) & (hsv[..., 2] > 120)


def badges(im):
    """30 枠ぶんの [🚫があるか]（左上から右へ、段ごと）と、その強さ"""
    pink = _pink(im)
    out, score = [], []
    for y in BADGE_Y:
        for x in BADGE_X:
            best = 0.0
            for dy in (-1, 0, 1):
                for dx in (-1, 0, 1):
                    x0, y0 = int(round(x)) + dx, int(round(y)) + dy
                    w = pink[y0 - 9:y0 + 10, x0 - 9:x0 + 10]
                    ring = w[(_D >= 3.6) & (_D <= 5.2)].mean()
                    outer = w[(_D >= 7) & (_D <= 9)].mean()
                    best = max(best, ring - outer)
            score.append(round(float(best), 2))
            out.append(bool(best >= 0.35))       # 🚫は 0.46〜0.67、赤いポケモン（プラスルなど）は 0.33 以下だった
    return out, score


def is_egg_icon(im, i):
    """枠 i にタマゴの絵が出ているか（白っぽい卵の地に緑の斑点）"""
    cx, cy = BADGE_X[i % 6] - 9, BADGE_Y[i // 6] + 12
    p = im[int(cy) - 10:int(cy) + 11, int(cx) - 7:int(cx) + 8].reshape(-1, 3).astype(int)
    b, g, r = p[:, 0], p[:, 1], p[:, 2]
    cream = ((r > 160) & (g > 160) & (abs(r - g) < 16) & (r - b >= 8) & (r - b <= 40)).mean()   # 卵の地 (195,195,178)
    olive = ((g > r + 6) & (g > b + 25) & (r > b + 15)).mean()                                  # 斑点 (128,144,96)
    return bool(cream > 0.3 and olive > 0.04)


def box_cursor(im):
    """赤い三角の下にある箱の番号（1〜14）。見つからなければ None"""
    hsv = cv2.cvtColor(im, cv2.COLOR_BGR2HSV)
    m = ((hsv[..., 0] < 8) | (hsv[..., 0] > 172)) & (hsv[..., 1] > 150) & (hsv[..., 2] > 150)
    m[:, :20] = 0; m[:, 315:] = 0; m[:55] = 0; m[240:] = 0
    n, _, st, cen = cv2.connectedComponentsWithStats(m.astype(np.uint8))
    cands = [cen[i] for i in range(1, n) if st[i, 2] >= 13 and 8 <= st[i, 3] <= 16 and st[i, 4] >= 60]
    if len(cands) != 1:
        return None
    x, y = cands[0]
    col = int(np.argmin([abs(x - c) for c in BOX_X]))
    row = int(np.argmin([abs(y - r) for r in BOX_ARROW_Y]))
    if abs(x - BOX_X[col]) > 12 or abs(y - BOX_ARROW_Y[row]) > 14:
        return None
    b = row * 6 + col + 1
    return b if b <= 14 else None


def is_box_select(im):
    """箱選びの画面か: 三角が 1 つ見つかり、右の 30 匹の枠が明るい灰色"""
    panel = im[110:330, 365:585]
    return box_cursor(im) is not None and panel.mean() > 170      # 189〜200 だった


def records():
    if not WRITTEN.exists():
        return {}
    # 80 バイトの残っている物だけ（ボックス 4 の古い記録はハッシュだけで、もう 0 に戻してある）
    return {(e['box'], e['slot']): e for e in json.loads(WRITTEN.read_text(encoding='utf-8')) if e.get('raw')}


def predict(rec):
    raw = bytes.fromhex(rec['raw'])
    return HR.looks(raw), HR.reasons(raw)


def compare(box, seen, recs):
    """seen = [(🚫, タマゴの絵, 強さ)] × 30 → 1 匹ずつの行"""
    rows = []
    for i, (bad, egg, sc) in enumerate(seen):
        slot = i + 1
        rec = recs.get((box, slot))
        row = dict(box=box, slot=slot, badge=bad, egg_icon=egg, score=sc)
        if rec:
            look, why = predict(rec)
            d = P.decode(bytes.fromhex(rec['raw']))
            row.update(species=rec['species'], event=rec.get('event'), origin_game=HR.origin_game(d),
                       predicted=look, reasons=[t for _, t in why])
            got = 'ok' if not bad else ('egg_badge' if egg else 'mon_badge')
            row['observed'] = got
            row['match'] = bool(got == look)
        rows.append(row)
    return rows


def summarize(rows, out_dir):
    lines = ['# HOME の箱選びで見た結果', '', f'- 時刻: {time.strftime("%Y-%m-%d %H:%M:%S")}', '']
    for b in sorted({r['box'] for r in rows}):
        rb = [r for r in rows if r['box'] == b]
        bad = [r for r in rb if r['badge']]
        lines.append(f'## 箱 {b}: 送れない {len(bad)} / 30')
        for r in bad:
            what = r.get('species', '記録なし')
            lines.append(f"- {r['slot']:2d} 番目 {what} {r.get('event') or ''}"
                         f"（{'タマゴの絵' if r['egg_icon'] else '絵のまま'}）"
                         + (f" 見込みの理由: {' / '.join(r['reasons'])}" if r.get('reasons') else ''))
        miss = [r for r in rb if 'match' in r and not r['match']]
        for r in miss:
            lines.append(f"- ！見込みと違う: {r['slot']} 番目 {r['species']} 見込み {r['predicted']}・実際 {r['observed']}")
        lines.append('')
    known = [r for r in rows if 'match' in r]
    lines.append(f"記録のある {len(known)} 匹のうち、見込みと一致 {sum(r['match'] for r in known)}")
    (out_dir / 'summary.md').write_text('\n'.join(lines), encoding='utf-8')
    return lines


def parse_boxes(s):
    out = []
    for part in s.split(','):
        a, _, b = part.partition('-')
        out += list(range(int(a), int(b or a) + 1))
    return [b for b in out if 1 <= b <= 14]


def moves_to(cur, target):
    """箱 cur から target へ動く十字の列。3 段目（13・14）は 1・2 列目しか無いので、縦は列を合わせてから"""
    seq = []
    r0, c0 = divmod(cur - 1, 6)
    r1, c1 = divmod(target - 1, 6)
    if r0 == 2 and c1 > 1:
        seq.append('UP'); r0 = 1
    seq += ['RIGHT' if c1 > c0 else 'LEFT'] * abs(c1 - c0)
    seq += ['DOWN' if r1 > r0 else 'UP'] * abs(r1 - r0)
    return seq


def offline():
    recs = records()
    by = {}
    for (b, s), rec in sorted(recs.items()):
        look, why = predict(rec)
        by.setdefault(b, []).append((s, rec['species'], rec.get('event'), look, why))
    for b, items in by.items():
        bad = [x for x in items if x[3] != 'ok']
        print(f'箱 {b}: 記録 {len(items)} 匹・送れない見込み {len(bad)}')
        for s, sp, ev, look, why in bad:
            print(f"   {s:2d} {sp[8:]} {ev or ''}: {' / '.join(t for _, t in why)}")
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--boxes', default='1-14')
    ap.add_argument('--open', action='store_true', help='HOME のメインメニュー（ポケモン が選ばれている）から、れんどうを始める')
    ap.add_argument('--offline', action='store_true')
    a = ap.parse_args()
    if a.offline:
        return offline()
    import box_ace
    io = box_ace.Io(note='HOME で送れない個体を見る')
    out_dir = OUT / time.strftime('%Y%m%d_%H%M%S')
    out_dir.mkdir(parents=True, exist_ok=True)

    def grab(name=None):
        time.sleep(0.4)
        im = small(io.src.frame())
        if name:
            cv2.imwrite(str(out_dir / name), im)
        return im

    try:
        if a.open:
            # メインメニュー → GBA シリーズ → ファイアレッド → 「おくったポケモンは もどせません」→「れんどうを かいししますか?」はい
            io.press('DOWN', 0.5, 'DOWN', 0.5, 'RIGHT', 0.5, 'RIGHT', 0.8, gap=0.4); grab('open1_menu.png')
            io.press('A', 4.0, gap=0.2); grab('open2_game.png')
            io.press('A', 4.0, gap=0.2); grab('open3_warn.png')
            io.press('A', 2.0, gap=0.2); grab('open4_question.png')
            io.press('A', 8.0, gap=0.2)
        im = grab('start.png')
        if not is_box_select(im):
            print('箱選びの画面ではない（logs/home_check の start.png）。何も押さずに止める', flush=True)
            return 1
        recs = records()
        rows = []
        for target in parse_boxes(a.boxes):
            cur = box_cursor(im)
            for _ in range(3):
                if cur == target:
                    break
                for k in moves_to(cur, target):
                    io.press(k, gap=0.45)
                im = grab()
                cur = box_cursor(im)
            if cur != target:
                print(f'箱 {target} に合わせられない（今 {cur}）。ここで止める', flush=True)
                break
            time.sleep(0.8)
            im = grab(f'box{target:02d}.png')
            bad, sc = badges(im)
            seen = [(bad[i], bad[i] and is_egg_icon(im, i), sc[i]) for i in range(30)]
            rows += compare(target, seen, recs)
            print(f"箱 {target:2d}: 送れない {sum(bad):2d}／30", flush=True)
        (out_dir / 'result.json').write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding='utf-8')
        lines = summarize(rows, out_dir)
        print(lines[-1], flush=True)
        print(f'結果: {out_dir}', flush=True)
        return 0
    finally:
        io.close()


if __name__ == '__main__':
    sys.exit(main())
