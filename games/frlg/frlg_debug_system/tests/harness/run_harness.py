"""hexpad を試験用 ROM に入れて mGBA で動かし、GDB で結果を読んで確かめる。

  python tests/harness/run_harness.py
mGBA の窓が数秒開いて閉じる。ゲームの ROM は使わない。
"""
import json
import re
import subprocess
import sys
import time
from pathlib import Path

H = Path(__file__).resolve().parent
ROOT = H.parents[1]
TC = ROOT.parents[2] / 'external' / 'toolchains' / 'armgnu' / 'bin'
MGBA = ROOT.parents[2] / 'external' / 'toolchains' / 'mgba' / 'mGBA-0.10.5-win64' / 'mGBA.exe'
B = ROOT / 'build'
sys.path.insert(0, str(ROOT / 'tools' / 'payload_builder'))
import build_hexpad  # noqa: E402


def tool(name, *args):
    # CREATE_NO_WINDOW: 窓の無い親（pythonw・Bash ツール）から呼ぶと、起動のたびに Terminal の窓が開いてカーソルを取るため
    return subprocess.run([str(TC / f'arm-none-eabi-{name}.exe'), *map(str, args)], check=True, capture_output=True, text=True,
                          creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)).stdout


def build_rom(binpath):
    (B / 'hexbin.s').write_text(f'.section .rodata.zz\n.global hexpad_bin\n.global hexpad_bin_end\n.align 2\nhexpad_bin:\n.incbin "{binpath.as_posix()}"\nhexpad_bin_end:\n')
    objs = []
    for src, args in [(H / 'crt0.s', []), (B / 'hexbin.s', [])]:
        o = B / (src.stem + '.o'); tool('as', '-mcpu=arm7tdmi', '-o', o, src); objs.append(o)
    o = B / 'harness.o'
    tool('gcc', '-mcpu=arm7tdmi', '-mthumb', '-O1', '-ffreestanding', '-nostdlib', '-fno-builtin', '-c', '-o', o, H / 'harness.c')
    objs.append(o)
    elf = B / 'harness.elf'
    tool('ld', '-T', H / 'link.ld', '-o', elf, *objs)
    tool('objcopy', '-O', 'binary', elf, B / 'harness.gba')
    syms = {}
    for line in tool('nm', elf).splitlines():
        a, _, n = line.split()
        syms[n] = int(a, 16)
    return syms


def main():
    B.mkdir(exist_ok=True)
    dummy = B / 'dummy.bin'; dummy.write_bytes(b'\x00' * 4)
    s1 = build_rom(dummy)
    names = ['AddWindow', 'FillWindowPixelBuffer', 'AddTextPrinterParameterized3', 'ReadKeys', 'RemoveWindow',
             'CopyBgTilemapBufferToVram']
    hs = {n: s1[n] | 1 for n in names}
    hs['gMain'] = s1['fakeMain']; hs['BG0_MAP'] = 0x0600F800
    json.dump(hs, open(B / 'harness_syms.json', 'w'))
    build_hexpad.build(dict(build_hexpad.TILES, **hs), 'harness')
    s2 = build_rom(B / 'hexpad_harness.bin')
    assert all(s2[n] == s1[n] for n in names + ['fakeMain']), '代役のアドレスが 2 回目で変わった'

    mg = subprocess.Popen([str(MGBA), '-g', str(B / 'harness.gba')], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        time.sleep(2.0)
        res, tm = s2['result'], s2['testmem']
        cmds = ['set pagination off', 'target remote tcp:127.0.0.1:2345', f'break *{s2["harness_done"]:#x}', 'continue',
                f'x/11wx {res:#x}', f'x/64hx {res + 44:#x}', f'x/8bx {tm:#x}', 'x/32hx 0x0600F800', 'x/32hx 0x0600F840', 'kill', 'quit']
        args = [str(TC / 'arm-none-eabi-gdb.exe'), '-batch', '-nx']
        for c in cmds: args += ['-ex', c]
        rr = subprocess.run(args, capture_output=True, text=True, timeout=60)
        out = rr.stdout + '\n--stderr--\n' + rr.stderr
    finally:
        mg.kill()
    (B / 'gdb_out.txt').write_text(out)
    words = [int(x, 16) for x in re.findall(r'0x[0-9a-f]+', '\n'.join(l.split(':', 1)[1] for l in out.splitlines() if re.match(r'^0x[0-9a-f]+:', l)))]
    r = dict(zip(['magic', 'done', 'addWindow', 'fill', 'prints', 'removeWin', 'removeArg', 'copyBg', 'copyArg', 'frames', 'ret'], words[:11]))
    st = words[11:75]; mem = words[75:83]; row0 = words[83:115]; row1 = words[115:147]
    return r, st, mem, row0, row1, tm


def tiles_to_hex(row, n0, n):
    out = ''
    for t in row[n0:n0 + n]:
        if 0xF0A0 <= t <= 0xF0AF: out += '0123456789ABCDEF'[t - 0xF0A0]
        elif 0xF0B1 <= t <= 0xF0C0: out += '0123456789ABCDEF'[t - 0xF0B1].lower()
        elif t == 0xF09F: out += '_'
        else: out += '?'
    return out


# 台本の何番目のキーを入れる直前に、結果欄がいくつになっているか（harness.c の script の並び）
EXPECT_ST = {9: 0xAD, 14: 0x0A, 19: 0xEE, 23: 0xEC, 32: 0xAD, 37: 0xEA, 38: 0xEA, 39: 0x00}


def check():
    r, st, mem, row0, row1, tm = main()
    errs = []
    if r.get('frames') != 110: errs.append(f"終わったフレーム {r.get('frames')}（START の 110 のはず）")
    if r.get('ret') != 0: errs.append(f"戻り値 {r.get('ret')}")
    if (r.get('addWindow'), r.get('fill'), r.get('prints')) != (1, 1, 2): errs.append(f'窓の準備 {r}')
    if (r.get('removeWin'), r.get('removeArg'), r.get('copyBg'), r.get('copyArg')) != (1, 0, 1, 0): errs.append(f'終わり方 {r}')
    if mem[:3] != [0x5A, 0x22, 0x33]: errs.append(f'testmem {[hex(x) for x in mem[:3]]}（5A 22 33 のはず）')
    for i, want in EXPECT_ST.items():
        if st[i] != want: errs.append(f'台本 {i} 番目の前の結果 {st[i]:02X}（{want:02X} のはず）')
    h0 = tiles_to_hex(row0, 0, 30); h1 = tiles_to_hex(row1, 0, 30)
    if h0[:22] != '08000000_00000000_0_00': errs.append(f'0 行目 {h0}')
    if h1[:28] != '00002E0000EA0000000000000000' or h1[28:30] != '18': errs.append(f'1 行目 {h1}')
    print('0 行目', h0); print('1 行目', h1); print('結果欄', ' '.join(f'{x:02X}' for x in st[:41]))
    return errs


if __name__ == '__main__':
    errs = check()
    print('合格' if not errs else '不合格:\n  ' + '\n  '.join(errs))
    sys.exit(1 if errs else 0)
