"""初代レッド戦を実機に入れる・外す。

  python frlg_debug_system/tools/red_event/install_red.py --dry          # 組み立てて大きさを見るだけ（実機に触らない）
  python frlg_debug_system/tools/red_event/install_red.py [--obj N]      # いまのマップの NPC N をレッドにする（試し用）
  python frlg_debug_system/tools/red_event/install_red.py --home         # 自宅 2 階のレッド（本番の形。どこに立っていてもよい）
  python frlg_debug_system/tools/red_event/install_red.py --home --launch  # ＋VBlank の入口も入れる（電源を入れるたびに要る）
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

--home のときは、さらに（docs/red_event_spec.md §3.8・§3.9）:
  4. SB1+0x3120: フィールドの処理（レッドを出す・初代の姿・勝ったあと消す・ファミコンの台本の差し替え）
  5. SB2+0x584: 初代のコマ 192 バイト＋ファミコンを調べたときの台本
  6. SB1+0x35DC・0x3A94: 台本に入りきらない文
  7. RamScript は自宅 2 階（組 4・番号 1）の NPC 0x30 に結びつける
  書く前に、書く所の今の中身を logs/red_event/install_backup_<時刻>.json に控える（--uninstall で戻す）。
  **VBlank の入口（field_launch.s、72 バイト）は電源を入れるたびに入れ直す。** --launch で LAUNCH（0x0203A900、
  gSaveDataBuffer の中の区画 D の後ろ）に置いて、VBlank の口（0x03002740）をつなぐ。**ここはレポートを書くと
  上書きされるので、入口をつないでいる間はレポートを書かない**（書くとセーブの途中で止まるおそれ）。--report とは一緒に使えない。
  レポートでも消えない置き場（IWRAM）は、まだ実機で確かめた空きが無い（docs/ewram_free.md・resident_hook.md）。
"""
import argparse
import json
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
VBLANK_SLOT = 0x03002740
LAUNCH = 0x0203A900         # 入口の置き場（試し。レポートで消える。上の注意）
BACKUP_DIR = GAME / 'logs' / 'red_event'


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


