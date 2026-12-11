"""resident（L+R+SELECT で v2 を呼ぶ常駐コード）を試験用 ROM（harness5.c）で動かして確かめる。

  python tests/harness/run_harness5.py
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
SRC = ROOT / 'src' / 'ram_writer' / 'resident.s'
BASE = 0x02020000                      # harness5.c の BASE と合わせる


def build_resident(syms, base, tag):
    """resident.s を base 番地に置いた形で組み立てる（中の名札を指す語があるので ld で位置を決める）"""
    defs = []
    for k, v in syms.items(): defs += ['--defsym', f'{k}={v:#x}']
    o = B / f'resident_{tag}.o'; elf = B / f'resident_{tag}.elf'; out = B / f'resident_{tag}.bin'
    rh.tool('as', '-mcpu=arm7tdmi', '-mthumb', *defs, '-o', o, SRC)
    rh.tool('ld', '-Ttext', f'{base:#x}', '-e', f'{base:#x}', '-o', elf, o)
    rh.tool('objcopy', '-O', 'binary', elf, out)
    return out


def build_rom(binpath):
    (B / 'resbin.s').write_text(f'.section .rodata.zz\n.global resident_bin\n.global resident_bin_end\n.align 2\n'
                                f'resident_bin:\n.incbin "{binpath.as_posix()}"\nresident_bin_end:\n')
    objs = []
    for src in [H / 'crt0.s', B / 'resbin.s']:
        o = B / (src.stem + '.o'); rh.tool('as', '-mcpu=arm7tdmi', '-o', o, src); objs.append(o)
    o = B / 'harness5.o'
    rh.tool('gcc', '-mcpu=arm7tdmi', '-mthumb', '-O1', '-ffreestanding', '-nostdlib', '-fno-builtin', '-c', '-o', o, H / 'harness5.c')
    objs.append(o)
    elf = B / 'harness5.elf'
    rh.tool('ld', '-T', H / 'link.ld', '-o', elf, *objs)
    rh.tool('objcopy', '-O', 'binary', elf, B / 'harness5.gba')
    syms = {}
    for line in rh.tool('nm', elf).splitlines():
        a, _, n = line.split(); syms[n] = int(a, 16)
    return syms


CHECKS = ['何も押していない', 'L が離れている', '29 フレームでは仕掛からない', '30 フレーム目で仕掛かる',
          '二重に仕掛けない', 'v2 が動いて callback1 が戻る', 'callback1 がフィールドでない', 'callback1 が 0 なら仕掛からない', 'v2 の先頭が push でなければ呼ばない']


def main():
    B.mkdir(exist_ok=True)
    dummy = B / 'dummy.bin'; dummy.write_bytes(b'\x00' * 4)
    s1 = build_rom(dummy)
    syms = {'KEYINPUT': s1['fakeKeys'], 'GMAIN': s1['fakeMain'], 'SB1PTR': s1['fakeSb1Ptr'],
            'ORIG_VBLANK': s1['fakeVBlank'] | 1, 'FIELD_CB1': 0x08059605}
    binp = build_resident(syms, BASE, 'harness')
    s2 = build_rom(binp)
    assert all(s2[k] == s1[k] for k in ('fakeKeys', 'fakeMain', 'fakeSb1Ptr', 'fakeVBlank')), 'アドレスが 2 回目で変わった'
    size = binp.stat().st_size
    print(f'resident {size} バイト')

    mg = subprocess.Popen([str(MGBA), '-g', str(B / 'harness5.gba')], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        time.sleep(2.0)
        cmds = ['set pagination off', 'target remote tcp:127.0.0.1:2345', f'break *{s2["harness_done"]:#x}', 'continue',
                f'x/6wx {s2["result"]:#x}', 'kill', 'quit']
        args = [str(TC / 'arm-none-eabi-gdb.exe'), '-batch', '-nx']
        for c in cmds: args += ['-ex', c]
        rr = subprocess.run(args, capture_output=True, text=True, timeout=60)
        out = rr.stdout + '\n--stderr--\n' + rr.stderr
    finally:
        mg.kill()
    (B / 'gdb_out5.txt').write_text(out)
    words = [int(x, 16) for x in re.findall(r'0x[0-9a-f]+', '\n'.join(
        l.split(':', 1)[1] for l in out.splitlines() if re.match(r'^0x[0-9a-f]+:', l)))]
    if len(words) < 6: return [f'結果が読めない: {out[-500:]}']
    ok, vblank, v2, cb, saved, state = words[:6]
    errs = [f'{i + 1}. {n}' for i, n in enumerate(CHECKS) if not ok >> i & 1]
    if vblank < 200: errs.append(f'元の VBlank 処理が {vblank} 回（毎回呼ぶはず）')
    if saved != 0x08059605: errs.append(f'saved {saved:#x}')
    if state != 0: errs.append(f'state {state}')
    print(f'合否 {ok:#09b}  VBlank {vblank} 回  v2 {v2}  差し替え先 {cb:#x}  saved {saved:#x}  state {state}')
    return errs


if __name__ == '__main__':
    e = main()
    print('合格' if not e else '不合格:\n  ' + '\n  '.join(e))
    sys.exit(1 if e else 0)
