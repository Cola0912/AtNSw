"""fastin を使って実機の RAM へ速く書く（30 B/s）。v2 の遅い経路（約 5 B/s）の代わりに使う。

  from fastio import ensure, send
  ensure(h)                      # fastin が入っていなければ v2 の遅い経路で 1 回だけ書く
  send(io, h, 0x0203A400, data)  # そこから先は速い

確かめ方は 2 重: fastin の戻り値（受け取ったバイト数）と、v2 のコマンド 07（FNV-1a）の突き合わせ。
"""
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
GAME = ROOT.parent
sys.path[:0] = [str(Path(__file__).parent), str(GAME / 'scripts'), str(GAME / 'src')]
sys.path.insert(0, str(GAME.parents[1] / 'lib' / 'autonsw'))
import install_fastboot as FB  # noqa: E402
import install_fastin as IF  # noqa: E402
from dump_rom import fnv  # noqa: E402
from hexpad2_io import DIRS, Hexpad2Error  # noqa: E402
from pabb2 import BTN  # noqa: E402

import struct

STAGE = 0x0203A200      # 仮置き場（受け取ったものはハッシュが合うまでここから出さない）
STAGE_SIZE = 512
SLOT_MS = 33            # 1 バイトあたり（実機で取りこぼさない下限。docs/fast_write.md）
FPS = 59.7275


def mask_for(v, phase):
    """1 スロット分のボタン: 方向<<5 | A | B<<1 | R<<2 | L<<3 | SELECT<<4、START が位相"""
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


def ensure(h, log=print):
    """fastin が IF.BASE にあることを確かめる。無ければ v2 の遅い経路で書く（約 40 秒）"""
    code = IF.build()
    if h.dump(IF.BASE, len(code)) == code:
        return IF.BASE
    log(f'fastin {len(code)} バイトを書く（v2 の遅い経路、1 回だけ）…')
    t0 = time.time()
    cur = h.dump(IF.BASE, len(code))
    if any(cur):
        h.write(IF.BASE, code, cur)
    else:
        h.write_zero(IF.BASE, code)
    v = h.hash(IF.BASE, len(code))
    if v != fnv(code):
        raise Hexpad2Error(f'fastin のハッシュが合わない（{v:08X}）')
    log(f'  {time.time() - t0:.0f} 秒で入った')
    return IF.BASE


SLOTS = (33, 50, 67)          # だめなときは 1 バイトあたりの間隔を広げて送り直す


def send(io, h, addr, data, slot_ms=SLOT_MS, tries=3, log=print):
    """addr へ data を流し込む。戻り値 True。

    失敗したら 1 バイトあたりの時間を 33 → 50 → 67 ms と広げて送り直す
    （実機で取りこぼすのは速すぎるときなので、遅くすれば通る）。
    """
    data = bytes(data)
    n = len(data)
    for attempt in range(tries):
        if attempt:
            slot_ms = next((s for s in SLOTS if s > slot_ms), SLOTS[-1])
            log(f'  間隔を {slot_ms} ms に広げる')
        h.goto(IF.BASE)
        budget = int(n * slot_ms * FPS / 1000) + 180
        args = (addr.to_bytes(4, 'little') + n.to_bytes(4, 'little')
                + budget.to_bytes(4, 'little') + b'\0\0\0\0')
        h.push(list(args))
        h._press(0x08, cmd=True)                 # コマンド 08 = 呼ぶ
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
        r = h.read()
        for _ in range(8):
            if r['result'] == 0xCA:
                break
            time.sleep(1.0); r = h.read()
        got = r['value'] if r['result'] == 0xCA else -1
        if got == n and h.hash(addr, n) == fnv(data):
            log(f'  {n} バイトを {dt:.1f} 秒で送った（{n / dt:.1f} B/s）')
            return True
        log(f'  送り直す（受け取り {got}/{n}）')
    raise Hexpad2Error(f'{addr:08X} へ {n} バイトを送れない')


