"""romdump を試験用 ROM（自作、harness3.c）で動かし、画面に出たバイトが ROM の中身と合うかを確かめる。

  python tests/harness/run_harness3.py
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
SRC = ROOT / 'src' / 'ram_writer' / 'romdump.s'
NF = 8


def build_romdump(syms, tag):
    defs = []
    for k, v in syms.items(): defs += ['--defsym', f'{k}={v:#x}']
    o = B / f'romdump_{tag}.o'; out = B / f'romdump_{tag}.bin'
    rh.tool('as', '-mcpu=arm7tdmi', '-mthumb', *defs, '-o', o, SRC)
    rh.tool('objcopy', '-O', 'binary', o, out)
    return out


def build_rom(binpath):
    import random
    rnd = B / 'random4k.bin'      # ROM を 3 ページより大きくするためのでたらめなバイト
    if not rnd.exists(): rnd.write_bytes((lambda g: bytes(g.randrange(256) for _ in range(4096)))(random.Random(1)))
    (B / 'rdbin.s').write_text(f'.section .rodata.zz\n.global romdump_bin\n.global romdump_bin_end\n.align 2\nromdump_bin:\n.incbin "{binpath.as_posix()}"\nromdump_bin_end:\n'
                               f'.global filler\nfiller:\n.incbin "{rnd.as_posix()}"\n')
    objs = []
    for src in [H / 'crt0.s', B / 'rdbin.s']:
        o = B / (src.stem + '.o'); rh.tool('as', '-mcpu=arm7tdmi', '-o', o, src); objs.append(o)
    o = B / 'harness3.o'
    rh.tool('gcc', '-mcpu=arm7tdmi', '-mthumb', '-O1', '-ffreestanding', '-nostdlib', '-fno-builtin', '-c', '-o', o, H / 'harness3.c')
    objs.append(o)
    elf = B / 'harness3.elf'
    rh.tool('ld', '-T', H / 'link.ld', '-o', elf, *objs)
    rh.tool('objcopy', '-O', 'binary', elf, B / 'harness3.gba')
    syms = {}
    for line in rh.tool('nm', elf).splitlines():
        a, _, n = line.split(); syms[n] = int(a, 16)
    return syms


def main():
    B.mkdir(exist_ok=True)
    dummy = B / 'dummy.bin'; dummy.write_bytes(b'\x00' * 4)
    s1 = build_rom(dummy)
    syms = {'ReadKeys': s1['ReadKeys'] | 1, 'gMain': s1['fakeMain'], 'BG0_MAP': 0x0600F800,
            'CHAR_C': 0x060091E0, 'PLTT_U': s1['fakePlttU'], 'PLTT_F': s1['fakePlttF']}
    binp = build_romdump(syms, 'harness')
    s2 = build_rom(binp)
    assert all(s2[k] == s1[k] for k in ('ReadKeys', 'fakeMain', 'fakePlttU', 'fakePlttF')), 'アドレスが 2 回目で変わった'
    rom = (B / 'harness3.gba').read_bytes()
    assert len(rom) > 3 * 551, 'ROM が小さすぎる'
    mg = subprocess.Popen([str(MGBA), '-g', str(B / 'harness3.gba')], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        time.sleep(2.0)
        res = s2['result']
        n = (7 * 4 + NF * 600 + 3) // 4
        cmds = ['set pagination off', 'target remote tcp:127.0.0.1:2345', f'break *{s2["harness_done"]:#x}', 'continue',
                f'x/{n}wx {res:#x}', 'kill', 'quit']
        args = [str(TC / 'arm-none-eabi-gdb.exe'), '-batch', '-nx']
        for c in cmds: args += ['-ex', c]
        out = subprocess.run(args, capture_output=True, text=True, timeout=120).stdout
    finally:
        mg.kill()
    words = [int(x, 16) for x in re.findall(r'0x[0-9a-f]+', '\n'.join(l.split(':', 1)[1] for l in out.splitlines() if re.match(r'^0x[0-9a-f]+:', l)))]
    raw = b''.join(w.to_bytes(4, 'little') for w in words)
    hd = dict(zip(['magic', 'ret', 'frames', 'dispcnt', 'bd', 'bdU', 'bdF'], words[:7]))
    shots = [raw[28 + f * 600:28 + (f + 1) * 600] for f in range(NF)]
    errs = []
    if hd['magic'] != 0x524F4D44: errs.append(f'結果が読めない {hd}')
    if hd['ret'] != 0x08000000 + 3 * 551: errs.append(f"戻り値 {hd['ret']:#x}")
    if (hd['dispcnt'], hd['bd'], hd['bdU'], hd['bdF']) != (0x1F40, 0x1234, 0x1234, 0x1234): errs.append(f'戻していない {hd}')
    for p, f in enumerate((2, 4, 6)):
        sh = shots[f]
        a = 0x08000000 + p * 551
        head = sh[0:6]
        want = bytes([a >> 24 & 255, a >> 16 & 255, a >> 8 & 255, a & 255, p, (sum(a.to_bytes(4, 'big')) + p) & 255])
        if head != want: errs.append(f'ページ {p} の 0 行目 {head.hex()}（{want.hex()} のはず）')
        data = b''.join(sh[r * 30:r * 30 + 29] for r in range(1, 20))
        sums = bytes(sh[r * 30 + 29] for r in range(1, 20))
        if data != rom[p * 551:(p + 1) * 551]:
            errs.append(f'ページ {p} の中身が違う')
        if sums != bytes(sum(rom[p * 551 + r * 29:p * 551 + r * 29 + 29]) & 255 for r in range(19)): errs.append(f'ページ {p} の和が違う')
        print(f'ページ {p}: 0 行目 {head.hex()} 中身 {data[:8].hex()}…')
    print('フレーム', hd['frames'])
    return errs


if __name__ == '__main__':
    errs = main()
    print('合格' if not errs else '不合格:\n  ' + '\n  '.join(errs))
    sys.exit(1 if errs else 0)
