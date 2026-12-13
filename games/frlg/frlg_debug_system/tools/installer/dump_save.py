"""【もう使えない。tools/installer/dump_save2.py を使う】SB2+0xB20 の dense は 2026-12-11 の引っ越しで stage1 になった。

実機のセーブ（フラッシュ）を画面経由で読み出し、エミュレーター用の .sav を作る。

  python frlg_debug_system/tools/installer/dump_save.py [出力の .sav]
v2 を B+SELECT で開き、dense（セーブの中・SB2+0xB20）でフラッシュ 0x0E000000 から 64 KB を読む。
**読むだけ**（dense は ldrb）。バンク切り替えの書き込みはしないので、いま選ばれているバンク 0 だけを読む。
バンク 0 には現在のスロット（セクター 0〜13）がまるごと入っているので、
後ろを 0xFF で埋めれば 128 KB の .sav になり、mGBA でそのまま読み込める（実機で確認済み）。
"""
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
GAME = HERE.parents[2]
sys.path.insert(0, str(HERE)); sys.path.insert(0, str(GAME / 'scripts')); sys.path.insert(0, str(GAME / 'src'))
import box_ace  # noqa: E402
import dense_io  # noqa: E402
import hexpad2_io  # noqa: E402
from dump_dense import dump  # noqa: E402
from dump_rom import fnv  # noqa: E402

FLASH = 0x0E000000
BANK = 0x10000
DENSE_OFF = 0xB20          # SaveBlock2 の中の dense の位置
SB2PTR = 0x0300423C


def main():
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else GAME / 'data/research/save/switch_jp_fr.sav'
    raw = GAME / 'data/research/save/flash_bank0.bin'
    raw.parent.mkdir(parents=True, exist_ok=True)
    log = open(GAME / 'logs/frlg_debug_system/dump_save.txt', 'a', encoding='utf-8')
    io = box_ace.Io(note='セーブの読み出し')
    try:
        io.pad.d.press('B', 'MINUS', ms=1700, release_ms=200, wait=True); time.sleep(1.2)
        h = hexpad2_io.Hexpad2(io, log=log); d = dense_io.Dense(h, log=log)
        sb2 = int.from_bytes(h.dump(SB2PTR, 4), 'little')
        code = sb2 + DENSE_OFF
        print(f'SaveBlock2 {sb2:08X}  dense {code:08X}', flush=True)
        data = dump(d, code, FLASH, BANK, log=log)
        v = h.hash(FLASH, len(data))
        if v != fnv(data):
            raise SystemExit(f'ハッシュが合わない（実機 {v:08X} / 読み出し {fnv(data):08X}）')
        raw.write_bytes(data)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(data + b'\xff' * (0x20000 - len(data)))
        print(f'ハッシュ一致。{raw} と {out}（{out.stat().st_size} バイト）を書いた', flush=True)
    finally:
        io.close()


if __name__ == '__main__':
    main()