def ensure_boot(io, h, log=print):
    """fastboot を FB.BASE に置く（fastin 経由で速く書く）。戻り値 = fastboot の入口"""
    code = FB.build()
    sy = FB.symbols()
    if h.dump(FB.BASE, len(code)) != code:
        ensure(h, log=log)
        log(f'fastboot {len(code)} バイトを送る…')
        send(io, h, FB.BASE, code, log=log)
    v = h.hash(FB.BASE, len(code))
    if v != fnv(code):
        raise Hexpad2Error(f'fastboot のハッシュが合わない（{v:08X}）')
    return sy['fastboot']


def boot(io, h, data, dest=0, copy=False, call=False, slot_ms=SLOT_MS, log=print):
    """ヘッダーつきで送り、ハッシュが合ったときだけ dest へ写す／呼ぶ。戻り値 = fastboot の戻り値"""
    entry = ensure_boot(io, h, log=log)
    flags = (1 if copy else 0) | (2 if call else 0)
    msg = struct.pack('<HHII', len(data), flags, dest, fnv(data)) + bytes(data)
    h.goto(entry)
    budget = int(len(msg) * slot_ms * FPS / 1000) + 240
    args = (STAGE.to_bytes(4, 'little') + STAGE_SIZE.to_bytes(4, 'little')
            + budget.to_bytes(4, 'little') + bytes(4))
    h.push(list(args))
    h._press(0x08, cmd=True)
    time.sleep(0.25)
    d = io.pad.d
    t0 = time.time()
    phase = 0
    for v in msg:
        phase ^= 1
        d.send_state(slot_ms, mask_for(v, phase))
    d.send_state(60, 0)
    d.wait_all(timeout=60 + len(msg) * slot_ms / 1000)
    dt = time.time() - t0
    time.sleep(0.5)
    r = h.read()
    for _ in range(10):
        if r['result'] == 0xCA:
            break
        time.sleep(1.0); r = h.read()
    if r['result'] != 0xCA:
        raise Hexpad2Error('fastboot が戻らない')
    log(f'  {len(msg)} バイトを {dt:.1f} 秒で送った（{len(msg) / dt:.1f} B/s）戻り値 {r["value"]:08X}')
    return r['value']


def segments(data, old, gap=24, least=1):
    """data と old の違う所を、近い物どうしまとめて返す（[(始まり, 終わり), …]）"""
    data, old = bytes(data), bytes(old)
    runs, start = [], None
    for i in range(len(data)):
        if data[i] != old[i]:
            if start is None:
                start = i
            last = i
        elif start is not None and i - last >= gap:
            runs.append((start, last + 1)); start = None
    if start is not None:
        runs.append((start, last + 1))
    return [r for r in runs if r[1] - r[0] >= least]


def send_sparse(io, h, addr, data, old, slot_ms=SLOT_MS, small=48, log=print):
    """違う所だけ送る。old は「いま RAM にある中身」。

    小さい切れ端は hexpad の書き込み（コマンド 06、確認しながら 8 バイトずつ）、
    大きい切れ端は fastin。全部同じなら何もしない。
    """
    data, old = bytes(data), bytes(old)
    if data == old:
        log('  同じなので送らない')
        return True
    runs = segments(data, old)
    total = sum(b - a for a, b in runs)
    log(f'  違うのは {len(runs)} か所 {total} バイト（全体 {len(data)} バイト）')
    if any(b - a > small for a, b in runs):
        ensure(h, log=log)
    for a, b in runs:
        if b - a <= small:
            if not h.write(addr + a, data[a:b], old[a:b]):
                raise Hexpad2Error(f'{addr + a:08X} に書けない')
        else:
            send(io, h, addr + a, data[a:b], slot_ms=slot_ms, log=log)
    return h.hash(addr, len(data)) == fnv(data)
