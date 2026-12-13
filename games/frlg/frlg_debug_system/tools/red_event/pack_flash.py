"""フラッシュの区画 30・31（8192 バイト）に入れる中身を作る。

  python frlg_debug_system/tools/red_event/pack_flash.py         # data/red_event/flash_image.bin を作る
  python frlg_debug_system/tools/red_event/pack_flash.py --check # Python の展開と convert_gfx の 4bpp を突き合わせる

中身（すべて区画 30 の先頭からの位置。区画 31 はそのまま続き）:
  +0x00 'RED' 版 2（module_builder.build_flash が、この形を LZ77 で縮めて常駐コード・曲と一緒に並べ直す）
  +0x04 u16 絵の数 n、u16 常駐コードの位置（HOOK_OFF = 0x40）
  +0x08 u16 常駐コードの長さ、u16 絵の表の位置
  +0x0C u32 全体の FNV-1a（+0x0C を 0 として計算）
  +0x10 パレット 32 バイト（初代の 4 階調。色番号 0 透明・1 白・2 明・3 暗・4 黒）
  +0x30 予備
  +0x40 常駐コード（battle_hook.s を HOOK_BASE + 0x40 で組んだもの）
  絵の表: n × 8 バイト（u32 指紋・u16 絵の位置・u8 種類 0 トレーナー/1 ポケモン・u8 予備）
  絵: 56×56 の濃さ 2 ビット × 3136 = 784 バイト（左上から横に、1 バイトに 4 ドット、下位から）。
      透明は入れない（戦闘中のコードが、ふちから白を塗りつぶして作り直す。flood を参照）

指紋 = FRLG がその絵を展開したときの 1 コマ目（0x800 バイト）を 32 ビットずつ足したもの（下位 32 ビット）。
戦闘中のコードは、敵の置き場（gMonSpritesGfxPtr->sprites[1]）の指紋が表にあれば、その絵を初代のものに描き直す。
"""
import argparse
import json
import struct
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SYS = HERE.parents[1]
GAME = SYS.parent
sys.path[:0] = [str(HERE), str(SYS / 'tools' / 'installer')]
import convert_gfx as CG  # noqa: E402
import gen1pic  # noqa: E402
import lz77  # noqa: E402
import trainer_builder as TB  # noqa: E402
from dump_rom import fnv  # noqa: E402

ROM = GAME / 'data' / 'research' / 'rom' / 'switch_jp_fr_16m.bin'
DATA = SYS / 'data' / 'red_event'
OUT = DATA / 'flash_image.bin'
MON_FRONT = 0x081EDF98       # gMonFrontPicTable（8 バイト: 番地・大きさ・種族）。エミュの展開と一致を確認
TRAINER_FRONT = 0x081F2468   # gTrainerFrontPicTable（RED は 135）
FACILITY_TO_PIC = 0x08209BB8
SIZE = 8192
HOOK_OFF = 0x40


def frlg_pic(table, idx):
    rom = ROM.read_bytes()
    p, sz, tag = struct.unpack_from('<IHH', rom, table - 0x08000000 + 8 * idx)
    return lz77.decompress(rom[p - 0x08000000:])[:0x800]


def fingerprint(frame):
    return sum(struct.unpack('<512I', frame[:0x800])) & 0xFFFFFFFF


def rle(mask):
    """mask: 3136 個の 0/1（1 = 透明）。透明から始めて交互の長さ"""
    out, cur, i = bytearray(), 1, 0
    while i < len(mask):
        n = 0
        while i < len(mask) and mask[i] == cur and n < 255:
            n += 1
            i += 1
        out.append(n)
        cur ^= 1
    return bytes(out)


def encode_pic(grid):
    """grid: 56×56 の色番号（0 透明 / 1〜4）→ 濃さ 2 ビット × 3136 = 784 バイト（左上から横に、1 バイトに 4 ドット、下位から）。
    透明は入れない。戦闘中のコードが「ふちから 4 方向に白を塗りつぶして届く所」として計算し直す
    （convert_gfx.to_index_grid と同じ決め方なので、元と同じになる。7 枚とも一致を確かめた 2026-12-14）
    濃さは「上の行の同じ所の濃さ」との XOR で持つ（LZ77 で縮みやすい。1 行目の上は 3 とみなす）。"""
    packed = bytearray(784)
    k = 0
    up = [3] * 56
    for row in grid:
        cur = [0 if v == 0 else v - 1 for v in row]
        for x, c in enumerate(cur):
            packed[k >> 2] |= (c ^ up[x]) << ((k & 3) * 2)
            k += 1
        up = cur
    return bytes(packed)


W = 58          # 塗りつぶしの作業場の 1 行（56 ＋ 両側に透明の 1 ドット）


def flood(blob):
    """戦闘中のコードと同じ手順: 作業場（58×58、まわりは 0 = 透明）に濃さ＋1 を置き、白（1）で隣に 0 があるものを 0 にする。
    前から・後ろからを交互に、変わらなくなるまでくり返す。戻り値: (作業場, くり返した回数)"""
    buf = bytearray(W * W)
    for k in range(3136):
        y, x = divmod(k, 56)
        i = (y + 1) * W + x + 1
        up = (buf[i - W] - 1) & 3                  # 上の行の濃さ（1 行目の上はまわりの 0 なので 3）
        buf[i] = (((blob[k >> 2] >> ((k & 3) * 2)) & 3) ^ up) + 1
    sweeps = 0
    lo, hi = W + 1, W * (W - 1) - 1
    while True:
        changed = False
        rng = range(lo, hi) if sweeps % 2 == 0 else range(hi - 1, lo - 1, -1)
        for i in rng:
            if buf[i] == 1 and (buf[i - 1] == 0 or buf[i + 1] == 0 or buf[i - W] == 0 or buf[i + W] == 0):
                buf[i] = 0
                changed = True
        sweeps += 1
        if not changed:
            return buf, sweeps


