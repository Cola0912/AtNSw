"""セーブファイル（128 KiB のフラッシュ）を読み解く。

1 区画 4096 バイト、末尾 0xFF4 に見出し（u16 番号・u16 検査値・u32 合図 0x08012025・u32 通し番号）。
区画 0〜13 が 1 組で、新しい方の組を使う。番号 0 = SaveBlock2、1〜4 = SaveBlock1、5〜13 = ボックス。
"""
import struct

SECTOR, DATA, FOOTER = 4096, 3968, 0xFF4
SIGNATURE = 0x08012025


def sectors(buf):
    out = []
    for i in range(len(buf) // SECTOR):
        o = i * SECTOR
        sid, chk, sig, cnt = struct.unpack_from('<HHII', buf, o + FOOTER)
        if sig == SIGNATURE:
            out.append({'slot': i, 'id': sid, 'checksum': chk, 'counter': cnt,
                        'data': buf[o:o + DATA]})
    return out


def latest(buf):
    """新しい方の組の区画を番号順に並べて返す"""
    ss = sectors(buf)
    if not ss:
        return []
    best = max(s['counter'] for s in ss)
    group = [s for s in ss if s['counter'] == best]
    return sorted(group, key=lambda s: s['id'])


def save_block1(buf):
    return b''.join(s['data'] for s in latest(buf) if 1 <= s['id'] <= 4)


def save_block2(buf):
    return b''.join(s['data'] for s in latest(buf) if s['id'] == 0)


def storage(buf):
    return b''.join(s['data'] for s in latest(buf) if 5 <= s['id'] <= 13)
