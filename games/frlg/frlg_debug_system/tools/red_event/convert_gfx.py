"""初代の絵（2bpp、7×7 タイル＝56 ドット四方）を、FRLG の戦闘の絵の形（4bpp、64×64 ドット＝8×8 タイル、
2048 バイト）とパレット（16 色、32 バイト）に直す。

  python frlg_debug_system/tools/red_event/convert_gfx.py

出力（git には含めない）: frlg_debug_system/data/red_event/graphics/<名前>.4bpp と palettes/<名前>.gbapal、
  確かめ用に graphics/<名前>_gba.png（FRLG の戦闘の背景色の上に置いた見え方）

色の決め方
  - 4 階調はそのまま。画面全体ではなく、この絵だけが白黒になる。
  - 絵の外側の白（ふちから塗りつぶしで届く白）は透明（色番号 0）。内側の白は白（色番号 1）のまま残す。
  - 色番号 1 白・2 明るい灰・3 暗い灰・4 黒。色は event_config.json の classic_palette で変えられる。
置き方: 64×64 の枠の下端・左右中央（横 4 ドット・縦 8 ドットずらす）。
"""
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SYS = HERE.parents[1]
GFX = SYS / 'data' / 'red_event' / 'graphics'
PAL = SYS / 'data' / 'red_event' / 'palettes'
CFG = SYS / 'data' / 'red_event' / 'event_config.json'
sys.path.insert(0, str(HERE))
import gen1pic  # noqa: E402

DEFAULT_PALETTE = [[248, 248, 248], [168, 168, 168], [88, 88, 88], [16, 16, 16]]   # 白 明 暗 黒（RGB）
NAMES = ['red', 'pikachu', 'lapras', 'snorlax', 'venusaur', 'charizard', 'blastoise']


def rgb555(c):
    r, g, b = (v >> 3 for v in c)
    return r | g << 5 | b << 10


def to_index_grid(px):
    """0〜3 の濃さ → 色番号（0 透明 / 1〜4）。ふちから 4 方向に塗りつぶして届く白だけ透明"""
    n = len(px)
    out = [[px[y][x] + 1 for x in range(n)] for y in range(n)]
    stack = [(x, y) for x in range(n) for y in (0, n - 1)] + [(x, y) for y in range(n) for x in (0, n - 1)]
    seen = set()
    while stack:
        x, y = stack.pop()
        if (x, y) in seen or not (0 <= x < n and 0 <= y < n) or px[y][x] != 0:
            continue
        seen.add((x, y))
        out[y][x] = 0
        stack += [(x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)]
    return out


def place64(grid, ox=4, oy=8):
    g = [[0] * 64 for _ in range(64)]
    for y, row in enumerate(grid):
        for x, v in enumerate(row):
            g[y + oy][x + ox] = v
    return g


def to_4bpp(g):
    """64×64 の色番号 → 4bpp タイル（横に 8 枚 × 縦 8 枚、1 枚 32 バイト、1 バイトに左のドットが下位 4 ビット）"""
    out = bytearray()
    for ty in range(8):
        for tx in range(8):
            for row in range(8):
                for col in range(0, 8, 2):
                    a = g[ty * 8 + row][tx * 8 + col]
                    b = g[ty * 8 + row][tx * 8 + col + 1]
                    out.append(a | b << 4)
    return bytes(out)


def palette_bytes(colors):
    pal = [rgb555((0, 0, 0))] + [rgb555(c) for c in colors] + [0] * 11
    return b''.join(v.to_bytes(2, 'little') for v in pal)


def preview(path, g, colors, bg=(200, 232, 248)):
    from PIL import Image
    img = Image.new('RGB', (64, 64))
    img.putdata([bg if v == 0 else tuple(colors[v - 1]) for row in g for v in row])
    img.resize((256, 256), Image.NEAREST).save(path)


def main():
    cfg = json.loads(CFG.read_text(encoding='utf-8')) if CFG.exists() else {}
    colors = cfg.get('classic_palette') or DEFAULT_PALETTE
    PAL.mkdir(parents=True, exist_ok=True)
    pal = palette_bytes(colors)
    for name in NAMES:
        data = (GFX / f'{name}.2bpp').read_bytes()
        g = place64(to_index_grid(gen1pic.to_pixels(7, data)))
        tiles = to_4bpp(g)
        assert len(tiles) == 2048
        (GFX / f'{name}.4bpp').write_bytes(tiles)
        (PAL / f'{name}.gbapal').write_bytes(pal)
        preview(GFX / f'{name}_gba.png', g, colors)
        clear = sum(row.count(0) for row in g)
        print(f'{name}: 4bpp {len(tiles)} バイト・パレット {len(pal)} バイト・透明 {clear} ドット')
    return 0


if __name__ == '__main__':
    sys.exit(main())
