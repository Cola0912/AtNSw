"""resident（L+R+SELECT で v2 を呼ぶ常駐コード）を実機の RAM に入れる。

  python frlg_debug_system/tools/installer/install_resident.py [--off] [--trace]

v2 が開いている状態で動かす。書くのは RAM だけ（セーブには残らない）。
  1. 空いている IWRAM（BASE）に 140 バイトほどを書き、FNV-1a のハッシュで突き合わせる
  2. 割り込みの表 gIntrTable[4]（VBlank）を BASE|1 に書き換える
--off を付けると、割り込みの表を元の 0x0800071D に戻す（コードは残るが呼ばれなくなる）。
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
import run_harness  # noqa: E402
import run_harness5  # noqa: E402
from dump_rom import fnv  # noqa: E402

BASE = 0x03004864          # 使われていない IWRAM（2026-12-11 に 2 回の読み出しと ROM の参照から選び、目印で確かめた）
INTR_TABLE = 0x03002730
VBLANK_SLOT = INTR_TABLE + 4 * 4
ORIG_VBLANK = 0x0800071D
FIELD_CB1 = 0x08059605               # フィールドの callback1（CB1_Overworld）
RNG_ADDR = 0x03004230                # gRngValue（ROM 0x08047C90 の Random() が参照）
TRACE_BASE = 0x0203A180              # 種の記録の輪っか（目印で空きを確認した EWRAM）
TRACE_END = 0x0203A980               # 2048 バイト = 512 フレームぶん（約 8.5 秒）


SB2PTR = 0x0300423C                  # gSaveBlock2Ptr
STAGE1_OFF = 0xB20                   # 新方式で stage1 を置く SaveBlock2 の中の位置（旧 dense の所）


BATTLE_MONS = 0x02023B40     # gBattleMons（1 体 88 バイト）。+0x20 が特性
WONDER_GUARD = 25            # ふしぎなまもり（ROM の種族表で、持つのはヌケニン 303 だけ）
SABLEYE = 322                # ヤミラミ（内部の種族番号。全国図鑑 302 とは別）


def build(trace=False, targetw=False, sb2=False, ability=None):
    p = json.load(open(ROOT / 'profiles/switch_jp_fr/profile.json', encoding='utf-8'))
    syms = {'KEYINPUT': 0x04000130, 'GMAIN': int(p['gMain']['addr'], 16),
            'SB1PTR': int(p['pointers']['gSaveBlock1Ptr']['addr'], 16), 'ORIG_VBLANK': ORIG_VBLANK, 'FIELD_CB1': FIELD_CB1}
    if trace:
        syms |= {'TRACE': 1, 'RNG_ADDR': RNG_ADDR, 'TRACE_BASE': TRACE_BASE, 'TRACE_END': TRACE_END}
    if targetw:
        syms |= {'TARGETW': 1}
    if sb2:
        syms |= {'SB2PTR': SB2PTR, 'SB2_OFF': STAGE1_OFF}
    if ability:
        species, ab = ability
        syms |= {'ABILITY': 1, 'BATTLE_MONS': BATTLE_MONS,
                 'ABILITY_SPECIES': species, 'ABILITY_ID': ab}
    tag = ('device_sb2' if sb2 else 'device_target') if (sb2 or targetw) else         ('device_trace' if trace else 'device')
    if ability:
        tag += f'_ab{ability[0]}_{ability[1]}'
    return run_harness5.build_resident(syms, BASE, tag).read_bytes()


def sym(name, trace=False, targetw=False, sb2=False):
    """組み立てた常駐コードの中の名札の番地"""
    build(trace, targetw, sb2)
    tag = ('device_sb2' if sb2 else 'device_target') if (sb2 or targetw) else         ('device_trace' if trace else 'device')
    elf = run_harness.B / f'resident_{tag}.elf'
    for line in run_harness.tool('nm', elf).splitlines():
        a, _, n = line.split()
        if n == name:
            return int(a, 16)
    raise KeyError(name)


def state_addrs():
    """いま置いてあるかもしれない版それぞれの state の番地（踏み台から v2 を呼んでいるかの判定に使う）"""
    out = set()
    for trace in (False, True):
        build(trace)
        elf = run_harness.B / f'resident_{"device_trace" if trace else "device"}.elf'
        for line in run_harness.tool('nm', elf).splitlines():
            a, _, n = line.split()
            if n == 'state': out.add(int(a, 16))
    return sorted(out)



def vblank_stub(at, species, ability, orig=ORIG_VBLANK):
    """VBlank の入口に挟む 32 バイト（Thumb、手で組んだ）。

      if *(u16*)BATTLE_MONS == species: *(u8*)(BATTLE_MONS+0x20) = ability
      そのまま元の VBlank 処理へ（lr はさわらないので、戻りは今までどおり）

    常駐コードの中の「元の VBlank 処理の番地」という 4 バイトの定数だけを
    この at|1 に差し替えて使う。常駐のコードの並びは 1 バイトも動かないので、
    v2 が常駐の踏み台から呼ばれている最中でも安全に入れ替えられる。
    at は 4 の倍数であること。
    """
    import struct
    if at % 4:
        raise ValueError('4 の倍数の番地に置くこと')
    if not 0 <= ability <= 255:
        raise ValueError('特性は 0〜255')
    code = struct.pack('<10H',
                       0x4804,   # ldr r0, [pc, #16]   = BATTLE_MONS
                       0x8801,   # ldrh r1, [r0]
                       0x4A04,   # ldr r2, [pc, #16]   = species
                       0x4291,   # cmp r1, r2
                       0xD102,   # bne +2（一致しなければ飛ばす）
                       0x3020,   # adds r0, #0x20
                       0x2100 | ability,   # movs r1, #ability
                       0x7001,   # strb r1, [r0]
                       0x4B02,   # ldr r3, [pc, #8]    = 元の VBlank 処理
                       0x4718)   # bx r3
    return code + struct.pack('<3I', BATTLE_MONS, species, orig)


def on_trampoline(h):
    """いまの v2 が常駐の踏み台（B+SELECT）から呼ばれているか。
    この状態で常駐を書き換えると、v2 を閉じたときの戻り先が変わって固まる。"""
    return any(int.from_bytes(h.dump(sa, 4), 'little') == 1 for sa in state_addrs())


def put(h, code, log=print):
    """常駐コードを安全に入れ替える（切る → 書く → 突き合わせ → つなぐ）。

    動いているコードをそのまま書き換えると落ちるので、必ず割り込みの表を元に戻してから書く。
    """
    import hexpad2_io
    cur = bytes(h.dump(VBLANK_SLOT, 4))
    for sa in state_addrs():
        if int.from_bytes(h.dump(sa, 4), 'little') == 1:
            raise SystemExit(f'state（{sa:08X}）が 1。常駐の踏み台から v2 を呼んでいるので書き換えない')
    if int.from_bytes(cur, 'little') != ORIG_VBLANK:
        h.write(VBLANK_SLOT, ORIG_VBLANK.to_bytes(4, 'little'), old=cur)
        log('  いったん常駐を切った')
    old = bytes(h.dump(BASE, len(code)))
    if old != code:
        i = next(k for k in range(len(code)) if old[k] != code[k])
        j = len(code) - next(k for k in range(len(code)) if old[-1 - k] != code[-1 - k])
        log(f'  {BASE + i:08X}〜{BASE + j - 1:08X} の {j - i} バイトを書く')
        for _ in range(3):
            try:
                h.write(BASE + i, code[i:j], old=old[i:j]); break
            except hexpad2_io.Hexpad2Error as e:
                log(f'  やり直し: {e}'); time.sleep(1); h.read()
                old = bytes(h.dump(BASE, len(code)))
                if old == code: break
                i = next(k for k in range(len(code)) if old[k] != code[k])
                j = len(code) - next(k for k in range(len(code)) if old[-1 - k] != code[-1 - k])
    got = h.hash(BASE, len(code))
    if got != fnv(code):
        raise SystemExit(f'ハッシュが合わない（実機 {got:08X} / 手元 {fnv(code):08X}）ので割り込みの表は書き換えない')
    log(f'  ハッシュ一致 {got:08X}')
    h.write(VBLANK_SLOT, (BASE | 1).to_bytes(4, 'little'), old=ORIG_VBLANK.to_bytes(4, 'little'))
    log(f'  gIntrTable[4] を {BASE | 1:08X} にした')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--off', action='store_true', help='割り込みの表を元に戻す')
    ap.add_argument('--trace', action='store_true', help='種の記録つきで入れる（乱数の消費を測るとき）')
    ap.add_argument('--ability', nargs=2, type=int, metavar=('種族', '特性'),
                    help='戦闘中、場のポケモンがこの種族なら特性をこれにする（例: --ability 322 25）')
    a = ap.parse_args()
    log = open(GAME / 'logs/frlg_debug_system/hexpad_install.txt', 'a', encoding='utf-8')
    print(time.strftime('%F %T'), 'install_resident', '--off' if a.off else '', file=log, flush=True)
    io = box_ace.Io()
    try:
        h = hexpad2_io.Hexpad2(io, log=log)
        h.read()
        cur = h.dump(VBLANK_SLOT, 4)
        print('いまの gIntrTable[4] =', cur.hex())
        if a.off:
            if int.from_bytes(cur, 'little') == ORIG_VBLANK:
                print('もう元に戻っている'); return
            h.write(VBLANK_SLOT, ORIG_VBLANK.to_bytes(4, 'little'), old=cur)
            print('割り込みの表を元に戻した')
            return
        code = build(a.trace, ability=tuple(a.ability) if a.ability else None)
        for sa in state_addrs():
            if int.from_bytes(h.dump(sa, 4), 'little') == 1:
                raise SystemExit(
                    f'state（{sa:08X}）が 1。いまの v2 は常駐の踏み台から呼ばれている。'
                    ' この状態で常駐を書き換えると、v2 を閉じたときの戻り先が変わって固まる。'
                    ' いったん v2 を閉じ、パソコン経由（open_v2.quick）で開き直してから実行すること。')
        if int.from_bytes(cur, 'little') != ORIG_VBLANK:
            # 動いているコードを書き換えると落ちるので、いったん元の処理に戻してから書く
            h.write(VBLANK_SLOT, ORIG_VBLANK.to_bytes(4, 'little'), old=cur)
            cur = ORIG_VBLANK.to_bytes(4, 'little')
            print('いったん常駐を切った')
        print(f'resident {len(code)} バイト、手元のハッシュ {fnv(code):08X}')
        old = h.dump(BASE, len(code))
        if old != code:                       # 違う所だけ書く（1 バイト 0.5 秒かかる）
            i = next(k for k in range(len(code)) if old[k] != code[k])
            j = len(code) - next(k for k in range(len(code)) if old[-1 - k] != code[-1 - k])
            print(f'{BASE + i:08X}〜{BASE + j - 1:08X} の {j - i} バイトを書く')
            for tries in range(3):
                try:
                    h.write(BASE + i, code[i:j], old=old[i:j]); break
                except hexpad2_io.Hexpad2Error as e:
                    print('やり直し:', e); time.sleep(1); h.read()
                    old = h.dump(BASE, len(code))
                    if old == code: break
                    i = next(k for k in range(len(code)) if old[k] != code[k])
                    j = len(code) - next(k for k in range(len(code)) if old[-1 - k] != code[-1 - k])
        got = h.hash(BASE, len(code))
        print(f'実機のハッシュ {got:08X}', '一致' if got == fnv(code) else '不一致')
        if got != fnv(code):
            raise SystemExit('ハッシュが合わないので割り込みの表は書き換えない')
        if int.from_bytes(cur, 'little') != ORIG_VBLANK:
            raise SystemExit(f'gIntrTable[4] が {cur.hex()}（0x0800071D のはず）。書き換えない')
        h.write(VBLANK_SLOT, (BASE | 1).to_bytes(4, 'little'), old=cur)
        print(f'gIntrTable[4] を {BASE | 1:08X} にした。v2 を閉じてフィールドで B+SELECT を 1.5 秒押すと開く')
    finally:
        io.close()


if __name__ == '__main__':
    main()
