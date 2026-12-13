"""実機のセーブ（フラッシュ 128 KB まるごと）を画面経由で読み出し、エミュレーター用の .sav を作る（新方式）。

  python frlg_debug_system/tools/installer/dump_save2.py [出力の .sav]

**読むだけ。セーブには何も書かない。** ポケモンセンターのパソコンの前で動かす（v2 を開くのに ACE を使うことがある）。

前の dump_save.py は SB2+0xB20 の dense を使っていたが、2026-12-11 の引っ越しでそこは stage1 になった。
そこで:
  1. v2 をモジュールとして開く（boot.open_v2_module）
  2. dense を区画 D（0x0203A700）に送る
  3. v2 から ReadFlash(16, 0, 作業場所, 4) を呼んでフラッシュのバンク 1 に切り替え、dense で 0x0E000000 から 64 KB 読む
     （区画 16〜31: スロット B の後ろ・殿堂入り・トレーナータワー）
  4. ReadFlash(0, …) でバンク 0 に戻し、同じく 64 KB 読む（区画 0〜15）
  5. どちらも実機で計算したハッシュと突き合わせる（dump_dense.dump がやる）
ReadFlash（0x081C6071）はゲームが使うのと同じ関数で、バンクの切り替えはいつも自分でする。
gSaveDataBuffer（v2 の置き場と重なる）は通らない。
"""
import struct
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
GAME = HERE.parents[2]
sys.path[:0] = [str(HERE), str(GAME / 'scripts'), str(GAME / 'src')]
import boot  # noqa: E402
import box_ace  # noqa: E402
import dense_io  # noqa: E402
import fastio  # noqa: E402
from dump_dense import dump  # noqa: E402
from dump_rom import fnv  # noqa: E402

FLASH = 0x0E000000
BANK = 0x10000
READ_FLASH = 0x081C6071
SCRATCH = 0x0201C000        # gDecompressionBuffer（ReadFlash に 4 バイト読ませるだけ）
DENSE_AT = 0x0203A700       # 区画 D
DENSE = ROOT / 'build' / 'dense_switch_jp_fr.bin'


def describe(sav):
    """スロットごとのカウンター・検査値、いまのスロットのプレイ時間"""
    out = []
    best = None
    for slot in (0, 1):
        secs = [sav[(slot * 14 + i) * 4096:(slot * 14 + i + 1) * 4096] for i in range(14)]
        ok = 0
        cnt = set()
        sb2 = None
        for s in secs:
            sid, chk, sig, c = struct.unpack_from('<HHII', s, 0xFF4)
            if sig != 0x08012025:
                continue
            words = struct.unpack_from('<%dI' % (0xF80 // 4), s)
            t = sum(words) & 0xFFFFFFFF
            if ((t >> 16) + t) & 0xFFFF == chk:
                ok += 1
            cnt.add(c)
            if sid == 0:
                sb2 = s
        c = max(cnt) if cnt else -1
        line = f'スロット {"AB"[slot]}: 正しいセクター {ok}/14、カウンター {sorted(cnt)}'
        if sb2:
            h, m, sec = struct.unpack_from('<HBB', sb2, 0x0E)
            line += f'、プレイ時間 {h}:{m:02d}:{sec:02d}'
            if ok == 14 and (best is None or c > best[0]):
                best = (c, slot, f'{h}-{m:02d}')
        out.append(line)
    for sec in (28, 29, 30, 31):
        s = sav[sec * 4096:(sec + 1) * 4096]
        out.append(f'区画 {sec}: 0xFF 以外 {sum(x != 0xFF for x in s)} バイト')
    return out, best


def main():
    io = box_ace.Io(note='セーブの読み出し（読むだけ）')
    log = open(GAME / 'logs' / 'frlg_debug_system' / 'dump_save2.txt', 'a', encoding='utf-8')
    try:
        h = boot.open_v2_module(io)
        fastio.ensure(h)
        code = DENSE.read_bytes()
        if h.hash(DENSE_AT, len(code)) != fnv(code):
            print(f'dense（{len(code)} バイト）を {DENSE_AT:08X} に送る', flush=True)
            fastio.send(io, h, DENSE_AT, code)
        d = dense_io.Dense(h, log=log)
        banks = {}
        for bank, sector in ((1, 16), (0, 0)):
            h.call(READ_FLASH, sector, 0, SCRATCH, 4)          # バンクを切り替える
            t0 = time.time()
            data = dump(d, DENSE_AT, FLASH, BANK, log=log)
            v = h.hash(FLASH, BANK)
            if v != fnv(data):
                raise SystemExit(f'バンク {bank} のハッシュが合わない（実機 {v:08X} / 読み出し {fnv(data):08X}）')
            banks[bank] = data
            if bank == 1:
                h.call(READ_FLASH, 0, 0, SCRATCH, 4)            # バンク 0 に戻しておく
            print(f'バンク {bank}: {len(data)} バイト、ハッシュ一致（{time.time() - t0:.0f} 秒）', flush=True)
        sav = banks[0] + banks[1]
        lines, best = describe(sav)
        for ln in lines:
            print(' ', ln, flush=True)
        if best is None:
            raise SystemExit('正しいスロットが無い（保存しない）')
        out = Path(sys.argv[1]) if len(sys.argv) > 1 else GAME / 'data' / 'research' / 'save' / f'switch_jp_fr_{best[2]}.sav'
        out.parent.mkdir(parents=True, exist_ok=True)
        if out.exists():
            raise SystemExit(f'{out} はもうある（上書きしない）')
        out.write_bytes(sav)
        print(f'{out} を書いた（{len(sav)} バイト、いまのスロット {"AB"[best[1]]}）', flush=True)
        h.exit()                                                 # v2 を閉じてフィールドに戻す
    finally:
        io.close()


if __name__ == '__main__':
    main()
