"""RamScript（SB1+0x361C〜0x3A06、1004 バイト）を組み立てる・入れる道具。

ROM から読み取った作り（switch_jp_fr）:
  SB1+0x361C  検査値（CRC16 を 32 ビットに広げたもの）
  SB1+0x3620  目印 0x33
  SB1+0x3621  マップ組（SB1+4 と一致すること）
  SB1+0x3622  マップ番号（SB1+5 と一致すること）
  SB1+0x3623  話しかけた NPC の番号（local id）と一致すること
  SB1+0x3624  スクリプト本体（最大 995 バイト）
  GetRamScript  0x0806CE34／検査値 0x0806CD58（CRC16: 初期値 0x1121、多項式 0x8408、最後に反転）
  CalcCRC16WithTable 0x08047FD8、表 0x08214820（多項式から作った表と一致を確認済み）

スクリプトの命令（ROM の命令表 0x081662A0 から確かめた）:
  0x02 end / 0x03 return / 0x23 callasm（32 ビットの番地を読んで呼ぶ。Thumb は +1）
"""
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
GAME = ROOT.parent
sys.path[:0] = [str(Path(__file__).parent), str(GAME / 'scripts'), str(GAME / 'src')]

SB1PTR = 0x03004238
OFF_SUM, OFF_HDR, OFF_SCRIPT = 0x361C, 0x3620, 0x3624
MAX_SCRIPT = 995
BLOCK = 1000                      # 検査値の対象は 0x3620 から 1000 バイト
LAST = GAME / "data" / "research" / "save" / "ramscript_last.bin"

_TBL = None


def table():
    global _TBL
    if _TBL is None:
        t = []
        for i in range(256):
            c = i
            for _ in range(8):
                c = (c >> 1) ^ (0x8408 if c & 1 else 0)
            t.append(c)
        _TBL = t
    return _TBL


def crc16(data):
    """ゲームと同じ CRC16（0x0806CD58 → 0x08047FD8）"""
    t = table()
    crc = 0x1121
    for b in data:
        crc = t[(crc ^ b) & 0xFF] ^ (crc >> 8)
    return (~crc) & 0xFFFF


LOADWORD, CALLSTD = 0x0F, 0x09
MSGBOX_NPC, MSGBOX_SIGN, MSGBOX_DEFAULT, MSGBOX_YESNO = 2, 3, 4, 5
STD_SCRIPTS = 0x08166D34          # 標準スクリプト表（10 個）


def msgbox(text_addr, kind=MSGBOX_DEFAULT):
    """loadword 0, text ＋ callstd（文章を出して、ボタン待ち）"""
    return bytes([LOADWORD, 0]) + struct.pack('<I', text_addr) + bytes([CALLSTD, kind])


def talk(sb1, text=None, asm=None, kind=MSGBOX_DEFAULT):
    """話しかけたときのスクリプトを組む。文章は本体のうしろに置く。

    sb1  … gSaveBlock1Ptr の中身（文章の番地を決めるのに要る）
    text … 日本語の文字列（改行は 
、ページ送りは ）
    asm  … 呼びたいコードの番地（Thumb は +1 を付けて渡す）。並びで渡せば順に呼ぶ
    """
    import gametext
    asms = [] if asm is None else ([asm] if isinstance(asm, int) else list(asm))
    n = (8 if text is not None else 0) + 5 * len(asms) + 1
    out = b''
    if text is not None:
        out += msgbox(sb1 + OFF_SCRIPT + n, kind)
    for one in asms:
        out += callasm(one)
    out += END
    assert len(out) == n, (len(out), n)
    if text is not None:
        out += gametext.encode(text)
    return out


def callasm(addr):
    """callasm 命令（Thumb の番地には +1 を付けて渡すこと）"""
    return bytes([0x23]) + struct.pack('<I', addr)


END = bytes([0x02])


def build(script, map_group, map_num, object_id):
    """検査値つきの 1004 バイト（0x361C から）を返す"""
    script = bytes(script)
    if len(script) > MAX_SCRIPT:
        raise ValueError(f'スクリプトが {len(script)} バイト（上限 {MAX_SCRIPT}）')
    body = bytes([0x33, map_group & 0xFF, map_num & 0xFF, object_id & 0xFF]) + script
    body += bytes(BLOCK - len(body))
    return struct.pack('<I', crc16(body)) + body


def read_location(h):
    """いまのマップ組・マップ番号（SB1+4, +5）"""
    sb1 = int.from_bytes(h.dump(SB1PTR, 4), 'little')
    b = bytes(h.dump(sb1 + 4, 2))
    return sb1, b[0], b[1]


def install(io, h, script, object_id, log=print):
    """いまのマップの NPC <object_id> に script を結びつける（RAM のみ。レポートで残る）

    1004 バイトのほとんどは 0 のままなので、違う所だけ書く（33 秒 → 数秒）。
    """
    import fastio
    from dump_rom import fnv
    sb1, mg, mn = read_location(h)
    blk = build(script, mg, mn, object_id)
    head = 8 + len(script)
    log(f'SB1 {sb1:08X}／マップ {mg}-{mn}／NPC {object_id}')
    tail_n = len(blk) - head
    tail_zero = h.hash(sb1 + OFF_SUM + head, tail_n) == fnv(bytes(tail_n))
    last = LAST.read_bytes() if LAST.exists() else None
    if last is not None and len(last) == len(blk) and h.hash(sb1 + OFF_SUM, len(blk)) == fnv(last):
        log('  前に書いた物がそのまま残っている → 違う所だけ書く')
        ok = fastio.send_sparse(io, h, sb1 + OFF_SUM, blk, last, log=log)
    elif tail_zero:
        old = bytes(h.dump(sb1 + OFF_SUM, head))
        ok = fastio.send_sparse(io, h, sb1 + OFF_SUM, blk[:head], old, log=log)
        ok = ok and h.hash(sb1 + OFF_SUM, len(blk)) == fnv(blk)
    else:
        log('  うしろが 0 ではないので全部書く')
        fastio.ensure(h)
        fastio.send(io, h, sb1 + OFF_SUM, blk, log=log)
        ok = h.hash(sb1 + OFF_SUM, len(blk)) == fnv(blk)
    log('  ハッシュ:' + ('一致' if ok else '不一致'))
    if ok:
        LAST.parent.mkdir(parents=True, exist_ok=True)
        LAST.write_bytes(blk)           # 次に書くとき「違う所だけ」で済ませるための控え
    return ok, blk
