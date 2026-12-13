"""初代レッド戦を実機に入れる・外す。

  python frlg_debug_system/tools/red_event/install_red.py --dry          # 組み立てて大きさを見るだけ（実機に触らない）
  python frlg_debug_system/tools/red_event/install_red.py [--obj N]      # いまのマップの NPC N をレッドにする
  python frlg_debug_system/tools/red_event/install_red.py --report       # 入れたあとレポートを書く（RamScript・手持ちを残す）
  python frlg_debug_system/tools/red_event/install_red.py --uninstall   # 外す（RamScript・手持ち・区画 30・31 を消す）

**パソコンの前で、フィールドに立った状態で動かす**（v2 を開くのに ACE を使うことがある）。
先に `tools/installer/dump_save2.py` でセーブを控えておくこと。

書くもの:
  1. フラッシュの区画 30・31（各 4096 バイト）: 見出し・戦闘中の常駐コード・初代の絵（pack_flash.py）。
     gDecompressionBuffer（0x0201C000）に送ってハッシュを確かめてから、ゲームの ProgramFlashSectorAndVerify で書く。
     **区画はレポートと関係なく、書いた瞬間に残る。** 書いたあと、フラッシュをそのまま読んだハッシュで確かめる。
  2. SB2+0x160: レッドの手持ち 600 バイト（RAM。レポートで残る）
  3. SB1+0x361C: RamScript（RAM。レポートで残る）
区画の中身がすでに同じなら書かない。
"""
import argparse
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
SYS = HERE.parents[1]
GAME = SYS.parent
sys.path[:0] = [str(HERE), str(SYS / 'tools' / 'installer'), str(GAME / 'scripts'), str(GAME / 'src')]
import module_builder as MB  # noqa: E402
import ramscript as RS  # noqa: E402
from dump_rom import fnv  # noqa: E402

READ_FLASH = 0x081C6071
PROGRAM = 0x081C626D
STAGE = 0x0201C000          # gDecompressionBuffer（4096 バイトの仮置き場。ハッシュで確かめてから使う）
SCRATCH = 0x0201D800        # バンク切り替えのために ReadFlash に 4 バイト読ませる所
FLASH = 0x0E000000
SB2PTR = 0x0300423C


def bank(h, n):
    """フラッシュのバンクを n にする（ゲームの ReadFlash に 4 バイト読ませる。区画 16 以上はバンク 1）"""
    h.call(READ_FLASH, 16 if n else 0, 0, SCRATCH, 4)


def sector_hash(h, sec):
    bank(h, 1)
    v = h.hash(FLASH + (sec - 16) * 4096, 4096)
    bank(h, 0)
    return v


def write_sector(io, h, sec, data, log=print):
    import fastio
    if sector_hash(h, sec) == fnv(data):
        log(f'区画 {sec}: もう同じ中身（書かない）')
        return True
    for attempt in range(3):
        fastio.send(io, h, STAGE, data, log=log)
        if h.hash(STAGE, 4096) != fnv(data):
            log('  仮置き場が途中で変わった。送り直す')
            continue
        r = h.call(PROGRAM, sec, STAGE)
        ok = sector_hash(h, sec) == fnv(data)
        log(f'区画 {sec}: ProgramFlashSectorAndVerify → {r}、読み直し {"一致" if ok else "不一致"}')
        if r == 0 and ok:
            return True
    return False


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--obj', type=int, help='レッドにする NPC の番号（省くといちばん近い人）')
    ap.add_argument('--dry', action='store_true')
    ap.add_argument('--report', action='store_true', help='入れたあとレポートを書く')
    ap.add_argument('--uninstall', action='store_true')
    a = ap.parse_args()

    script, party, info = MB.build()
    err = MB.check_sled(script, info)
    img, finfo = MB.build_flash()
    print(f'RamScript {len(script)} バイト・手持ち {len(party)} バイト・区画 {finfo["end"]}／8192（常駐 {finfo["hook"]}）・'
          f'滑り台 {err or "合格"}', flush=True)
    if err:
        return 1
    if a.dry:
        return 0

    import box_ace
    import boot
    import fastio
    import objects as OBJ
    io = box_ace.Io(note='初代レッド戦を外す' if a.uninstall else '初代レッド戦を入れる')
    try:
        h = boot.open_v2_module(io)
        fastio.ensure(h)
        sb2 = int.from_bytes(bytes(h.dump(SB2PTR, 4)), 'little')
        if a.uninstall:
            sb1 = int.from_bytes(bytes(h.dump(RS.SB1PTR, 4)), 'little')
            fastio.send(io, h, sb1 + RS.OFF_SUM, bytes(8))
            fastio.send(io, h, sb2 + 0x160, bytes(len(party)))
            ok = all(write_sector(io, h, s, b'\xff' * 4096) for s in (30, 31))
            print('外した' if ok else '区画を消せなかった', flush=True)
        else:
            objs = OBJ.read_all(h)
            OBJ.show(objs)
            me = OBJ.player(objs)
            cands = [o for o in OBJ.npcs(objs) if a.obj is None or o['id'] == a.obj]
            if not cands:
                print('NPC が見つからない', flush=True); h.exit(); return 1
            tgt = min(cands, key=lambda o: abs(o['x'] - me['x']) + abs(o['y'] - me['y']))
            print(f'NPC {tgt["id"]}（{tgt["x"]},{tgt["y"]}）をレッドにする', flush=True)
            for i, sec in enumerate((30, 31)):
                if not write_sector(io, h, sec, img[i * 4096:(i + 1) * 4096]):
                    print('区画を書けなかった（ここで止める）', flush=True); h.exit(); return 1
            old = bytes(h.dump(sb2 + 0x160, len(party)))
            if old != party:
                fastio.send(io, h, sb2 + 0x160, party)
            if h.hash(sb2 + 0x160, len(party)) != fnv(party):
                print('手持ちが合わない（ここで止める）', flush=True); h.exit(); return 1
            ok, _ = RS.install(io, h, script, tgt['id'])
            if not ok:
                h.exit(); return 1
            print('入れた（RAM。レポートを書くまでは、立ち上げ直すと台本と手持ちは消える。区画は残る）', flush=True)
        h.exit(); time.sleep(1.0)
        boot.to_field(io, n=4)
        if a.report:
            box_ace.save_report(io)
    finally:
        io.close()
    return 0


if __name__ == '__main__':
    sys.exit(main())
