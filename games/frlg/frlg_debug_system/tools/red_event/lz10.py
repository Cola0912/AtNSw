"""GBA BIOS の LZ77（SWI 0x11 LZ77UnCompWram）で展開できる形に、なるべく小さく縮める。

compress_bench.lz10 は前から順に「いちばん長い一致」を取る（貪欲）。ここでは後ろから動的計画法で、
全体のビット数が最小になる区切り方（文字 9 ビット・一致 17 ビット）を選ぶ。展開の手順は BIOS と同じなので、
compress_bench.lz10_check でそのまま確かめられる。
"""


def compress(data: bytes, vram_safe: bool = False) -> bytes:
    n = len(data)
    min_disp = 2 if vram_safe else 1
    # 各位置で、長さごとのいちばん近い一致（距離）を集める
    heads = {}
    cand = [None] * n
    for i in range(n):
        best = {}                                   # 長さ -> 距離（その長さで取れるもの）
        if i + 3 <= n:
            key = data[i:i + 3]
            maxlen = min(18, n - i)
            top = 0
            for j in reversed(heads.get(key, [])):
                disp = i - j
                if disp > 4096:
                    break
                if disp < min_disp:
                    continue
                m = 3
                while m < maxlen and data[j + m] == data[i + m]:
                    m += 1
                if m > top:
                    for L in range(max(3, top + 1), m + 1):
                        best[L] = disp
                    top = m
                    if m == maxlen:
                        break
            heads.setdefault(key, []).append(i)
        cand[i] = best
    # 後ろから: cost[i] = i 以降を表すのに要る最小のビット数
    INF = 1 << 60
    cost = [INF] * (n + 1)
    choice = [None] * n
    cost[n] = 0
    for i in range(n - 1, -1, -1):
        c = 9 + cost[i + 1]
        ch = None
        for L, disp in cand[i].items():
            v = 17 + cost[i + L]
            if v < c:
                c, ch = v, (L, disp)
        cost[i] = c
        choice[i] = ch
    out = bytearray([0x10, n & 0xFF, (n >> 8) & 0xFF, (n >> 16) & 0xFF])
    i = 0
    while i < n:
        flags_at = len(out)
        out.append(0)
        flags = 0
        for b in range(8):
            if i >= n:
                break
            ch = choice[i]
            if ch:
                L, disp = ch
                flags |= 0x80 >> b
                v = ((L - 3) << 12) | (disp - 1)
                out += bytes([v >> 8, v & 0xFF])
                i += L
            else:
                out.append(data[i])
                i += 1
        out[flags_at] = flags
    while len(out) % 4:
        out.append(0)
    return bytes(out)


def decompress(comp: bytes) -> bytes:
    size = comp[1] | comp[2] << 8 | comp[3] << 16
    out = bytearray()
    i = 4
    while len(out) < size:
        flags = comp[i]
        i += 1
        for b in range(8):
            if len(out) >= size:
                break
            if flags & (0x80 >> b):
                v = comp[i] << 8 | comp[i + 1]
                i += 2
                L, disp = (v >> 12) + 3, (v & 0xFFF) + 1
                for _ in range(L):
                    out.append(out[-disp])
            else:
                out.append(comp[i])
                i += 1
    return bytes(out)


def check_inplace(comp: bytes, room: int, src: int) -> bool:
    """縮めた物を 1 つの置き場（大きさ room）の src に置き、置き場の頭へ展開したとき、
    書く所が読む前の所を潰さずに元へ戻るか（BIOS と同じ順で 1 バイトずつまねる）。"""
    buf = bytearray(room)
    buf[src:src + len(comp)] = comp
    want = decompress(comp)
    size = len(want)
    i, w = src + 4, 0
    while w < size:
        flags = buf[i]
        i += 1
        for b in range(8):
            if w >= size:
                break
            if flags & (0x80 >> b):
                v = buf[i] << 8 | buf[i + 1]
                i += 2
                L, disp = (v >> 12) + 3, (v & 0xFFF) + 1
                for _ in range(L):
                    buf[w] = buf[w - disp]
                    w += 1
            else:
                buf[w] = buf[i]
                i += 1
                w += 1
            if w > i:
                return False
    return bytes(buf[:size]) == want
