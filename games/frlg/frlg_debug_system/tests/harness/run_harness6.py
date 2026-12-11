"""launcher2（常駐を入れてから v2 を開く飛び台）を試験用 ROM（harness6.c）で動かして確かめる。

  python tests/harness/run_harness6.py
"""
import re
import subprocess
import sys
import time
from pathlib import Path

H = Path(__file__).resolve().parent
sys.path.insert(0, str(H))
import run_harness as rh  # noqa: E402

B, TC, MGBA = rh.B, rh.TC, rh.MGBA
ROOT = H.parents[1]
SRC = ROOT / 'src' / 'ram_writer' / 'launcher2.s'
LBASE = 0x02020000                     # harness6.c の LBASE と合わせる
RES_BASE = 0x02021000
PAY_OFF = 0xE74
RES_LEN = 172

CHECKS = ['元の値なら写して gIntrTable[4] を書く', 'すでに入っていれば写さない',
          '知らない値なら触らない', 'v2 の先頭が push でなければ呼ばない']


def build_launcher(syms, base, tag):
    defs = []
    for k, v in syms.items(): defs += ['--defsym', f'{k}={v:#x}']
    o = B / f'launcher2_{tag}.o'; elf = B / f'launcher2_{tag}.elf'; out = B / f'launcher2_{tag}.bin'
    rh.tool('as', '-mcpu=arm7tdmi', '-mthumb', *defs, '-o', o, SRC)
    rh.tool('ld', '-Ttext', f'{base:#x}', '-e', f'{base:#x}', '-o', elf, o)
    rh.tool('objcopy', '-O', 'binary', elf, out)
    return out


def build_rom(binpath):
    (B / 'l2bin.s').write_text(f'.section .rodata.zz\n.global launcher_bin\n.global launcher_bin_end\n.align 2\n'
                               f'launcher_bin:\n.incbin "{binpath.as_posix()}"\nlauncher_bin_end:\n')
    objs = []
    for src in [H / 'crt0.s', B / 'l2bin.s']:
        o = B / (src.stem + '.o'); rh.tool('as', '-mcpu=arm7tdmi', '-o', o, src); objs.append(o)
    o = B / 'harness6.o'
    rh.tool('gcc', '-mcpu=arm7tdmi', '-mthumb', '-O1', '-ffreestanding', '-nostdlib', '-fno-builtin',
            '-c', '-o', o, H / 'harness6.c')
    objs.append(o)
    elf = B / 'harness6.elf'
    rh.tool('ld', '-T', H / 'link.ld', '-o', elf, *objs)
    rh.tool('objcopy', '-O', 'binary', elf, B / 'harness6.gba')
    syms = {}
    for line in rh.tool('nm', elf).splitlines():
        a, _, n = line.split(); syms[n] = int(a, 16)
    return syms


def main():
    B.mkdir(exist_ok=True)
    dummy = B / 'dummy.bin'; dummy.write_bytes(b'\x00' * 4)
    s1 = build_rom(dummy)
    syms = {'SB1PTR': s1['fakeSb1Ptr'], 'SB2PTR': s1['fakeSb2Ptr'], 'V2_OFF': 0x3624,
            'VBLANK_SLOT': s1['fakeSlot'], 'ORIG_VBLANK': 0x08001234,
            'RES_BASE': RES_BASE, 'RES_LEN': RES_LEN, 'PAY_OFF': PAY_OFF}
    binp = build_launcher(syms, LBASE, 'harness')
    s2 = build_rom(binp)
    assert all(s2[k] == s1[k] for k in ('fakeSb1Ptr', 'fakeSb2Ptr', 'fakeSlot')), 'アドレスが 2 回目で変わった'
    print(f'launcher2 {binp.stat().st_size} バイト')

    mg = subprocess.Popen([str(MGBA), '-g', str(B / 'harness6.gba')], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        time.sleep(2.0)
        cmds = ['set pagination off', 'target remote tcp:127.0.0.1:2345', f'break *{s2["harness_done"]:#x}', 'continue',
                f'x/4wx {s2["result"]:#x}', 'kill', 'quit']
        args = [str(TC / 'arm-none-eabi-gdb.exe'), '-batch', '-nx']
        for c in cmds: args += ['-ex', c]
        rr = subprocess.run(args, capture_output=True, text=True, timeout=60)
        out = rr.stdout + '\n--stderr--\n' + rr.stderr
    finally:
        mg.kill()
    (B / 'gdb_out6.txt').write_text(out)
    words = [int(x, 16) for x in re.findall(r'0x[0-9a-f]+', '\n'.join(
        l.split(':', 1)[1] for l in out.splitlines() if re.match(r'^0x[0-9a-f]+:', l)))]
    if len(words) < 4: return [f'結果が読めない: {out[-500:]}']
    ok, slot, ret, v2 = words[:4]
    errs = [f'{i + 1}. {n}' for i, n in enumerate(CHECKS) if not ok >> i & 1]
    print(f'合否 {ok:#06b}  gIntrTable[4] {slot:#x}  戻り値 {ret:#x}  v2 {v2}')
    return errs


if __name__ == '__main__':
    e = main()
    print('合格' if not e else '不合格:\n  ' + '\n  '.join(e))
    sys.exit(1 if e else 0)
