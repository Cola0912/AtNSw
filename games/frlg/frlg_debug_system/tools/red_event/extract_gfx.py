"""初代の ROM から、レッドの正面画像と手持ちの正面画像（4 階調）を取り出す。

  python frlg_debug_system/tools/red_event/extract_gfx.py [--rom 赤のROM] [--check]

出力（git には含めない）: frlg_debug_system/data/red_event/graphics/<名前>.png と .2bpp
  red.png … レッドの正面（7×7 タイル）
  <種族>.png … 手持ちの正面（5×5〜7×7。初代と同じく 7×7 の下・中央に置き直したもの）

在りかの決め方（すべて ROM の中から引く。pokegreen は答え合わせにだけ使う）:
  - 種族の絵: 種族データの表（フシギダネの 1 行で探す。1 匹 28 バイト、+11 に正面の番地）と、
    home/pics.asm の「内部番号でバンクを決める」規則
  - レッド: `ld de, RedPicFront / lb bc, BANK(RedPicFront), $01`（トレーナーカード）と
    `… , $00`（オーキドの話）の 2 か所の命令列が同じ番地を指す所
--check で pokegreen の gfx/*.png と 1 ドットずつ比べる。
"""
import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SYS = HERE.parents[1]
ROOT = SYS.parents[2]
OUT = SYS / 'data' / 'red_event' / 'graphics'
REF = ROOT / 'external' / 'ref' / 'pokegreen'
DEFAULT_ROM = ROOT / '実機データ' / 'Game Boy' / 'Pokémon Red.gb'
sys.path.insert(0, str(HERE))
import gen1pic  # noqa: E402

# 図鑑番号・内部番号（pokegreen constants/pokemon_constants.asm）・名前
MONS = {
    'SPECIES_PIKACHU': (25, 0x54, 'pikachu'),
    'SPECIES_LAPRAS': (131, 0x13, 'lapras'),
    'SPECIES_SNORLAX': (143, 0x84, 'snorlax'),
    'SPECIES_VENUSAUR': (3, 0x9A, 'venusaur'),
    'SPECIES_CHARIZARD': (6, 0xB4, 'charizard'),
    'SPECIES_BLASTOISE': (9, 0x1C, 'blastoise'),
}
MEW, TANGELA, MOLTRES, DODRIO, BULBASAUR = 0x15, 0x1E, 0x49, 0x74, 0x99
BULBASAUR_ROW = bytes([1, 45, 49, 49, 45, 65, 0x16, 0x03, 45, 64])   # 図鑑 1・種族値・くさ／どく・捕獲率・経験値


def rom_off(bank, addr):
    return addr if addr < 0x4000 else bank * 0x4000 + (addr - 0x4000)


def pic_bank(internal):
    """home/pics.asm の UncompressMonSprite と同じ規則"""
    if internal == MEW:
        return 1
    if internal < TANGELA + 1:
        return 0x09
    if internal < MOLTRES + 1:
        return 0x0A
    if internal < DODRIO + 1:
        return 0x0B
    if internal < BULBASAUR + 1:
        return 0x0C
    return 0x0D


def base_stats_table(rom):
    i = rom.find(BULBASAUR_ROW)
    if i < 0 or rom.find(BULBASAUR_ROW, i + 1) >= 0:
        raise RuntimeError('種族データの表が 1 か所に決まらない')
    return i


def red_pic(rom):
    """トレーナーカードと、オーキドの話の命令列が同じ (番地, バンク) を指す所"""
    a, b = {}, {}
    for i in range(len(rom) - 6):
        if rom[i] == 0x11 and rom[i + 3] == 0x01 and rom[i + 4] in (0, 1):
            key = (rom[i + 1] | rom[i + 2] << 8, rom[i + 5])
            (a if rom[i + 4] == 1 else b).setdefault(key, []).append(i)
    both = [k for k in a if k in b and 0x4000 <= k[0] < 0x8000 and k[1] > 0]
    for addr, bank in both:
        try:
            w, data, n = gen1pic.uncompress(rom, rom_off(bank, addr))
        except (gen1pic.BadPic, IndexError):
            continue
        if w == 7:
            return rom_off(bank, addr), w, data, n
    raise RuntimeError('レッドの絵が見つからない')


def overworld_table(rom):
    """フィールドの人の絵の表（1 行 4 バイト: 番地 dw・大きさ db（12 タイル＝0xC0 か 4 タイル＝0x40）・バンク db）。
    この形が 50 行以上続く所を探す。1 行目が SPRITE_RED（pokegreen data/sprites/sprites.asm と同じ並び）"""
    def ok(i):
        return 0x40 <= rom[i + 1] < 0x80 and rom[i + 2] in (0xC0, 0x40) and 0 < rom[i + 3] < 0x40
    found = []
    for i in range(0, len(rom) - 200):
        if all(ok(i + 4 * k) for k in range(50)) and not ok(i - 4):
            found.append(i)
    if len(found) != 1:
        raise RuntimeError(f'人の絵の表が 1 か所に決まらない（{len(found)}）')
    return found[0]


def red_overworld(rom):
    """フィールドのレッド: 16×16 が 6 コマ（下・上・左・下を歩く・上を歩く・左を歩く）、2bpp 24 タイル 384 バイト。
    表の大きさは 12 タイルだが、歩くコマの 12 タイルがすぐ後ろに続く（engine/overworld/map_sprites.asm）"""
    t = overworld_table(rom)
    addr, size, bank = rom[t] | rom[t + 1] << 8, rom[t + 2], rom[t + 3]
    if size != 0xC0:
        raise RuntimeError('1 行目が 12 タイルの人ではない')
    off = rom_off(bank, addr)
    return t, off, rom[off:off + 384]


