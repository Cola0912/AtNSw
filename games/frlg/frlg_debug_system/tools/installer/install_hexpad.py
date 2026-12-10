"""hexpad を、flag3 の完成版エディタで実機の SB2+0xB20（前半）と SB2+0xE18（後半）に書く。セーブはしない。
完成版エディタが開いている状態から使う。書く前に SB2 のポインタを読み、書く場所が全部 0 であることを確かめる。"""
import sys
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE)); sys.path.insert(0, str(HERE.parents[2] / 'scripts')); sys.path.insert(0, str(HERE.parents[2] / 'src'))
import box_ace  # noqa: E402
import full_editor  # noqa: E402

BIN = HERE.parents[1] / 'build' / 'hexpad_switch_jp_fr.bin'
OFF_A, OFF_B, LEN_A_MAX = 0xB20, 0xE18, 0x178


def pieces():
    b = BIN.read_bytes()
    a = b[:0x2F8].rstrip(b'\x00'); bb = b[0x2F8:]
    a = a + bytes((-len(a)) % 2)   # 字の切れ目を偶数に
    return a, bb


def main():
    a, bb = pieces()
    io = box_ace.Io(); w = full_editor.Writer(io)
    log = open(full_editor.LOG.parent / 'hexpad_install.txt', 'a', encoding='utf-8')
    try:
        sb2 = w.u32(0x0300423C)
        print(f'SB2 {sb2:08X} 前半 {len(a)} 後半 {len(bb)} バイト', file=log, flush=True)
        if not (0x02000000 <= sb2 < 0x02040000): raise SystemExit('SB2 のポインタがおかしい')
        if w.dump(0x0300423C, 4) != sb2.to_bytes(4, 'little'): raise SystemExit('読み直しが合わない')
        start = int(sys.argv[1], 0) if len(sys.argv) > 1 else 0     # 途中から（前半の何バイト目から。前半を超えたら後半）
        if start < len(a):
            w.write(sb2 + OFF_A + start, a[start:], log=log)
            w.write(sb2 + OFF_B, bb, log=log)
        else:
            w.write(sb2 + OFF_B + start - len(a), bb[start - len(a):], log=log)
        ga = w.dump(sb2 + OFF_A, len(a)); gb = w.dump(sb2 + OFF_B, len(bb))
        ok = ga == a and gb == bb
        print('全体の読み直し', '一致' if ok else '不一致', file=log, flush=True)
        print('書けた' if ok else '読み直しが合わない')
    finally:
        io.close()


if __name__ == '__main__':
    main()
