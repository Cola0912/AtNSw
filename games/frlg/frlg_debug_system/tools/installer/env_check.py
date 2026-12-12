"""ACE の環境（バイナリエディタまわり）が壊れていないかを、読むだけで確かめる。

  from env_check import check
  ok = check(h)          # h は開いている v2（Hexpad2）

見るもの（memory: バイナリエディタ環境を死守 / docs/bootloader.md）:
  1. SB2+0xC98〜0xE17 flag3 の完成版エディタ … 12-11 の控えと 1 バイトも違わないこと
  2. SB2+0xE18〜0xE73 launcher2 … 12-11 の控えと同じこと
     SB2+0xE74〜0xF1F 常駐の写し … install_resident.build(sb2=True) と同じこと
     （12-11 の控えは stage1 を SB2 に移す前のもので、常駐の 3 バイト（SB1 版の定数）が今と違う）
  3. ボックス 14 の名前 `ねせ　　おお　　`（パソコンから一発で v2 に入るための名前）
  4. ボックス 1 の 16〜19、ボックス 3 の 2・3（0xFFC9 とピカチュウ）が壊れていないこと
  5. ボックス 12〜14 が空のままであること
書き込みは一切しない。
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
GAME = ROOT.parent
sys.path[:0] = [str(Path(__file__).parent), str(GAME / 'scripts'), str(GAME / 'src')]
import pokemon as P  # noqa: E402
from dump_rom import fnv  # noqa: E402

SB2PTR = 0x0300423C
STORAGE_PTR = 0x03004240
SNAP = GAME / 'data' / 'research' / 'save' / 'migrate_sb2_20261211_231352.bin'   # SB2+0xB20〜0xF1F
SNAP_FROM = 0xB20
NAMES_OFF = 4 + 14 * 30 * 80          # PokemonStorage の中のボックス名（9 バイト × 14）
SLOT = 80
PROTECT = [(1, 16), (1, 17), (1, 18), (1, 19), (3, 2), (3, 3), (4, 3), (4, 4)]   # 4-3・4-4 は汎用コード用フシギダネ①②（2026-12-12 ユーザー「あのボックスに他を入れないで」）
EMPTY_BOXES = (12, 13, 14)
BOX14 = bytes([0x18, 0x0E, 0x00, 0x00, 0x05, 0x05, 0x00, 0x00])   # ねせ　　おお　　


def _u32(b):
    return int.from_bytes(bytes(b), 'little')


def _slot(storage, box, slot):
    return storage + 4 + ((box - 1) * 30 + (slot - 1)) * SLOT


def check(h, log=print):
    ok = True

    def bad(msg):
        nonlocal ok
        ok = False
        log(f'  ✗ {msg}')

    sb2 = _u32(h.dump(SB2PTR, 4))
    snap = SNAP.read_bytes()
    cur = bytes(h.dump(sb2 + SNAP_FROM, len(snap)))
    for name, a, b, must in (('stage1', 0xB20, 0xC98, False),
                             ('flag3 の完成版エディタ', 0xC98, 0xE18, True),
                             ('launcher2', 0xE18, 0xE74, True)):
        d = [k for k in range(a - SNAP_FROM, b - SNAP_FROM) if cur[k] != snap[k]]
        if not d:
            log(f'  ○ {name}（SB2+{a:03X}〜{b - 1:03X}）は 12-11 の控えと同じ')
        elif must:
            bad(f'{name} が控えと {len(d)} バイト違う（最初 SB2+{d[0] + SNAP_FROM:03X}）')
        else:
            log(f'  △ {name} は控えと {len(d)} バイト違う（作業で入れ替わる所なので参考）')
    import install_resident as IR
    res = IR.build(sb2=True)
    copy = cur[0xE74 - SNAP_FROM:0xE74 - SNAP_FROM + len(res)]
    if copy == res:
        log(f'  ○ 常駐の写し（SB2+E74〜F1F）は SB2 版の組み立て（{len(res)} バイト）と同じ')
    else:
        d = [k for k in range(len(res)) if copy[k] != res[k]]
        bad(f'常駐の写しが SB2 版の組み立てと {len(d)} バイト違う（最初 SB2+{0xE74 + d[0]:03X}）')

    storage = _u32(h.dump(STORAGE_PTR, 4))
    names = bytes(h.dump(storage + NAMES_OFF, 14 * 9))
    b14 = names[13 * 9:13 * 9 + 8]
    if b14 == BOX14:
        log('  ○ ボックス 14 の名前は `ねせ　　おお　　` のまま')
    else:
        bad(f'ボックス 14 の名前が {b14.hex()}（{BOX14.hex()} のはず）')

    for box, slot in PROTECT:
        raw = bytes(h.dump(_slot(storage, box, slot), SLOT))
        if raw == bytes(SLOT):
            bad(f'ボックス {box} の {slot} 番目が空になっている')
            continue
        d = P.decode(raw)
        mark = '○' if d['ok'] else '△'
        log(f'  {mark} ボックス {box} の {slot} 番目: 種族 {d["species"]}'
            f'（検査値 {"一致" if d["ok"] else "不一致＝わざと崩した ACE 用の枠ならそのままでよい"}）')

    zero = fnv(bytes(30 * SLOT))
    for box in EMPTY_BOXES:
        if h.hash(_slot(storage, box, 1), 30 * SLOT) == zero:
            log(f'  ○ ボックス {box} は空のまま')
        else:
            bad(f'ボックス {box} に何か入っている')
    log('環境チェック: ' + ('問題なし' if ok else '要確認'))
    return ok
