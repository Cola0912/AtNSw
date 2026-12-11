"""fastin（高速入力の受信モジュール）を、実機と同じ ROM・セーブの mGBA で通しで試す（Phase 8-3）。

  python frlg_debug_system/tests/emu/run_emu_fastin.py [--slot 1]
--slot は 1 バイトあたりのフレーム数。1 なら 59.7 B/s、2 なら 29.9 B/s（ゲーム側の理屈の上限）。
"""
import argparse
import sys
from pathlib import Path

SYS = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(SYS / 'tools' / 'emu'), str(SYS / 'tools' / 'installer'), str(SYS / 'tests' / 'harness')]
import install_fastin as IF  # noqa: E402
import install_resident as IR  # noqa: E402
from bench import (A, B_, L, R, SELECT, START, Bench, patch_keyinput, v2_keys,  # noqa: E402
                   V2_DIRS)
sys.path.insert(0, str(SYS / 'tests' / 'emu'))
from bench_v2_write import FPS, read_buf, read_fields, send  # noqa: E402

BUF = 0x0203A200           # 受信バッファ（帯 0x0203A400 の手前、空きを確認済みの EWRAM）


def stream_keys(v, phase):
    """高速プロトコルの 1 スロット分のキー: 方向<<5 | A | B<<1 | R<<2 | L<<3 | SELECT<<4、START が位相"""
    k = V2_DIRS[v >> 5]
    if v & 1: k |= A
    if v & 2: k |= B_
    if v & 4: k |= R
    if v & 8: k |= L
    if v & 16: k |= SELECT
    return k | (START if phase else 0)


def main():
    ap = argparse.ArgumentParser(); ap.add_argument('--slot', type=int, default=1)
    ap.add_argument('--n', type=int, default=64)
    a = ap.parse_args()
    code, _ = patch_keyinput(IR.build(trace=False))
    fast = IF.build()
    data = bytes((i * 37 + 11) & 0xFF for i in range(a.n))
    errs = []
    with Bench() as b:
        b.to_field(); b.hold_hw(0)
        b.write(IR.BASE, code); b.u32w(IR.VBLANK_SLOT, IR.BASE | 1)
        b.write(IF.BASE, fast)
        if b.read(IF.BASE, len(fast)) != fast:
            errs.append('fastin を置けない')
        b.write(BUF, b'\x00' * (a.n + 8))
        b.hold_hw(B_ | SELECT); b.run(95 / FPS); b.hold_hw(0); b.run(0.3)
        if read_fields(b)['addr'] is None:
            raise SystemExit('v2 が開かない')

        # アドレス = fastin の入口
        for v in IF.BASE.to_bytes(4, 'little'):
            send(b, v, False, 6, 6)
        send(b, 0x02, True, 6, 6)
        if read_fields(b)['result'] != 0xAD:
            errs.append('アドレスを置けない')
        # 引数 r0〜r3 = 書き込み先, 個数, フレーム上限, 0
        args = BUF.to_bytes(4, 'little') + a.n.to_bytes(4, 'little') + (600).to_bytes(4, 'little') + b'\0\0\0\0'
        for v in args:
            send(b, v, False, 6, 6)
        f = read_fields(b)
        if f['count'] != 16:
            errs.append(f'引数が 16 バイト入らない（{f["count"]}）')
        # コマンド 08 = 呼ぶ。ここから fastin が走る
        seq = [v2_keys(0x08, True)] * 6 + [0] * 4      # コマンド 08 → 離して同期
        phase = 0
        for v in data:                                  # 1 スロット = --slot フレーム
            phase ^= 1
            seq += [stream_keys(v, phase)] * a.slot
        seq += [0] * 8
        b.stream(seq)                                   # すき間なく毎フレーム送る
        got = bytes(b.read(BUF, a.n))
        f = read_fields(b)
        print(f'結果 {f["result"]:02X}  戻り値 {f["value"]}  （{a.n} バイト送った）', flush=True)
        if f['result'] != 0xCA:
            errs.append(f'呼べていない（結果 {f["result"]:02X}）')
        if f['value'] != a.n:
            errs.append(f'受け取った数が {f["value"]}（{a.n} のはず）')
        if got != data:
            bad = [i for i in range(a.n) if got[i] != data[i]]
            errs.append(f'中身が違う（{len(bad)} バイト、最初は {bad[:5]}）')
        send(b, 0x00, True, 6, 10)
    print(f'1 バイト {a.slot} フレーム = {FPS / a.slot:.1f} B/s（ゲーム側）')
    print('合格' if not errs else '不合格:\n  ' + '\n  '.join(errs))
    return 1 if errs else 0


if __name__ == '__main__':
    sys.exit(main())
