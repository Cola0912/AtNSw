"""フラッシュの区画 30・31（e-Reader のトレーナータワー）に、レッド戦の素材を置けるかをエミュで確かめる。

1. 本編の繰り返しの中から ProgramFlashSectorAndVerify(30/31, buf) を呼んで区画まるごと（4096 バイト）書く。
   TryWriteSpecialSaveSector は gSaveDataBuffer（0x020399AC〜0x0203A9AB）を通すが、そこは fastboot や
   戦闘中の常駐コードの置き場と重なるので使わない（2026-12-13 エミュで踏み台が 0xFF で潰れて分かった）
2. ReadFlash で読み戻して比べる（これも作業場所を通らない）
3. トレーナータワーの読み込み（ReadTrainerTowerAndValidate、0x081640A0）が「無し」と答えるか
   （先頭にタワーの目印 0xB39D が無いので、タワーは ROM の階を使い続けるはず）
4. ゲームを立ち上げ直しても残っているか（mGBA が書いた .sav を引き継いで起動し直す）
5. ほかの区画（レポートの 0〜27・殿堂入り 28〜29）が変わっていないか

区画の中身の決まり（docs/red_event_spec.md）:
  +0〜+2 'RED'、+3 版（タワーの目印 0x0000B39D にはならない）、+4〜 素材
"""
import random
import time
import shutil
import sys
from pathlib import Path

SYS = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(SYS / 'tools' / 'emu'), str(SYS / 'tests' / 'harness')]
from bench import Bench, WORK  # noqa: E402
import run_harness as rh  # noqa: E402

READ_FLASH = 0x081C6071    # ReadFlash(区画, 区画の中の位置, 写し先, 長さ)
PROGRAM = 0x081C626D       # ProgramFlashSectorAndVerify(区画, 4096 バイトの元) → 0 で成功
TOWER_READ = 0x081640A1    # ReadTrainerTowerAndValidate（日本語 Switch 版では中身がある）
GMAIN = 0x030022E0
STUB_BASE = 0x0201F000     # 試験だけ: gDecompressionBuffer の後ろ（タワーの読み込みが gSaveDataBuffer を使うので、そこを避ける）
BUF = 0x0201C000           # gDecompressionBuffer（試験のときだけ使う）
DATA_LEN = 4096            # 区画まるごと
OUT = SYS.parents[0] / 'logs' / 'red_event'


def build_stub():
    b = rh.B
    b.mkdir(exist_ok=True)
    o, elf, out = b / 'call_stub.o', b / 'call_stub.elf', b / 'call_stub.bin'
    rh.tool('as', '-mcpu=arm7tdmi', '-o', o, SYS / 'src' / 'modules' / 'red_event' / 'call_stub.s')
    rh.tool('ld', '-Ttext', f'{STUB_BASE:#x}', '-e', f'{STUB_BASE:#x}', '-o', elf, o)
    rh.tool('objcopy', '-O', 'binary', elf, out)
    syms = {ln.split()[2]: int(ln.split()[0], 16) for ln in rh.tool('nm', elf).splitlines()}
    return out.read_bytes(), syms['vars']


def call(b, stub, vars_at, func, *args, timeout=3.0):
    b.write(STUB_BASE, stub)
    a = list(args) + [0] * (4 - len(args))
    cb1 = b.u32(GMAIN)
    b.write(vars_at, b''.join(x.to_bytes(4, 'little') for x in [func, *a, 0xDEAD, cb1, 0]))
    b.write(STUB_BASE, stub[:vars_at - STUB_BASE])
    b.u32w(GMAIN, STUB_BASE | 1)
    t = 0.0
    while t < timeout:
        b.run(0.1)
        t += 0.1
        if b.u32(vars_at + 28) == 1:
            return b.u32(vars_at + 20)
    raise RuntimeError('関数が呼ばれなかった')


def payload(sector):
    rnd = random.Random(sector)
    return b'RED' + bytes([1]) + bytes(rnd.randrange(256) for _ in range(DATA_LEN - 4))


def main():
    stub, vars_at = build_stub()
    errs, log = [], []
    say = lambda s: (log.append(s), print(s, flush=True))
    keep = Path(r'C:\Users\user\AppData\Local\Temp\claude\s\160485288917\scratchpad') / 'flash_test.sav'
    with Bench() as b:
        b.to_field()
        sav0 = (WORK / 'fr.sav').read_bytes()
        for sec in (30, 31):
            call(b, stub, vars_at, READ_FLASH, sec, 0, BUF, DATA_LEN)
            before = bytes(b.read(BUF, DATA_LEN))
            say(f'書く前 区画 {sec}: 0xFF 以外 {sum(x != 0xFF for x in before)} バイト')
        for sec in (30, 31):
            b.write(BUF, payload(sec))
            r = call(b, stub, vars_at, PROGRAM, sec, BUF)
            say(f'区画 {sec} に書く → {r}（0 で成功）')
            if r != 0:
                errs.append(f'区画 {sec} に書けない（{r}）')
        for sec in (30, 31):
            b.write(BUF, bytes(DATA_LEN))
            call(b, stub, vars_at, READ_FLASH, sec, 0, BUF, DATA_LEN)
            ok = bytes(b.read(BUF, DATA_LEN)) == payload(sec)
            say(f'区画 {sec} を読み戻す → 中身 {"一致" if ok else "不一致"}')
            if not ok:
                errs.append(f'区画 {sec} の読み戻しが合わない')
        r = call(b, stub, vars_at, TOWER_READ)
        say(f'トレーナータワーの読み込み → {r}（0 ならタワーは ROM の階を使う）')
        if r != 0:
            errs.append('トレーナータワーが区画を読んでしまう')
        b.run(2.0)
    sav1 = (WORK / 'fr.sav').read_bytes()
    changed = [s for s in range(32) if sav0[s * 4096:(s + 1) * 4096] != sav1[s * 4096:(s + 1) * 4096]]
    say(f'.sav で変わった区画: {changed}')
    if set(changed) - {30, 31}:
        errs.append(f'ほかの区画も変わった: {changed}')
    if not {30, 31} <= set(changed):
        errs.append('.sav に区画 30・31 が書かれていない')
    shutil.copy(WORK / 'fr.sav', keep)
    time.sleep(3)                         # mGBA が .sav を手放すまで待つ
    with Bench(sav=keep) as b:
        b.to_field()
        for sec in (30, 31):
            b.write(BUF, bytes(DATA_LEN))
            call(b, stub, vars_at, READ_FLASH, sec, 0, BUF, DATA_LEN)
            ok = bytes(b.read(BUF, DATA_LEN)) == payload(sec)
            say(f'立ち上げ直したあと 区画 {sec} → 中身 {"一致" if ok else "不一致"}')
            if not ok:
                errs.append(f'立ち上げ直したら区画 {sec} が消えた')
    say('合格' if not errs else '不合格:\n  ' + '\n  '.join(errs))
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / 'run_emu_flash.txt').write_text('\n'.join(log), encoding='utf-8')
    return 1 if errs else 0


if __name__ == '__main__':
    sys.exit(main())
