"""新方式の起動まわりの共通処理（v2 をモジュールとして開く／キャッシュの札を書く）。

  from boot import open_v2_module, write_card, clear_card
"""
import struct
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
GAME = ROOT.parent
sys.path[:0] = [str(Path(__file__).parent), str(GAME / 'scripts'), str(GAME / 'src')]
import fastio  # noqa: E402
import modules  # noqa: E402
from dump_rom import fnv  # noqa: E402
from hexpad2_io import Hexpad2, Hexpad2Error  # noqa: E402

V2 = ROOT / 'build' / 'hexpad2_switch_jp_fr.bin'
AREA_AB = modules.AREAS['AB'][0]
CACHE = modules.AREAS['H'][0]


def stream(io, msg, slot_ms=None, log=print):
    slot_ms = slot_ms or fastio.SLOT_MS
    d = io.pad.d
    t0 = time.time(); ph = 0
    for v in msg:
        ph ^= 1
        d.send_state(slot_ms, fastio.mask_for(v, ph))
    d.send_state(60, 0)
    d.wait_all(timeout=60 + len(msg) * slot_ms / 1000)
    dt = time.time() - t0
    log(f'  {len(msg)} バイトを {dt:.1f} 秒で送った（{len(msg) / dt:.1f} B/s）')


def to_field(io, n=6, log=None):
    """会話・メニュー・あらすじを閉じてフィールドに戻す（B を何度か押す）。
    画面が止まって見えても会話が残っていることがあるので、回数で押し切る。"""
    for _ in range(n):
        io.pad.d.press('B', ms=80, wait=True)
        time.sleep(1.2)
    time.sleep(0.6)


def from_title(io, log=print):
    """タイトル画面から つづきから → フィールドまで。

    「これまでの あらすじ」は B では閉じないことがある。A を押しながら、画面の上の帯
    （あらすじの見出し）が消えるまで待つ。"""
    io.pad.d.press('PLUS', ms=100, wait=True); time.sleep(3.0)
    io.pad.d.press('A', ms=100, wait=True); time.sleep(5.0)
    for i in range(12):
        io.pad.d.press('A', ms=90, wait=True); time.sleep(1.4)
        if i >= 2 and io.gba()[:12, :, :].mean() < 40:
            log(f'  あらすじを {i + 1} 回で閉じた')
            break
    to_field(io, n=2)


BOX1_HEADER = GAME / 'data' / 'research' / 'ace' / 'box1_header.png'   # ボックス 1「アラぜしは300」の見出し（pc_box1.png から）


def goto_box1(io, log=print):
    """見出しにカーソルがある状態で、ボックス 1 が出るまで左へ送る。
    パソコンは最後に見たボックスから開く。swap_ffc9(io, 1) はボックス 1 から始める前提なので、違う箱だと
    別の箱で入れ替えの操作をしてしまう（2026-12-12・12-13 に箱 9 から開いて 2 回起きた）。"""
    import cv2
    import numpy as np
    t = cv2.imread(str(BOX1_HEADER)).astype(np.float32)
    for i in range(15):
        im = io.shot('box_header.png')[62:106, 360:610].astype(np.float32)
        if float(np.abs(im - t).mean()) < 8:
            if i:
                log(f'  ボックス 1 に合わせた（左へ {i} 回）')
            return
        io.press('LEFT', 1.6, gap=0.1)
    raise RuntimeError('ボックス 1 の見出しが見つからない（入れ替えはしていない）')


