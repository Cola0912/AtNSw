"""resident を TRACE つきで組み立て、種の記録（輪っか）を試験用 ROM で確かめる。

  python tests/harness/run_harness7.py
"""
import re
import subprocess
import sys
import time
from pathlib import Path

H = Path(__file__).resolve().parent
sys.path.insert(0, str(H))
import run_harness as rh  # noqa: E402
import run_harness5 as r5  # noqa: E402

B, TC, MGBA = rh.B, rh.TC, rh.MGBA
BASE = 0x02020000
NREC = 8

CHECKS = ['trace_ptr が 0 の間は記録しない', '1 フレームに 1 つずつ並ぶ',
          '終わりまで行くと折り返す', 'v2 が動いても壊れない']


def build_rom(binpath):
    (B / 'resbin7.s').write_text(f'.section .rodata.zz\n.global resident_bin\n.global resident_bin_end\n.align 2\n'
                                 f'resident_bin:\n.incbin "{binpath.as_posix()}"\nresident_bin_end:\n')
    objs = []
    for src in [H / 'crt0.s', B / 'resbin7.s']:
        o = B / (src.stem + '.o'); rh.tool('as', '-mcpu=arm7tdmi', '-o', o, src); objs.append(o)
    o = B / 'harness7.o'
    rh.tool('gcc', '-mcpu=arm7tdmi', '-mthumb', '-O1', '-ffreestanding', '-nostdlib', '-fno-builtin',
            '-c', '-o', o, H / 'harness7.c')
    objs.append(o)
    elf = B / 'harness7.elf'
    rh.tool('ld', '-T', H / 'link.ld', '-o', elf, *objs)
    rh.tool('objcopy', '-O', 'binary', elf, B / 'harness7.gba')
    syms = {}
    for line in rh.tool('nm', elf).splitlines():
        a, _, n = line.split(); syms[n] = int(a, 16)
    return syms


def main():
    B.mkdir(exist_ok=True)
    dummy = B / 'dummy.bin'; dummy.write_bytes(b'\x00' * 4)
    s1 = build_rom(dummy)
    syms = {'KEYINPUT': s1['fakeKeys'], 'GMAIN': s1['fakeMain'], 'SB1PTR': s1['fakeSb1Ptr'],
            'ORIG_VBLANK': s1['fakeVBlank'] | 1, 'FIELD_CB1': 0x08059605, 'TRACE': 1,
            'RNG_ADDR': s1['fakeRng'], 'TRACE_BASE': s1['traceBuf'], 'TRACE_END': s1['traceBuf'] + 4 * NREC}
    binp = r5.build_resident(syms, BASE, 'trace_harness')
    s2 = build_rom(binp)
    assert all(s2[k] == s1[k] for k in ('fakeKeys', 'fakeMain', 'fakeSb1Ptr', 'fakeVBlank', 'fakeRng', 'traceBuf'))
    print(f'resident(TRACE) {binp.stat().st_size} バイト')

    mg = subprocess.Popen([str(MGBA), '-g', str(B / 'harness7.gba')], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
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
    (B / 'gdb_out7.txt').write_text(out)
    words = [int(x, 16) for x in re.findall(r'0x[0-9a-f]+', '\n'.join(
        l.split(':', 1)[1] for l in out.splitlines() if re.match(r'^0x[0-9a-f]+:', l)))]
    if len(words) < 4: return [f'結果が読めない: {out[-500:]}']
    ok, ptr, first, last = words[:4]
    print(f'合否 {ok:#06b}  trace_ptr の位置 {ptr}  先頭 {first:#x}  末尾 {last:#x}')
    return [f'{i + 1}. {n}' for i, n in enumerate(CHECKS) if not ok >> i & 1]


if __name__ == '__main__':
    e = main()
    print('合格' if not e else '不合格:\n  ' + '\n  '.join(e))
    sys.exit(1 if e else 0)
