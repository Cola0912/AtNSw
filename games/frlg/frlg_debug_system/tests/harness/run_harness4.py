"""dense を試験用 ROM（自作、harness4.c）で動かし、タイルの点から戻したバイトが ROM の中身と合うかを確かめる。

  python tests/harness/run_harness4.py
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
SRC = ROOT / 'src' / 'ram_writer' / 'dense.s'
NF = 7


def build_dense(syms, tag):
    defs = []
    for k, v in syms.items(): defs += ['--defsym', f'{k}={v:#x}']
    o = B / f'dense_{tag}.o'; out = B / f'dense_{tag}.bin'
    rh.tool('as', '-mcpu=arm7tdmi', '-mthumb', *defs, '-o', o, SRC)
    rh.tool('objcopy', '-O', 'binary', o, out)
    return out


def build_rom(binpath):
    import random
    rnd = B / 'random16k.bin'      # ROM を 3 ページより大きくするためのでたらめなバイト
    if not rnd.exists(): rnd.write_bytes((lambda g: bytes(g.randrange(256) for _ in range(16384)))(random.Random(1)))
    (B / 'dnbin.s').write_text(f'.section .rodata.zz\n.global dense_bin\n.global dense_bin_end\n.align 2\ndense_bin:\n.incbin "{binpath.as_posix()}"\ndense_bin_end:\n'
                               f'.global filler\nfiller:\n.incbin "{rnd.as_posix()}"\n')
    objs = []
    for src in [H / 'crt0.s', B / 'dnbin.s']:
        o = B / (src.stem + '.o'); rh.tool('as', '-mcpu=arm7tdmi', '-o', o, src); objs.append(o)
    o = B / 'harness4.o'
    rh.tool('gcc', '-mcpu=arm7tdmi', '-mthumb', '-O1', '-ffreestanding', '-nostdlib', '-fno-builtin', '-c', '-o', o, H / 'harness4.c')
    objs.append(o)
    elf = B / 'harness4.elf'
    rh.tool('ld', '-T', H / 'link.ld', '-o', elf, *objs)
    rh.tool('objcopy', '-O', 'binary', elf, B / 'harness4.gba')
    syms = {}
    for line in rh.tool('nm', elf).splitlines():
        a, _, n = line.split(); syms[n] = int(a, 16)
    return syms


def main():
    B.mkdir(exist_ok=True)
    dummy = B / 'dummy.bin'; dummy.write_bytes(b'\x00' * 4)
    s1 = build_rom(dummy)
    syms = {'ReadKeys': s1['ReadKeys'] | 1, 'gMain': s1['fakeMain'], 'BG0_MAP': 0x0600F800,
            'CHAR_BASE': 0x06008000, 'PLTT_U': s1['fakePlttU'], 'PLTT_F': s1['fakePlttF']}
    binp = build_dense(syms, 'harness')
    s2 = build_rom(binp)
    assert all(s2[k] == s1[k] for k in ('ReadKeys', 'fakeMain', 'fakePlttU', 'fakePlttF')), 'アドレスが 2 回目で変わった'
    rom = (B / 'harness4.gba').read_bytes()
    assert len(rom) > 3 * 4476, 'ROM が小さすぎる'
    mg = subprocess.Popen([str(MGBA), '-g', str(B / 'harness4.gba')], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        time.sleep(2.0)
        res = s2['result']
        n = (8 * 4 + NF * 4560 + 3) // 4
        cmds = ['set pagination off', 'target remote tcp:127.0.0.1:2345', f'break *{s2["harness_done"]:#x}', 'continue',
                f'x/{n}wx {res:#x}', 'kill', 'quit']
        args = [str(TC / 'arm-none-eabi-gdb.exe'), '-batch', '-nx']
        for c in cmds: args += ['-ex', c]
        out = subprocess.run(args, capture_output=True, text=True, timeout=180).stdout
    finally:
        mg.kill()
    words = [int(x, 16) for x in re.findall(r'0x[0-9a-f]+', '\n'.join(l.split(':', 1)[1] for l in out.splitlines() if re.match(r'^0x[0-9a-f]+:', l)))]
    raw = b''.join(w.to_bytes(4, 'little') for w in words)
    hd = dict(zip(['magic', 'ret', 'frames', 'dispcnt', 'bd', 'bdF', 'mapok', 'pixok'], words[:8]))
    shots = [raw[32 + f * 4560:32 + (f + 1) * 4560] for f in range(NF)]
    errs = []
    if hd.get('magic') != 0x44454E53: errs.append(f'結果が読めない {hd}'); return errs
    if hd['ret'] != 0x08000000 + 3 * 4476: errs.append(f"戻り値 {hd['ret']:#x}")
    if (hd['dispcnt'], hd['bd'], hd['bdF']) != (0x1F40, 0x1234, 0x1234): errs.append(f'戻していない {hd}')
    if hd['mapok']: errs.append(f"画面の並びが違う {hd['mapok']:#x}")
    if hd['pixok']: errs.append(f"点の並びが違う {hd['pixok']:#x}")
    for p, f in enumerate((1, 3, 5)):
        sh = shots[f]
        a = 0x08000000 + p * 4476
        data = b''
        for r in range(19):
            row = sh[r * 240:(r + 1) * 240]
            s1 = ((a >> 16) + sum(row[:236])) & 0xFFFF; s2 = a; acc = a >> 16
            for x in row[:236]: acc += x; s2 += acc
            if row[236:240] != (s1 | (s2 & 0xFFFF) << 16).to_bytes(4, 'little'): errs.append(f'ページ {p} 行 {r} の確かめる値が違う')
            data += row[8:236] if r == 0 else row[:236]
        if sh[:8] != a.to_bytes(4, 'little') + (a ^ 0xFFFFFFFF).to_bytes(4, 'little'): errs.append(f'ページ {p} の見出し {sh[:8].hex()}')
        if data != rom[p * 4476:(p + 1) * 4476]: errs.append(f'ページ {p} の中身が違う')
        print(f'ページ {p}: 見出し {sh[:8].hex()} 中身 {data[:8].hex()}…')
    print('フレーム', hd['frames'])
    return errs


if __name__ == '__main__':
    errs = main()
    print('合格' if not errs else '不合格:\n  ' + '\n  '.join(errs))
    sys.exit(1 if errs else 0)
