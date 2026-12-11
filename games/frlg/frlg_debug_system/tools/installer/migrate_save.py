"""セーブの中身を新方式（多段ブート）へ移す道具（優先順位 6 の下ごしらえ）。

  python frlg_debug_system/tools/installer/migrate_save.py --dump          いまの中身を控える
  python frlg_debug_system/tools/installer/migrate_save.py --check         いま何が入っているか見る
  python frlg_debug_system/tools/installer/migrate_save.py --stage1        SB2+0xB20 に stage1 を置く
  python frlg_debug_system/tools/installer/migrate_save.py --resident      SB2+0xE74 を SB2 版に差し替える
  python frlg_debug_system/tools/installer/migrate_save.py --clear-ramscript  RamScript を 0 で埋める

どれも **RAM の中の SaveBlock** を書くだけ。ゲームがレポートを書くまでセーブには残らない。
0xF20 から先（暗号の鍵）には絶対に書かない。書く前に必ず控えを取る。
"""
import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
GAME = ROOT.parent
sys.path[:0] = [str(Path(__file__).parent), str(GAME / 'scripts'), str(GAME / 'src')]
import box_ace  # noqa: E402
import fastio  # noqa: E402
import install_resident as IR  # noqa: E402
import install_stage1 as S1  # noqa: E402
import open_v2  # noqa: E402
from dump_rom import fnv  # noqa: E402
from hexpad2_io import Hexpad2, Hexpad2Error  # noqa: E402

SB1PTR, SB2PTR = 0x03004238, 0x0300423C
OFF_DENSE, N_DENSE = 0xB20, 0x170          # 368: ここに stage1 を置く
OFF_GAP = 0xC90                            # 8 バイトの空き（管理情報）
OFF_FLAG3, N_FLAG3 = 0xC98, 0x180          # 384: 完成版エディタ（触らない）
OFF_L2, OFF_RES, OFF_KEY = 0xE18, 0xE74, 0xF20
RS_OFF, RS_LEN = 0x3624, 995               # RamScript の本体
OUT = GAME / 'data' / 'research' / 'save'


def connect(note):
    io = box_ace.Io(note=note)
    io.pad.d.press('B', 'MINUS', ms=1700, release_ms=200, wait=True); time.sleep(2.0)
    h = Hexpad2(io)
    try:
        h.read()
    except Hexpad2Error:
        h = open_v2.quick(io, at=1)
    return io, h


def blocks(h):
    sb1 = int.from_bytes(h.dump(SB1PTR, 4), 'little')
    sb2 = int.from_bytes(h.dump(SB2PTR, 4), 'little')
    if not (0x02000000 <= sb1 < 0x02040000 and 0x02000000 <= sb2 < 0x02040000):
        raise SystemExit(f'SaveBlock の番地が変（{sb1:08X} / {sb2:08X}）')
    return sb1, sb2


def main():
    ap = argparse.ArgumentParser()
    for f in ('dump', 'check', 'stage1', 'resident', 'clear-ramscript'):
        ap.add_argument('--' + f, action='store_true')
    a = ap.parse_args()
    io, h = connect('セーブの移行')
    try:
        sb1, sb2 = blocks(h)
        print(f'SB1 = {sb1:08X}  SB2 = {sb2:08X}', flush=True)
        if a.dump or a.stage1 or a.resident or a.__dict__['clear_ramscript']:
            OUT.mkdir(parents=True, exist_ok=True)
            stamp = time.strftime('%Y%m%d_%H%M%S')
            sb2b = h.dump(sb2 + OFF_DENSE, OFF_KEY - OFF_DENSE)
            rs = h.dump(sb1 + RS_OFF, RS_LEN)
            (OUT / f'migrate_sb2_{stamp}.bin').write_bytes(bytes(sb2b))
            (OUT / f'migrate_ramscript_{stamp}.bin').write_bytes(bytes(rs))
            (OUT / f'migrate_{stamp}.json').write_text(json.dumps({
                'sb1': sb1, 'sb2': sb2, 'sb2_from': OFF_DENSE, 'sb2_to': OFF_KEY,
                'sb2_hash': f'{fnv(bytes(sb2b)):08X}', 'ramscript_hash': f'{fnv(bytes(rs)):08X}',
                'when': stamp}, ensure_ascii=False, indent=1), encoding='utf-8')
            print(f'控えを取った: data/research/save/migrate_*_{stamp}（SB2 {len(sb2b)} / RamScript {len(rs)}）',
                  flush=True)
        if a.check:
            st1 = S1.build(tag='save')
            res2 = IR.build(sb2=True)
            for name, addr, n, want in (
                    ('旧 dense / stage1', sb2 + OFF_DENSE, N_DENSE, st1),
                    ('launcher2', sb2 + OFF_L2, OFF_RES - OFF_L2, None),
                    ('常駐コードの写し元', sb2 + OFF_RES, OFF_KEY - OFF_RES, res2),
                    ('RamScript', sb1 + RS_OFF, RS_LEN, None)):
                got = h.hash(addr, n if want is None else len(want))
                mark = ''
                if want is not None:
                    mark = ' ← 新方式が入っている' if got == fnv(want) else ''
                print(f'  {name:18s} {addr:08X} {n:4d} ハッシュ {got:08X}{mark}', flush=True)
        if a.stage1:
            st1 = S1.build(tag='save')
            if len(st1) > N_DENSE:
                raise SystemExit('stage1 が 368 バイトに入らない')
            fastio.ensure(h)
            print(f'stage1 {len(st1)} バイトを SB2+{OFF_DENSE:03X} に書く', flush=True)
            fastio.send(io, h, sb2 + OFF_DENSE, st1)
            got = h.hash(sb2 + OFF_DENSE, len(st1))
            print('ハッシュ', '一致' if got == fnv(st1) else f'不一致 {got:08X}', flush=True)
        if a.resident:
            res2 = IR.build(sb2=True)
            if len(res2) != OFF_KEY - OFF_RES:
                raise SystemExit(f'常駐コードの大きさが {len(res2)}（{OFF_KEY - OFF_RES} のはず）')
            fastio.ensure(h)
            print(f'常駐コード（SB2 版）{len(res2)} バイトを SB2+{OFF_RES:03X} に書く', flush=True)
            fastio.send(io, h, sb2 + OFF_RES, res2)
            got = h.hash(sb2 + OFF_RES, len(res2))
            print('ハッシュ', '一致' if got == fnv(res2) else f'不一致 {got:08X}', flush=True)
        if a.__dict__['clear_ramscript']:
            raise SystemExit('まだ使わない: 新方式が実機で通ってから（docs/bootloader.md の宿題）')
        h.exit()
    finally:
        io.close()


if __name__ == '__main__':
    main()
