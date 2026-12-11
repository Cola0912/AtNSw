import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / 'tools' / 'installer'))
import ramscript as rs  # noqa: E402

POKEFIRERED = HERE.parents[1] / 'sources' / 'pokefirered'


def test_table_matches_pokefirered():
    src = (POKEFIRERED / 'src' / 'util.c').read_text(encoding='utf-8')
    body = src[src.index('gCrc16Table[] ='):]
    body = body[:body.index('};')]
    vals = [int(x, 16) for x in re.findall(r'0x([0-9A-Fa-f]{4})', body)]
    assert vals == rs.table()


def test_block_shape():
    blk = rs.build(rs.callasm(0x0203A701) + rs.END, 3, 7, 1)
    assert len(blk) == 1004
    assert blk[4:8] == bytes([0x33, 3, 7, 1])
    assert blk[8:14] == bytes([0x23, 0x01, 0xA7, 0x03, 0x02, 0x02])


def test_checksum_covers_1000_bytes():
    """ROM（0x0806CD58）は 0xFA<<2 = 1000 バイトを数える。
    pokefirered の sizeof(struct RamScriptData) = 999 とは 1 バイト違う。"""
    blk = rs.build(rs.END, 1, 2, 3)
    assert int.from_bytes(blk[:4], 'little') == rs.crc16(blk[4:1004])
    assert rs.crc16(blk[4:1004]) != rs.crc16(blk[4:1003])


def test_too_long():
    try:
        rs.build(bytes(996), 1, 2, 3)
    except ValueError:
        return
    raise AssertionError('長すぎるスクリプトが通った')
