"""GBA の BIOS が展開できる形（LZ77、SWI 0x11/0x12）に縮める。

見出し 4 バイト: 0x10 | ほどいた後の大きさ << 8
そのあと「しるし 1 バイト＋ 8 個ぶん」の繰り返し。しるしの上位ビットから順に
  0 … そのまま 1 バイト
  1 … 2 バイト（長さ-3 を上位 4 ビット、距離-1 を下位 12 ビット）
"""
import struct

MIN_MATCH, MAX_MATCH, WINDOW = 3, 18, 4096


def compress(data):
    out = bytearray(struct.pack('<I', 0x10 | (len(data) << 8)))
    i = 0
    while i < len(data):
        flags_at = len(out)
        out.append(0)
        flags = 0
        for bit in range(8):
            if i >= len(data):
                break
            best_len, best_dist = 0, 0
            start = max(0, i - WINDOW)
            # 近い方から探す（距離が短いほど見つけやすい）
            for dist in range(1, i - start + 1):
                j = i - dist
                n = 0
                while n < MAX_MATCH and i + n < len(data) and data[j + n] == data[i + n]:
                    n += 1
                if n > best_len:
                    best_len, best_dist = n, dist
                    if n == MAX_MATCH:
                        break
            if best_len >= MIN_MATCH:
                flags |= 0x80 >> bit
                v = ((best_len - 3) << 12) | (best_dist - 1)
                out += bytes([v >> 8, v & 0xFF])
                i += best_len
            else:
                out.append(data[i])
                i += 1
        out[flags_at] = flags
    while len(out) % 4:
        out.append(0)
    return bytes(out)


def decompress(buf):
    """確かめ用（BIOS と同じ動き）"""
    head = struct.unpack_from('<I', buf, 0)[0]
    if head & 0xFF != 0x10:
        raise ValueError('LZ77 ではない')
    size = head >> 8
    out = bytearray()
    i = 4
    while len(out) < size:
        flags = buf[i]; i += 1
        for bit in range(8):
            if len(out) >= size:
                break
            if flags & (0x80 >> bit):
                v = (buf[i] << 8) | buf[i + 1]; i += 2
                n, dist = (v >> 12) + 3, (v & 0xFFF) + 1
                for _ in range(n):
                    out.append(out[-dist])
            else:
                out.append(buf[i]); i += 1
    return bytes(out[:size])