def ow_pixels(data):
    """2bpp 24 タイル（2 タイル幅）→ 96 行 × 16 の色番号（0 白〜3 黒）"""
    rows = []
    for ty in range(12):
        for y in range(8):
            row = []
            for tx in range(2):
                t = (ty * 2 + tx) * 16
                lo, hi = data[t + y * 2], data[t + y * 2 + 1]
                row += [((lo >> (7 - x)) & 1) | (((hi >> (7 - x)) & 1) << 1) for x in range(8)]
            rows.append(row)
    return rows


def center7(width, data):
    """初代の戦闘と同じく、小さい絵を 7×7 の下・中央に置く（2bpp タイル、7×7×16 バイト）"""
    if width == 7:
        return data
    out = bytearray(7 * 7 * 16)
    ox = (7 - width + 1) // 2      # 5×5 → 左 1 列あける（初代の LoadUncompressedSpriteData と同じ）
    oy = 7 - width
    for t in range(width * width):
        x, y = t % width, t // width
        d = (y + oy) * 7 + (x + ox)
        out[d * 16:(d + 1) * 16] = data[t * 16:(t + 1) * 16]
    return bytes(out)


def save_png(path, width, data):
    from PIL import Image
    px = gen1pic.to_pixels(width, data)
    n = width * 8
    img = Image.new('L', (n, n))
    img.putdata([(3 - v) * 85 for row in px for v in row])      # 0 白 … 3 黒
    img.save(path)


def compare_png(path, width, data):
    from PIL import Image
    img = Image.open(path).convert('L')
    n = width * 8
    if img.size != (n, n):
        return f'大きさが違う {img.size} / {(n, n)}'
    px = gen1pic.to_pixels(width, data)
    got = [(3 - v) * 85 for row in px for v in row]
    want = [min(range(4), key=lambda k: abs(k * 85 - v)) * 85 for v in img.getdata()]
    diff = sum(1 for x, y in zip(got, want) if x != y)
    return None if diff == 0 else f'{diff} ドット違う'


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--rom', default=str(DEFAULT_ROM))
    ap.add_argument('--check', action='store_true', help='pokegreen の PNG と比べる')
    a = ap.parse_args()
    rom = Path(a.rom).read_bytes()
    OUT.mkdir(parents=True, exist_ok=True)
    index, errs = {}, []
    off, w, data, n = red_pic(rom)
    (OUT / 'red.2bpp').write_bytes(data)
    save_png(OUT / 'red.png', w, data)
    index['red'] = {'rom_offset': off, 'width': w, 'compressed': n}
    print(f'レッド: ROM 0x{off:05X}（{n} バイト）→ {w}×{w} タイル')
    if a.check:
        r = compare_png(REF / 'gfx' / 'player' / 'red.png', w, data)
        print('  pokegreen と:', r or '完全一致'); r and errs.append('red ' + r)
    t, off, ow = red_overworld(rom)
    (OUT / 'red_ow.2bpp').write_bytes(ow)
    from PIL import Image
    img = Image.new('L', (16, 96))
    img.putdata([(3 - v) * 85 for row in ow_pixels(ow) for v in row])
    img.save(OUT / 'red_ow.png')
    index['red_ow'] = {'table': t, 'rom_offset': off, 'bytes': len(ow)}
    print(f'フィールドのレッド: 表 ROM 0x{t:05X} → ROM 0x{off:05X}（384 バイト、16×16 が 6 コマ）')
    if a.check:
        ref = Image.open(REF / 'gfx' / 'sprites' / 'red.png').convert('L')
        want = [min(range(4), key=lambda k: abs(k * 85 - v)) * 85 for v in ref.getdata()]
        got = [(3 - v) * 85 for row in ow_pixels(ow) for v in row]
        diff = sum(1 for x, y in zip(got, want) if x != y)
        print('  pokegreen と:', '完全一致' if diff == 0 else f'{diff} ドット違う')
        diff and errs.append(f'red_ow {diff} ドット違う')
    tbl = base_stats_table(rom)
    print(f'種族データの表: ROM 0x{tbl:05X}')
    for key, (dex, internal, name) in MONS.items():
        row = tbl + (dex - 1) * 28
        if rom[row] != dex:
            errs.append(f'{name}: 表の図鑑番号が違う'); continue
        ptr = rom[row + 11] | rom[row + 12] << 8
        off = rom_off(pic_bank(internal), ptr)
        w, data, n = gen1pic.uncompress(rom, off)
        if rom[row + 10] != (w << 4 | w):
            errs.append(f'{name}: 大きさの欄 {rom[row + 10]:02X} と絵 {w} が合わない')
        if a.check:
            r = compare_png(REF / 'gfx' / 'pokemon' / 'front' / f'{name}.png', w, data)
            print(f'  {name}: pokegreen と', r or '完全一致'); r and errs.append(f'{name} {r}')
        full = center7(w, data)
        (OUT / f'{name}.2bpp').write_bytes(full)
        save_png(OUT / f'{name}.png', 7, full)
        index[key] = {'name': name, 'rom_offset': off, 'width': w, 'compressed': n}
        print(f'{name}: 図鑑 {dex}／内部 0x{internal:02X}／ROM 0x{off:05X}（{n} バイト）→ {w}×{w}')
    (OUT / 'index.json').write_text(json.dumps(index, ensure_ascii=False, indent=1), encoding='utf-8')
    print('合格' if not errs else '不合格:\n  ' + '\n  '.join(errs))
    return 1 if errs else 0


if __name__ == '__main__':
    sys.exit(main())
