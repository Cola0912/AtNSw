import re, sys
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / 'tools' / 'payload_builder'))
import ramscript as rs

POKEFIRERED = HERE.parents[1] / 'sources' / 'pokefirered'


def test_table_matches_pokefirered():
    src = (POKEFIRERED / 'src' / 'util.c').read_text(encoding='utf-8')
    body = src[src.index('gCrc16Table[] ='):]
    body = body[:body.index('};')]
    vals = [int(x, 16) for x in re.findall(r'0x([0-9A-Fa-f]{4})', body)]
    assert vals == rs.CRC_TABLE


def test_gist_example_checksum_shape():
    # Theocatic の gist の先頭 2 語（英語版）: checksum 0x1EBB, magic 0x33 / mapGroup 0x11 / mapNum 0x00 / objectId 0x01
    # 中身（script）が全部分からないので CRC の値までは照合できない。形だけ確かめる
    blob = rs.build(b'\x23\xf0\x06\x03\x02\x05\x38\x9a\x03\x02\x02', 0x11, 0x00, 0x01)
    p = rs.parse(blob)
    assert p['magic_ok'] and p['checksum_ok'] and p['mapGroup'] == 0x11 and p['objectId'] == 1


def test_corrupt_detected():
    blob = bytearray(rs.build(rs.end(), 1, 2, 3))
    blob[10] ^= 1
    assert not rs.parse(bytes(blob))['checksum_ok']


def test_too_long():
    try:
        rs.build(bytes(996), 0, 0, 0)
    except ValueError:
        return
    raise AssertionError