def decode_pic(blob, yoff=8):
    """戦闘中のコードと同じ手順で 64×64 の 4bpp に展開する（確かめ用）。yoff = 56×56 を置く縦の位置"""
    buf, _ = flood(blob)
    out = bytearray(2048)
    for k in range(3136):
        y0, x0 = divmod(k, 56)
        v = buf[(y0 + 1) * W + x0 + 1]
        if not v:
            continue
        x, y = x0 + 4, y0 + yoff
        off = (y >> 3) * 256 + (x >> 3) * 32 + (y & 7) * 4 + ((x & 7) >> 1)
        out[off] |= v << ((x & 1) * 4)
    return bytes(out)


def last_row_frlg(frame):
    """FRLG の 64×64 の絵（4bpp タイル）で、色の付いたいちばん下の行"""
    last = -1
    for y in range(64):
        for x in range(0, 64, 2):
            if frame[(y >> 3) * 256 + (x >> 3) * 32 + (y & 7) * 4 + ((x & 7) >> 1)]:
                last = y
                break
    return last


def y_offset(frame, grid):
    """初代の絵の足もとを FRLG の絵の足もとにそろえる縦の位置。
    ゲームは種族ごとに「FRLG の絵の下の余白」だけスプライトを下げて置く（gMonFrontPicCoords）ので、
    枠の下端にそろえると、余白の大きい種族ほど沈んで HP の枠にかかる"""
    rows = [y for y, row in enumerate(grid) if any(row)]
    if not rows:
        return 8
    want = last_row_frlg(frame) - rows[-1]
    return max(-rows[0], min(63 - rows[-1], want))


def pics():
    """[(名前, 種類, FRLG の指紋, 初代の 56×56 の色番号, 縦の位置)]"""
    idx = json.loads((DATA / 'graphics' / 'index.json').read_text(encoding='utf-8'))
    cfg = TB.load()
    rom = ROM.read_bytes()
    out = []
    red_pic = rom[FACILITY_TO_PIC - 0x08000000 + cfg.get('facility_class', 134)]
    g = CG.to_index_grid(gen1pic.to_pixels(7, (DATA / 'graphics' / 'red.2bpp').read_bytes()))
    f = frlg_pic(TRAINER_FRONT, red_pic)
    out.append(('red', 0, fingerprint(f), g, y_offset(f, g)))
    seen = set()
    for m in cfg['party']:
        sp = m['species']
        if sp in seen:
            continue
        seen.add(sp)
        name = idx[sp]['name']
        g = CG.to_index_grid(gen1pic.to_pixels(7, (DATA / 'graphics' / f'{name}.2bpp').read_bytes()))
        f = frlg_pic(MON_FRONT, TB.species_id(sp))
        out.append((name, 1, fingerprint(f), g, y_offset(f, g)))
    return out


def build(hook=b'', colors=None):
    ev = json.loads((DATA / 'event_config.json').read_text(encoding='utf-8'))
    colors = colors or ev.get('classic_palette') or CG.DEFAULT_PALETTE
    ps = pics()
    if len({p[2] for p in ps}) != len(ps):
        raise ValueError('指紋がぶつかった')
    table_off = (HOOK_OFF + len(hook) + 3) & ~3
    pos = table_off + 8 * len(ps)
    table, blobs = bytearray(), bytearray()
    for name, kind, fp, g, yoff in ps:
        blob = encode_pic(g)
        table += struct.pack('<IHBb', fp, pos + len(blobs), kind, yoff)
        blobs += blob
    img = bytearray(SIZE)
    img[0:4] = b'RED\x02'
    struct.pack_into('<HHHH', img, 4, len(ps), HOOK_OFF, len(hook), table_off)
    img[0x10:0x30] = CG.palette_bytes(colors)
    img[HOOK_OFF:HOOK_OFF + len(hook)] = hook
    end = table_off + len(table) + len(blobs)
    if end > SIZE:
        raise ValueError(f'区画に入らない（{end} バイト／{SIZE}）')
    img[table_off:end] = table + blobs
    img[end:] = b'\xff' * (SIZE - end)          # 消したままの状態（書く量は変わらないが、見て分かりやすい）
    struct.pack_into('<I', img, 0x0C, fnv(bytes(img)))
    return bytes(img), {'pics': [(n, k, f'{fp:08X}', yo) for n, k, fp, _, yo in ps], 'table': table_off,
                        'end': end, 'hook': len(hook)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--check', action='store_true')
    a = ap.parse_args()
    if a.check:
        bad = 0
        for name, kind, fp, g, yoff in pics():
            want = (DATA / 'graphics' / f'{name}.4bpp').read_bytes()
            got = decode_pic(encode_pic(g))       # convert_gfx の .4bpp は下端にそろえた形（8）で比べる
            print(f'{name}: 縦の位置 {yoff}（前は 8）・指紋 {fp:08X}・塗りつぶし {flood(encode_pic(g))[1]} 回・展開 {"一致" if got == want else "不一致"}')
            bad += got != want
        return 1 if bad else 0
    img, info = build()
    OUT.write_bytes(img)
    print(f'{OUT}（常駐なし）: 絵 {len(info["pics"])} 枚、使った長さ {info["end"]}／{SIZE}')
    for p in info['pics']:
        print('  ', p)
    return 0


if __name__ == '__main__':
    sys.exit(main())