def ensure_resident(io, log=print):
    """ボックス名 ACE → 簡易版エディタ「0000 70」→ SELECT → launcher2 が常駐コードを入れる。
    立ち上げ直したあとは必ずこれを通す（常駐が無いまま転送すると、A+B+START+SELECT の組み合わせで
    ゲームがソフトリセットされる）。"""
    import open_v2
    io.press('A', 2.0, 'A', 1.5, 'A', 2.0, 'A', 1.5, 'A', 1.5, gap=0.1)
    io.press('DOWN', 'DOWN', gap=0.4); time.sleep(0.4)
    io.press('A', 3.0, gap=0.1)
    if not open_v2.is_box_screen(io.shot('boot_box.png')):
        raise RuntimeError('ボックス整理の画面が出ていない（パソコンの前に立っていない？）')
    io.press('UP', 0.8, gap=0.1)
    goto_box1(io, log=log)
    import box_ace
    box_ace.swap_ffc9(io, 1)
    io.press('B', 2.5, 'B', 2.0, gap=0.1)
    io.press('DOWN', 'DOWN', gap=0.4); time.sleep(0.4)
    io.press('A', 2.5, gap=0.1)
    # 「どこの パソコンに」の表の いちばん下「スイッチをきる」へ。殿堂入りのあとは「でんどういり」が増えて 5 行になり、
    # 下へ 3 回では「でんどういり」を開いて固まった（2026-12-13 実機）。表は上へ回り込むので、上へ 1 回で行数によらず届く
    io.press('UP', gap=0.4); time.sleep(0.4)
    io.press('A', 2.5, gap=0.1)
    open_v2.simple(io, open_v2.LAUNCHER_FIRST)
    io.pad.press('MINUS', ms=60); time.sleep(1.5)
    log('  常駐コードを入れた（launcher2）')


def cancel_stage1(io, log=print):
    """走っている stage1 をすぐ終わらせる（長さ 0 のヘッダーを送る）。

    8 バイトぜんぶ 0 ＝ 上キーと START だけなので、stage1 が走っていなくても
    （メニューが開くくらいで）害はない。60 秒の時間切れを待たずに済む。
    """
    stream(io, bytes(8), log=lambda *a: None)
    time.sleep(1.0)
    log('  stage1 を止めた（長さ 0）')


def open_v2_module(io, log=print, with_ace=True):
    """v2 を開く。手順は必ずこの順番で:

      1. 会話・メニューを閉じる
      2. B+SELECT → キャッシュの札が正しければ 3 秒で開く
      3. 開かなければ **ボックス名 ACE を通して常駐コードを入れ直してから** 送る

    3 の ACE を省くと、常駐コードが入っていないまま転送してしまうことがある。その場合
    データのキー組み合わせ（A+B+START+SELECT）がゲームに届いてソフトリセットや
    「エラーが発生したので、ソフトが終了しました」になる。だから省かない。
    """
    v2 = V2.read_bytes()
    to_field(io)
    io.pad.d.press('B', 'MINUS', ms=1700, release_ms=200, wait=True)
    time.sleep(1.5)
    h = Hexpad2(io)
    try:
        h.read()
        log('  キャッシュから v2 が開いた')
        return h
    except Hexpad2Error:
        pass
    log('  キャッシュは効かない。stage1 を止めて ACE から入れ直す…')
    cancel_stage1(io, log=log)
    to_field(io)
    if with_ace:
        ensure_resident(io, log=log)
    # B+SELECT を押すと、SELECT のヘルプ（オーキドの ことば）が開き始めた画面のまま stage1 に切り替わる。
    # だから「窓が出ている」は失敗の印にならない（2026-12-12、それで判定して誤って止めた）。
    io.pad.d.press('B', 'MINUS', ms=1700, release_ms=200, wait=True)
    time.sleep(0.8)
    log(f'  v2 を送る（{len(v2)} バイト）…')
    stream(io, struct.pack('<HHI', len(v2), 0, fnv(v2)) + v2, log=log)
    time.sleep(1.5)
    h = Hexpad2(io)
    h.read()
    return h


def write_card(h, addr=AREA_AB, data=None):
    """キャッシュの札を書く（次の B+SELECT で転送なしに起動できるようにする）"""
    data = data if data is not None else V2.read_bytes()
    c = modules.card(addr, data)          # 札は 20 バイト（16 ではない）
    h.write(CACHE, c, old=bytes(h.dump(CACHE, len(c))))
    return c


def clear_card(h):
    cur = h.dump(CACHE, 16)
    if bytes(cur) != bytes(16):
        h.write(CACHE, bytes(16), old=cur)
