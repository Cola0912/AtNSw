"""hexpad v2 の書き込み速度を、エミュレーターでフレーム単位に測る（Phase 8-0 / 8-1）。

実機の M5Stack・Switch の遅れを含まない「ゲーム側だけの下限」を出す。
画面は撮らず、BG0 のマップ（VRAM）を直に読んで入力欄 16 バイトを確かめるので速くて正確。

  python frlg_debug_system/tests/emu/bench_v2_write.py
"""
import sys
import time
from pathlib import Path

SYS = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(SYS / 'tools' / 'emu'), str(SYS / 'tools' / 'installer'), str(SYS / 'tests' / 'harness')]
import install_resident as IR  # noqa: E402
import run_harness  # noqa: E402
from bench import Bench, B_, SELECT, patch_keyinput, v2_keys  # noqa: E402

MAP = 0x0600F800          # BG0 のマップ（1 行 32 項目）
TILE_C = 0xE08F
FPS = 59.7275


def nib(entry):
    """マス 1 つ = 4 ビット。0 は色の表 15（+0x1000）"""
    if entry == TILE_C + 0x1000:
        return 0
    v = entry - TILE_C
    return v if 0 <= v <= 15 else None


def read_row(b, row):
    d = b.read(MAP + row * 0x40, 64)
    return [nib(d[i] | d[i + 1] << 8) for i in range(0, 64, 2)]


def read_fields(b):
    """0 行目: アドレス 8 / 個数 2 / 結果 2 / 値 8。空きマスの位置は実際の並びから決める"""
    r = read_row(b, 0)
    def num(cells):
        v = 0
        for c in cells:
            if c is None:
                return None
            v = v * 16 + c
        return v
    return {'addr': num(r[0:8]), 'count': num(r[9:11]), 'result': num(r[12:14]),
            'value': num(r[15:23]), 'raw': r[:24]}


def read_buf(b, n):
    """入力欄 n バイト（1 行目に 12・2 行目に 4）"""
    r1, r2 = read_row(b, 1), read_row(b, 2)
    cells = r1[:24] + r2[:8]
    out = []
    for i in range(n):
        hi, lo = cells[i * 2], cells[i * 2 + 1]
        out.append(None if hi is None or lo is None else hi * 16 + lo)
    return out


def send(b, byte, cmd, hold, gap):
    b.step_frames(hold, v2_keys(byte, cmd))
    b.step_frames(gap, 0)


def trial(b, data, hold, gap):
    """入力欄を消してから data を送り、読み返して合っているかを返す"""
    send(b, 0x01, True, 6, 10)                      # 命令 01 = 入力欄を消す（確実な速さで）
    f = read_fields(b)
    if f['count'] != 0:
        return {'ok': False, 'why': f'消せない（個数 {f["count"]}）'}
    t0 = time.time()
    for v in data:
        send(b, v, False, hold, gap)
    dt = time.time() - t0
    f = read_fields(b)
    got = read_buf(b, len(data))
    ok = f['count'] == len(data) and got == list(data)
    bad = [(i, hex(a), hex(b_) if b_ is not None else '?') for i, (a, b_) in enumerate(zip(data, got)) if a != b_]
    return {'ok': ok, 'count': f['count'], 'result': f['result'], 'bad': bad[:4],
            'frames_per_byte': hold + gap, 'bps_game': FPS / (hold + gap), 'wall': dt}


def main():
    code, _ = patch_keyinput(IR.build(trace=False))
    data = bytes([0x00, 0xFF, 0x3C, 0x91, 0x17, 0xE8, 0x55, 0xAA,
                  0x01, 0xFE, 0x80, 0x7F, 0x42, 0xBD, 0x08, 0xF7])
    rows = []
    with Bench() as b:
        b.to_field()
        b.hold_hw(0)
        b.write(IR.BASE, code)
        b.u32w(IR.VBLANK_SLOT, IR.BASE | 1)
        b.hold_hw(B_ | SELECT); b.run(95 / FPS); b.hold_hw(0); b.run(0.3)
        f = read_fields(b)
        print('v2 の 0 行目', [f'{c:X}' if c is not None else '?' for c in f['raw']], flush=True)
        print('アドレス', None if f['addr'] is None else f'{f["addr"]:08X}',
              '個数', f['count'], '結果', None if f['result'] is None else f'{f["result"]:02X}', flush=True)
        if f['addr'] is None:
            raise SystemExit('v2 が開いていない（0 行目が読めない）')

        for hold, gap in [(6, 12), (6, 6), (4, 4), (3, 3), (3, 2), (3, 1), (2, 2), (2, 1), (4, 1), (5, 1)]:
            r = trial(b, data, hold, gap)
            rows.append(((hold, gap), r))
            print(f'押し {hold}f / 離し {gap}f → {"合格" if r["ok"] else "不合格"} '
                  f'{r.get("frames_per_byte")}f/B = {r.get("bps_game", 0):.1f} B/s  {r.get("why", "")} {r.get("bad", "")}',
                  flush=True)
        send(b, 0x00, True, 6, 10)      # 命令 00 = 終了
    best = max((r['bps_game'] for _, r in rows if r['ok']), default=0)
    print(f'\nゲーム側だけの上限（エミュレーター、遅れなし）: {best:.1f} B/s')
    return 0


if __name__ == '__main__':
    sys.exit(main())
