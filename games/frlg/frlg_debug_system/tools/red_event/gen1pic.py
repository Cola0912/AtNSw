"""初代（赤・緑）の圧縮された絵（.pic）をほどく。

pokegreen の tools/pkmncompress.c（-u でほどく）と同じ手順を Python に移したもの。
出力は 2bpp のタイル（幅 × 幅、横に並ぶ順）。1 ドットは 0〜3（0 が白、3 が黒）。
"""


class _Bits:
    def __init__(self, data, start=0):
        self.d, self.byte, self.bit = data, start, 7

    def bit1(self):
        if self.bit == -1:
            self.byte += 1
            self.bit = 7
        v = (self.d[self.byte] >> self.bit) & 1
        self.bit -= 1
        return v

    def int_(self, n):
        v = 0
        for _ in range(n):
            v = (v << 1) | self.bit1()
        return v

    def used(self, start):
        return self.byte - start + 1


_TABLE = [(2 << i) - 1 for i in range(16)]
_CODES = [
    [0x0, 0x1, 0x3, 0x2, 0x7, 0x6, 0x4, 0x5, 0xF, 0xE, 0xC, 0xD, 0x8, 0x9, 0xB, 0xA],
    [0xF, 0xE, 0xC, 0xD, 0x8, 0x9, 0xB, 0xA, 0x0, 0x1, 0x3, 0x2, 0x7, 0x6, 0x4, 0x5],
]


class BadPic(Exception):
    pass


def _fill_plane(bs, width):
    mode = bs.bit1()
    size = width * width * 0x20
    plane = []
    while len(plane) < size:
        if mode:
            while len(plane) < size:
                g = bs.int_(2)
                if not g:
                    break
                plane.append(g)
        else:
            w = 0
            while bs.bit1():
                w += 1
                if w >= 16:
                    raise BadPic('長さの印が長すぎる')
            n = _TABLE[w] + bs.int_(w + 1)
            take = min(n, size - len(plane))
            plane.extend([0] * take)
        mode ^= 1
    ram = []
    for y in range(width):
        for x in range(width * 8):
            for i in range(4):
                ram.append(plane[(y * 4 + i) * width * 8 + x])
    return bytearray((ram[i] << 6) | (ram[i + 1] << 4) | (ram[i + 2] << 2) | ram[i + 3] for i in range(0, size, 4))


def _uncompress_plane(plane, width):
    for x in range(width * 8):
        bit = 0
        for y in range(width):
            i = y * width * 8 + x
            hi = _CODES[bit][(plane[i] >> 4) & 0xF]
            bit = hi & 1
            lo = _CODES[bit][plane[i] & 0xF]
            bit = lo & 1
            plane[i] = (hi << 4) | lo


def _transpose_tiles(data, width):
    size = width * width
    for i in range(size):
        j = (i * width + i // width) % size
        if i < j:
            p, q = data[i * 16:(i + 1) * 16], data[j * 16:(j + 1) * 16]
            data[i * 16:(i + 1) * 16], data[j * 16:(j + 1) * 16] = q, p


def uncompress(data, start=0):
    """→ (幅のタイル数, 2bpp のバイト列, 読んだバイト数)"""
    bs = _Bits(data, start)
    width = bs.int_(4)
    if bs.int_(4) != width or not 1 <= width <= 15:
        raise BadPic('正方形でない')
    size = width * width * 8
    rams = [None, None]
    order = bs.bit1()
    rams[order] = _fill_plane(bs, width)
    mode = bs.bit1()
    if mode:
        mode += bs.bit1()
    rams[order ^ 1] = _fill_plane(bs, width)
    _uncompress_plane(rams[order], width)
    if mode != 1:
        _uncompress_plane(rams[order ^ 1], width)
    if mode:
        for i in range(size):
            rams[order ^ 1][i] ^= rams[order][i]
    out = bytearray(size * 2)
    for i in range(size):
        out[i * 2] = rams[0][i]
        out[i * 2 + 1] = rams[1][i]
    _transpose_tiles(out, width)
    return width, bytes(out), bs.used(start)


def to_pixels(width, tiles2bpp):
    """2bpp タイル → 行ごとのドット（0〜3）の並び（幅×8 ドット四方）"""
    n = width * 8
    px = [[0] * n for _ in range(n)]
    for t in range(width * width):
        tx, ty = t % width, t // width
        for row in range(8):
            lo, hi = tiles2bpp[t * 16 + row * 2], tiles2bpp[t * 16 + row * 2 + 1]
            for col in range(8):
                bit = 7 - col
                px[ty * 8 + row][tx * 8 + col] = ((lo >> bit) & 1) | (((hi >> bit) & 1) << 1)
    return px
