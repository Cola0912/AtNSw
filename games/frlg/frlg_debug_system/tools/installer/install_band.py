"""状態表示の帯（band）を組み立てて、VBlank の割り込み表に鎖でつなぐ。

  python frlg_debug_system/tools/installer/install_band.py          # 実機に入れる（v2 が必要）
  python frlg_debug_system/tools/installer/install_band.py --off    # 外す

帯は常駐コードの前に入り、先に常駐コード（またはもとの VBlank）を呼んでから描く。
常駐コードそのものには手を入れない。
"""
import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(HERE), str(ROOT / 'tests' / 'harness')]
import run_harness as rh  # noqa: E402

SRC = ROOT / 'src' / 'ram_writer' / 'band.s'
BASE = 0x0203A580              # 区画 C（docs/bootloader.md のオーバーレイ割り当て）
MAPBASE = 0x0600F800           # BG0 のタイルマップ（0 行目）
CHARBASE = 0x06008000 + 0x38 * 32   # 使われていないタイル 0x38 から
TILE0 = 0x38
BG0CNT_OK = 0x1F08             # フィールドのときの BG0CNT（エミュレーターと実機で確認）
RNG_ADDR = 0x03004230
FIELD_CB1 = 0x08059605
VBLANK_SLOT = 0x03002740
ORIG_VBLANK = 0x0800071D
RES_BASE = 0x03004864          # 常駐コード


def state_of(slot, installed=None):
    """割り込み表に入っている常駐コードを見分けて、その state の番地を返す（分からなければ 0）。

    記録つき（TRACE）版と普通の版は入口の番地が同じなので、実機に置いてある中身と見比べて決める。
    installed は入口から 216 バイト以上の実際の中身。渡さないときは見分けられないので 0 を返す。"""
    import install_resident as ir
    if installed is None:
        return 0
    for trace in (True, False):
        code = ir.build(trace)
        tag = 'device_trace' if trace else 'device'
        sy = {n: int(a, 16) for a, _, n in (l.split() for l in rh.tool('nm', rh.B / f'resident_{tag}.elf').splitlines())}
        ncode = sy['saved'] - sy['resident']        # saved 以降は実行時データなので比べない
        if slot in (sy['resident'], sy['resident'] | 1) and installed[:ncode] == code[:ncode]:
            return sy['state']
    return 0


def syms(next_handler, row=0, state_addr=0):
    p = json.load(open(ROOT / 'profiles/switch_jp_fr/profile.json', encoding='utf-8'))
    return {'NEXT': next_handler, 'GMAIN': int(p['gMain']['addr'], 16), 'FIELD_CB1': FIELD_CB1,
            'RNG_ADDR': RNG_ADDR, 'SB1PTR': int(p['pointers']['gSaveBlock1Ptr']['addr'], 16),
            'MAPBASE': MAPBASE + row * 64, 'CHARBASE': CHARBASE, 'TILE0': TILE0, 'BG0CNT_OK': BG0CNT_OK,
            'STATE_ADDR': state_addr}


def build(next_handler, base=BASE, row=0, tag='device', state_addr=0):
    defs = []
    for k, v in syms(next_handler, row, state_addr).items():
        defs += ['--defsym', f'{k}={v:#x}']
    o = rh.B / f'band_{tag}.o'; elf = rh.B / f'band_{tag}.elf'; out = rh.B / f'band_{tag}.bin'
    rh.B.mkdir(exist_ok=True)
    rh.tool('as', '-mcpu=arm7tdmi', '-mthumb', *defs, '-o', o, SRC)
    rh.tool('ld', '-Ttext', f'{base:#x}', '-e', f'{base:#x}', '-o', elf, o)
    rh.tool('objcopy', '-O', 'binary', elf, out)
    return out.read_bytes()


def symbols(tag='device'):
    elf = rh.B / f'band_{tag}.elf'
    return {n: int(a, 16) for a, _, n in (l.split() for l in rh.tool('nm', elf).splitlines())}



def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--off', action='store_true', help='帯を外して割り込み表を元に戻す')
    ap.add_argument('--row', type=int, default=0, help='画面の何行目に出すか（0 = 一番上）')
    a = ap.parse_args()
    GAME = ROOT.parent
    sys.path[:0] = [str(GAME / 'scripts'), str(GAME / 'src')]
    import box_ace  # noqa: E402
    import hexpad2_io  # noqa: E402
    import time
    io = box_ace.Io(note='状態表示の帯')
    try:
        io.pad.d.press('B', 'MINUS', ms=1700, release_ms=200, wait=True); time.sleep(1.2)
        h = hexpad2_io.Hexpad2(io); h.read()
        slot = int.from_bytes(h.dump(VBLANK_SLOT, 4), 'little')
        print(f'いまの割り込み表 {slot:08X}')
        if a.off:
            if slot != (BASE | 1):
                raise SystemExit('帯は入っていない')
            nxt = int.from_bytes(h.dump(symbols()['nextptr'], 4), 'little')
            h.write(VBLANK_SLOT, nxt.to_bytes(4, 'little'), (BASE | 1).to_bytes(4, 'little'))
            print(f'割り込み表を {nxt:08X} に戻した')
            return
        if slot == (BASE | 1):
            raise SystemExit('すでに帯が入っている（入れ直すときは先に --off）')
        st = state_of(slot, h.dump(slot & ~1, 216) if 0x03000000 <= (slot & ~1) < 0x03008000 else None)
        print(f'常駐コードの state = {st:08X}' if st else '常駐コードを見分けられない（state 判定なし）', flush=True)
        code = build(slot, row=a.row, state_addr=st)    # いま入っているものに鎖でつなぐ
        print(f'band {len(code)} バイト → {BASE:08X}（次 {slot:08X}）', flush=True)
        for i in range(0, len(code), 8):
            chunk = code[i:i + 8].ljust(8, b'\x00')
            h.write(BASE + i, chunk, h.dump(BASE + i, 8))
        v = h.hash(BASE, len(code))
        from dump_rom import fnv
        if v != fnv(code):
            raise SystemExit(f'書き込みが合わない（実機 {v:08X} / 手元 {fnv(code):08X}）')
        print('ハッシュ一致。割り込み表を差し替える', flush=True)
        h.write(VBLANK_SLOT, (BASE | 1).to_bytes(4, 'little'), slot.to_bytes(4, 'little'))
        print('入れた')
    finally:
        io.close()


if __name__ == '__main__':
    main()
