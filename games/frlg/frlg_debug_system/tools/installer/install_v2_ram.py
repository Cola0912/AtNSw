"""v1（hexpad）が開いている状態から、飛び台を SB2+0xC78 に、v2 を SB1+0x3624 に書く（RAM だけ。セーブしない）。
書く前に全部 0 であることを確かめ、書いた後に全体を読み直す。"""
import sys, time
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE)); sys.path.insert(0, str(HERE.parents[2] / 'scripts')); sys.path.insert(0, str(HERE.parents[2] / 'src'))
import box_ace  # noqa: E402
import hexpad_io  # noqa: E402

BUILD = HERE.parents[1] / 'build'
LOG = HERE.parents[2] / 'logs' / 'frlg_debug_system' / 'hexpad_install.txt'


def main():
    launcher = (BUILD / 'launcher.bin').read_bytes()
    v2 = (BUILD / 'hexpad2_switch_jp_fr.bin').read_bytes()
    log = open(LOG, 'a', encoding='utf-8')
    io = box_ace.Io(); h = hexpad_io.FastWriter(io, log=log)
    try:
        p = h.dump(0x03004238, 8); sb1 = int.from_bytes(p[:4], 'little'); sb2 = int.from_bytes(p[4:], 'little')
        print(f'v2 を RAM に: SB1 {sb1:08X} SB2 {sb2:08X}', file=log, flush=True)
        what = sys.argv[1] if len(sys.argv) > 1 else 'all'
        if what in ('all', 'launcher'):
            cur = h.dump(sb2 + 0xC78, 32)
            old28 = bytes.fromhex('054800 68d9218901 4018417 8b52901d1 01300047 00207047 38420003'.replace(' ', ''))
            if cur not in (bytes(32), old28 + bytes(4)): raise SystemExit(f'飛び台の場所が予定と違う {cur.hex()}')
            n = h.write_fast(sb2 + 0xC78, launcher, old=cur)
            print('飛び台を書いた（直した数', n, '）', flush=True)
        if what in ('all', 'v2'):
            start = int(sys.argv[2], 0) if len(sys.argv) > 2 else 0
            if start == 0 and h.dump(sb1 + 0x3624, len(v2)) != bytes(len(v2)): raise SystemExit('v2 の場所が 0 ではない')
            n = h.write_fast(sb1 + 0x3624 + start, v2[start:],
                             progress=lambda i: print(f'書いた {start + i} / {len(v2)}', flush=True))
            print('v2 を書いた（直した数', n, '）', flush=True)
            got = h.dump(sb1 + 0x3624, len(v2))
            print('v2 全体の読み直し', '一致' if got == v2 else '不一致', flush=True)
            print('v2 全体の読み直し', '一致' if got == v2 else '不一致', file=log, flush=True)
    finally:
        io.close()


if __name__ == '__main__':
    main()