def install_launch(io, h):
    """VBlank の入口を LAUNCH に置き、いまの口へ鎖でつないでから口を差し替える（install_band.py と同じ手順）"""
    import fastio
    slot = int.from_bytes(bytes(h.dump(VBLANK_SLOT, 4)), 'little')
    if slot == LAUNCH | 1:
        print('入口はもう入っている', flush=True)
        return True
    code, saved_at = MB.build_launch(LAUNCH)
    code = bytearray(code)
    off = saved_at - LAUNCH
    code[off:off + 4] = slot.to_bytes(4, 'little')      # 鎖の次 = いまの口（ROM の VBlank か B+SELECT の常駐）
    code = bytes(code)
    fastio.send(io, h, LAUNCH, code)
    if h.hash(LAUNCH, len(code)) != fnv(code):
        print('入口のハッシュが合わない（口は差し替えない）', flush=True)
        return False
    h.write(VBLANK_SLOT, (LAUNCH | 1).to_bytes(4, 'little'), slot.to_bytes(4, 'little'))
    now = int.from_bytes(bytes(h.dump(VBLANK_SLOT, 4)), 'little')
    print(f'入口 {len(code)} バイトを {LAUNCH:08X} に入れ、VBlank の口を {slot:08X} → {now:08X} にした', flush=True)
    return now == LAUNCH | 1


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--obj', type=int, help='レッドにする NPC の番号（省くといちばん近い人）')
    ap.add_argument('--dry', action='store_true')
    ap.add_argument('--report', action='store_true', help='入れたあとレポートを書く')
    ap.add_argument('--uninstall', action='store_true')
    ap.add_argument('--home', action='store_true', help='自宅 2 階のレッドとして入れる（フィールドの処理も書く）')
    ap.add_argument('--launch', action='store_true', help='VBlank の入口も入れる（--home と。レポートは書かない）')
    a = ap.parse_args()
    if a.launch and (a.report or not a.home):
        print('--launch は --home と使い、--report とは使わない（入口の置き場はレポートで上書きされる）', flush=True)
        return 1

    script, party, info = MB.build()
    err = MB.check_sled(script, info)
    img, finfo = MB.build_flash()
    field, fcfg, sb2data = MB.build_field()
    print(f'RamScript {len(script)} バイト・手持ち {len(party)} バイト・区画 {finfo["end"]}／8192（常駐 {finfo["hook"]}）・'
          f'滑り台 {err or "合格"}', flush=True)
    print(f'自宅 2 階: フィールドの処理 {len(field)}／{MB.FIELD_MAX}・SB2 の物 {len(sb2data)}・'
          f'外に置く文 {[(hex(o), len(d)) for o, d in info["sb1_extra"]]}', flush=True)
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
        sb1 = int.from_bytes(bytes(h.dump(RS.SB1PTR, 4)), 'little')
        home = [('SB1', MB.FIELD_OFF, field), ('SB2', MB.FIELD_SB2_OFF, sb2data)] + \
               [('SB1', off, d) for off, d in info['sb1_extra']]
        base = {'SB1': sb1, 'SB2': sb2}
        if a.uninstall:
            fastio.send(io, h, sb1 + RS.OFF_SUM, bytes(8))
            fastio.send(io, h, sb2 + 0x160, bytes(len(party)))
            backs = sorted(BACKUP_DIR.glob('install_backup_*.json'))
            if backs:                                # 自宅 2 階の物を、入れる前の中身に戻す
                for blk, off, hx in json.loads(backs[-1].read_text(encoding='utf-8'))['regions']:
                    fastio.send(io, h, base[blk] + off, bytes.fromhex(hx))
                print(f'{backs[-1].name} の中身に戻した', flush=True)
            flag = sb1 + 0xEE0 + (MB.FLAG_DONE >> 3)  # 終わりの旗を下ろす
            v = h.dump(flag, 1)[0] & ~(1 << (MB.FLAG_DONE & 7))
            fastio.send(io, h, flag, bytes([v]))
            slot = int.from_bytes(bytes(h.dump(VBLANK_SLOT, 4)), 'little')
            if slot == LAUNCH | 1:                   # 入口を外す（つないでいた元の口へ）
                _, saved_at = MB.build_launch(LAUNCH)
                nxt = int.from_bytes(bytes(h.dump(saved_at, 4)), 'little')
                h.write(VBLANK_SLOT, nxt.to_bytes(4, 'little'), slot.to_bytes(4, 'little'))
                print(f'VBlank の口を {nxt:08X} に戻した', flush=True)
            ok = all(write_sector(io, h, s, b'\xff' * 4096) for s in (30, 31))
            print('外した' if ok else '区画を消せなかった', flush=True)
        else:
            if not a.home:
                objs = OBJ.read_all(h)
                OBJ.show(objs)
                me = OBJ.player(objs)
                cands = [o for o in OBJ.npcs(objs) if a.obj is None or o['id'] == a.obj]
                if not cands:
                    print('NPC が見つからない', flush=True); h.exit(); return 1
                tgt = min(cands, key=lambda o: abs(o['x'] - me['x']) + abs(o['y'] - me['y']))
                print(f'NPC {tgt["id"]}（{tgt["x"]},{tgt["y"]}）をレッドにする', flush=True)
                script, party, info = MB.build(local_id=tgt['id'])
                home = [('SB1', off, d) for off, d in info['sb1_extra']]
            for i, sec in enumerate((30, 31)):
                if not write_sector(io, h, sec, img[i * 4096:(i + 1) * 4096]):
                    print('区画を書けなかった（ここで止める）', flush=True); h.exit(); return 1
            old = bytes(h.dump(sb2 + 0x160, len(party)))
            if old != party:
                fastio.send(io, h, sb2 + 0x160, party)
            if h.hash(sb2 + 0x160, len(party)) != fnv(party):
                print('手持ちが合わない（ここで止める）', flush=True); h.exit(); return 1
            BACKUP_DIR.mkdir(parents=True, exist_ok=True)
            bk = BACKUP_DIR / time.strftime('install_backup_%Y%m%d_%H%M%S.json')
            bk.write_text(json.dumps({'regions': [(blk, off, bytes(h.dump(base[blk] + off, len(d))).hex())
                                                  for blk, off, d in home]}), encoding='utf-8')
            print(f'書く所の今の中身を {bk.name} に控えた', flush=True)
            for blk, off, d in home:
                if bytes(h.dump(base[blk] + off, len(d))) != d:
                    fastio.send(io, h, base[blk] + off, d)
                if h.hash(base[blk] + off, len(d)) != fnv(d):
                    print(f'{blk}+0x{off:X} が合わない（ここで止める）', flush=True); h.exit(); return 1
            if a.home:
                blk = RS.build(script, fcfg['map'][0], fcfg['map'][1], fcfg['local_id'])
                fastio.send(io, h, sb1 + RS.OFF_SUM, blk)
                ok = h.hash(sb1 + RS.OFF_SUM, len(blk)) == fnv(blk)
                print(f'RamScript を自宅 2 階の NPC 0x{fcfg["local_id"]:X} に結びつけた: {"一致" if ok else "不一致"}', flush=True)
            else:
                ok, _ = RS.install(io, h, script, tgt['id'])
            if not ok:
                h.exit(); return 1
            if a.launch and not install_launch(io, h):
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
