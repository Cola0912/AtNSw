"""launcher2（常駐を入れてから v2 を開く飛び台）と常駐コードの写し元を、実機の SaveBlock2 に書く。

  python frlg_debug_system/tools/installer/install_launcher2.py [--dump-only]

v2 が開いている状態で動かす。書くのは RAM の中の SaveBlock2 だけで、
**ゲームでレポートを書くまでセーブには残らない**（リセットすれば元に戻る）。

  SB2+0xE18〜0xE73  launcher2 本体（92 バイト。今までの 32 バイトの飛び台を置き換える）
  SB2+0xE74〜0xF1F  常駐コードの写し元（172 バイト。今までは hexpad v1 の後半の残り）
  SB2+0xF20 は暗号の鍵。ここから先は絶対に書かない。
"""
import argparse
import json
import sys
import time
from pathlib import Path

GAME = Path(__file__).resolve().parents[3]
ROOT = GAME / 'frlg_debug_system'
sys.path.insert(0, str(GAME / 'scripts')); sys.path.insert(0, str(GAME / 'src'))
sys.path.insert(0, str(Path(__file__).parent)); sys.path.insert(0, str(ROOT / 'tests' / 'harness'))
import box_ace  # noqa: E402
import hexpad2_io  # noqa: E402
import install_resident  # noqa: E402
import run_harness6  # noqa: E402
from dump_rom import fnv  # noqa: E402

OFF_L, OFF_PAY, OFF_KEY = 0xE18, 0xE74, 0xF20
V2_OFF = 0x3624


def build(payload_len):
    p = json.load(open(ROOT / 'profiles/switch_jp_fr/profile.json', encoding='utf-8'))
    syms = {'SB1PTR': int(p['pointers']['gSaveBlock1Ptr']['addr'], 16),
            'SB2PTR': int(p['pointers']['gSaveBlock2Ptr']['addr'], 16),
            'V2_OFF': V2_OFF, 'VBLANK_SLOT': install_resident.VBLANK_SLOT,
            'ORIG_VBLANK': install_resident.ORIG_VBLANK, 'RES_BASE': install_resident.BASE,
            'RES_LEN': payload_len, 'PAY_OFF': OFF_PAY}
    return run_harness6.build_launcher(syms, 0x02024000 + OFF_L, 'device').read_bytes()


def write_checked(h, addr, data, label):
    old = h.dump(addr, len(data))
    if old != data:
        for _ in range(3):
            try:
                h.write(addr, data, old=old); break
            except hexpad2_io.Hexpad2Error as e:
                print('やり直し:', e); time.sleep(1); h.read(); old = h.dump(addr, len(data))
                if old == data: break
    got = h.hash(addr, len(data))
    print(f'{label} {addr:08X} {len(data)} バイト  実機 {got:08X}', '一致' if got == fnv(data) else '不一致')
    return got == fnv(data)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--dump-only', action='store_true', help='いまの中身を記録するだけ')
    a = ap.parse_args()
    out = GAME / 'logs/frlg_debug_system'
    out.mkdir(parents=True, exist_ok=True)
    log = open(out / 'hexpad_install.txt', 'a', encoding='utf-8')
    print(time.strftime('%F %T'), 'install_launcher2', file=log, flush=True)
    io = box_ace.Io()
    try:
        h = hexpad2_io.Hexpad2(io, log=log)
        h.read()
        sb2 = int.from_bytes(h.dump(0x0300423C, 4), 'little')
        if not (0x02000000 <= sb2 < 0x02040000): raise SystemExit(f'SB2 のポインタがおかしい {sb2:08X}')
        print(f'SB2 = {sb2:08X}')
        before = h.dump(sb2 + OFF_L, OFF_KEY - OFF_L)
        f = out / f'sb2_E18_F1F_{time.strftime("%Y%m%d_%H%M%S")}.bin'
        f.write_bytes(before)
        print(f'いまの SB2+0xE18〜0xF1F（{len(before)} バイト、ハッシュ {fnv(before):08X}）を {f.name} に保存')
        if a.dump_only: return

        payload = install_resident.build()
        code = build(len(payload))
        print(f'launcher2 {len(code)} バイト、常駐 {len(payload)} バイト')
        if OFF_L + len(code) > OFF_PAY: raise SystemExit('launcher2 が写し元の場所に食い込む')
        if OFF_PAY + len(payload) > OFF_KEY: raise SystemExit('写し元が暗号の鍵に食い込む')
        okc = write_checked(h, sb2 + OFF_L, code, 'launcher2')
        okp = write_checked(h, sb2 + OFF_PAY, payload, '常駐の写し元')
        print('書けた。まだセーブには残っていない' if okc and okp else 'ハッシュが合わない')
    finally:
        io.close()


if __name__ == '__main__':
    main()
