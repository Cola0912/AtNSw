"""RamScript（セーブデータ 1 に保存される、NPC に話しかけたとき走るスクリプト）を組み立てる。

根拠: pokefirered include/global.h の struct RamScript / RamScriptData、src/script.c（GetRamScript・CalculateRamScriptChecksum）、
src/util.c（CalcCRC16WithTable）。英語版の構造。日本語 Switch 版で同じかは実機で確かめるまで未確定（profiles の status を見る）。

  struct RamScript { u32 checksum; struct RamScriptData data; }
  struct RamScriptData { u8 magic(=51); u8 mapGroup; u8 mapNum; u8 objectId; u8 script[995]; }
  checksum = CalcCRC16WithTable(&data, 999)（上位 16 ビットは 0）
GetRamScript は、magic・マップ（gSaveBlock1->location）・話しかけた相手の番号・CRC がすべて合うときだけ data.script を返す。
CRC が合わなければ RamScript を全部 0 にして本来のスクリプトを使う（= 壊れたデータは安全側に倒れる）。
"""
import struct

MAGIC = 51
SCRIPT_LEN = 995
DATA_LEN = 4 + SCRIPT_LEN          # 999
TOTAL_LEN = 4 + DATA_LEN           # 1003（構造体の大きさは 4 の倍数に揃わない。後ろの詰め物は扱わない）


def _table():
    t = []
    for i in range(256):
        c = i
        for _ in range(8):
            c = (c >> 1) ^ 0x8408 if c & 1 else c >> 1
        t.append(c)
    return t


CRC_TABLE = _table()


def crc16(data: bytes) -> int:
    """pokefirered CalcCRC16WithTable と同じ計算（初期値 0x1121、最後に反転）"""
    crc = 0x1121
    for b in data:
        hi = crc >> 8
        crc ^= b
        crc = hi ^ CRC_TABLE[crc & 0xFF]
    return (~crc) & 0xFFFF


def build(script: bytes, map_group: int, map_num: int, object_id: int) -> bytes:
    if len(script) > SCRIPT_LEN:
        raise ValueError(f'スクリプトが長すぎる: {len(script)} > {SCRIPT_LEN}')
    data = bytes([MAGIC, map_group, map_num, object_id]) + script + bytes(SCRIPT_LEN - len(script))
    return struct.pack('<I', crc16(data)) + data


def parse(blob: bytes) -> dict:
    """読み取った RamScript を調べる（実機から読んだバイト列の確認用）"""
    if len(blob) < TOTAL_LEN:
        raise ValueError('短すぎる')
    chk = struct.unpack_from('<I', blob)[0]
    data = blob[4:4 + DATA_LEN]
    return {'checksum': chk, 'checksum_ok': chk == crc16(data), 'magic_ok': data[0] == MAGIC,
            'mapGroup': data[1], 'mapNum': data[2], 'objectId': data[3], 'script': data[4:]}


# スクリプト命令（pokefirered data/script_cmd_table.inc の番号。英語版と日本語版で同じ表と考えられるが未確認）
def end():
    return bytes([0x02])


def callnative(addr: int):
    return bytes([0x23]) + struct.pack('<I', addr)


def goto(addr: int):
    return bytes([0x05]) + struct.pack('<I', addr)


def release():
    return bytes([0x6C])
