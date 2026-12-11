"""fastin の実効転送速度を実機で測る（Phase 8-1）。

  python frlg_debug_system/tests/device/bench_fastin_device.py [--slots 17,33,50,67] [--n 256]

v2 が開ける状態（常駐コードが入っている）で動かす。書くのは RAM だけ（セーブには残らない）。
PC → M5Stack はキューに積んでから一括実行するので、PC の処理時間や通信の遅れは入らない。
"""
import argparse
import sys
import time
from pathlib import Path

GAME = Path(__file__).resolve().parents[3]
ROOT = GAME / 'frlg_debug_system'
sys.path[:0] = [str(GAME / 'scripts'), str(GAME / 'src'), str(ROOT / 'tools' / 'installer')]
import box_ace  # noqa: E402
import hexpad2_io  # noqa: E402
import install_fastin as IF  # noqa: E402
from dump_rom import fnv  # noqa: E402
from hexpad2_io import DIRS, Hexpad2  # noqa: E402

sys.path.insert(0, str(GAME.parents[1] / 'lib' / 'autonsw'))
from pabb2 import BTN  # noqa: E402

BUF = 0x0203A200        # 受信バッファ（空きを確かめた EWRAM）
FPS = 59.7275


def mask_for(v, phase):
    """高速プロトコルの 1 スロット分: 方向<<5 | A | B<<1 | R<<2 | L<<3 | SELECT<<4、START が位相"""
    names = list(DIRS[v >> 5])
    for bit, n in ((0, 'A'), (1, 'B'), (2, 'R'), (3, 'L'), (4, 'MINUS')):
        if v >> bit & 1:
            names.append(n)
    if phase:
        names.append('PLUS')
    m = 0
    for n in names:
        m |= BTN[n]
    return m


def ready(io, h, tries=3):
    """v2 が開いていて入力を受け付ける状態にする（前の試験の残りで詰まっていたら開き直す）"""
    for i in range(tries):
        try:
            h.read(); h.clear(); return
        except Exception as e:
            print(f'  v2 を開き直す（{e}）', flush=True)
            h._press(0x00, cmd=True); time.sleep(1.2)                       # 念のため閉じる
            io.pad.d.press('B', 'MINUS', ms=1700, release_ms=200, wait=True); time.sleep(1.8)
    raise SystemExit('v2 を開けない')


def run_once(io, h, data, slot_ms):
    """fastin を呼んで data を流し込み、(受け取った数, 一致したか, 実時間) を返す"""
    n = len(data)
    h.goto(IF.BASE)
    args = BUF.to_bytes(4, 'little') + n.to_bytes(4, 'little') + (0).to_bytes(4, 'little') + b'\0\0\0\0'
    h.push(list(args))                     # 引数 16 バイト（r0〜r3）
    h._press(0x08, cmd=True)               # コマンド 08 = 呼ぶ。ここから fastin が走る
    time.sleep(0.25)
    d = io.pad.d
    t0 = time.time()
    phase = 0
    for v in data:
        phase ^= 1
        d.send_state(slot_ms, mask_for(v, phase))
    d.send_state(60, 0)
    d.wait_all(timeout=60 + n * slot_ms / 1000)
    dt = time.time() - t0
    time.sleep(0.5)
    for _ in range(8):                                 # 取りこぼしたときは fastin が戻るまで待つ
        if h.read()['result'] == 0xCA:
            break
        time.sleep(1.0)
    r = h.read()
    got = r['value']
    ok = got == n and r['result'] == 0xCA
    if ok:
        ok = h.hash(BUF, n) == fnv(data)
    return got, ok, dt


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--slots', default='67,50,33,17', help='1 バイトあたりのミリ秒（カンマ区切り）')
    ap.add_argument('--n', type=int, default=256)
    a = ap.parse_args()
    code = IF.build()
    data = bytes((i * 37 + 11) & 0xFF for i in range(a.n))
    io = box_ace.Io(note='fastin の速度を測る')
    rows = []
    try:
        h = Hexpad2(io)
        ready(io, h)
        cur = h.dump(IF.BASE, len(code))
        if cur != code:
            if any(cur):
                raise SystemExit(f'{IF.BASE:08X} が 0 でも fastin でもない: {cur[:8].hex()}')
            print(f'fastin {len(code)} バイトを書く（v2 の遅い経路）…', flush=True)
            t0 = time.time()
            h.write_zero(IF.BASE, code)
            print(f'  {time.time() - t0:.0f} 秒', flush=True)
        v = h.hash(IF.BASE, len(code))
        print(f'fastin のハッシュ {v:08X} {"一致" if v == fnv(code) else "不一致"}', flush=True)
        if v != fnv(code):
            raise SystemExit('fastin が正しく入っていない')
        for ms in [int(x) for x in a.slots.split(',')]:
            got, ok, dt = run_once(io, h, data, ms)
            bps = a.n / dt if dt else 0
            rows.append((ms, got, ok, bps))
            print(f'{ms} ms/B（{ms * FPS / 1000:.1f} フレーム相当） → 受け取り {got}/{a.n} '
                  f'{"一致" if ok else "不一致"}  実効 {bps:.1f} B/s', flush=True)
        h.exit()
    finally:
        io.close()
    best = max((b for _, _, ok, b in rows if ok), default=0)
    print(f'\n実機での最速（全バイト一致）: {best:.1f} B/s')
    return 0 if best else 1


if __name__ == '__main__':
    sys.exit(main())
