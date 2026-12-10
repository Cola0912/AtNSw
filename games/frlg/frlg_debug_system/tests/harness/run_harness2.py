"""hexpad2 を試験用 ROM（自作、harness2.c）に入れて mGBA で動かし、GDB で結果を読んで確かめる。

  python tests/harness/run_harness2.py
キーの台本はここで作る（1 バイト = 十字キー 8 方向 + A・B・R・L・SELECT、START ならコマンド）。ゲームの ROM は使わない。
"""
import json
import re
import subprocess
import sys
import time
from pathlib import Path

H = Path(__file__).resolve().parent
sys.path.insert(0, str(H))
import run_harness as rh  # noqa: E402

B, TC, MGBA = rh.B, rh.TC, rh.MGBA
build_hexpad = rh.build_hexpad

A, Bk, SEL, ST, RT, LT, UP, DN, R, L = 1, 2, 4, 8, 0x10, 0x20, 0x40, 0x80, 0x100, 0x200
DIR = {0: UP, 1: UP | RT, 2: RT, 3: DN | RT, 4: DN, 5: DN | LT, 6: LT, 7: UP | LT}


def keys_for(b, start=False):
    k = DIR[b & 7]
    if b & 8: k |= A
    if b & 16: k |= Bk
    if b & 32: k |= R
    if b & 64: k |= L
    if b & 128: k |= SEL
    if start: k |= ST
    return k


class Script:
    def __init__(self):
        self.rows = [(0, 4)]          # はじめに離しておく
        self.expect = {}              # 台本の番号 → (結果, 値の下 24 ビット or None, 説明)

    def byte(self, b):
        self.rows += [(keys_for(b), 4), (0, 4)]

    def bytes_(self, bs):
        for b in bs: self.byte(b)

    def raw(self, k, what, res):
        self.rows += [(k, 4), (0, 4)]
        self.expect[len(self.rows) - 1] = (res, None, what)

    def cmd(self, c, res, what, value=None):
        self.rows += [(keys_for(c, True), 4), (0, 4)]
        self.expect[len(self.rows) - 1] = (res, value, what)

    def header(self):
        body = ',\n'.join(f'  {{{k:#06x},{n}}}' for k, n in self.rows)
        return f'#define NSCRIPT {len(self.rows)}\nstatic const u16 script[][2] = {{\n{body}\n}};\n'


def fnv(bs):
    h = 0x811C9DC5
    for b in bs: h = ((h ^ b) * 0x01000193) & 0xFFFFFFFF
    return h


def make_script(tm, add4):
    s = Script()
    le = lambda v: list(v.to_bytes(4, 'little'))
    mem = bytearray((0x11 * k) & 0xFF for k in range(1, 17)) + bytearray(48)
    s.bytes_(le(tm)); s.cmd(0x02, 0xAD, 'アドレスを testmem に')
    s.bytes_([0x11, 0x5A]); s.cmd(0x06, 0x0A, '変更前を確かめて書く 11→5A'); mem[0] = 0x5A
    s.bytes_([0x33, 0x77]); s.cmd(0x06, 0xEE, '変更前が違う（testmem[1] は 22）')
    s.cmd(0x01, 0x00, '入力欄を消す')
    s.bytes_([0x22, 0x99, 0x33]); s.cmd(0x06, 0xEC, '個数が奇数')
    s.cmd(0x01, 0x00, '入力欄を消す')
    s.bytes_(le(tm + 32)); s.cmd(0x02, 0xAD, 'アドレスを testmem+32 に')
    s.bytes_([0xDE, 0xAD, 0xBE, 0xEF]); s.cmd(0x05, 0x0A, '0 の所に書く'); mem[32:36] = b'\xDE\xAD\xBE\xEF'
    s.bytes_(le(tm + 32)); s.cmd(0x02, 0xAD, 'アドレスを testmem+32 に戻す')
    s.bytes_([0x01]); s.cmd(0x05, 0xEE, '0 でない所には書かない')
    s.cmd(0x01, 0x00, '入力欄を消す')
    s.bytes_(le(tm)); s.cmd(0x02, 0xAD, 'アドレスを testmem に')
    s.bytes_(le(40)); s.cmd(0x07, 0x4A, 'ハッシュ 40 バイト', None)
    hash_at = max(s.expect)
    s.bytes_(le(tm + 48)); s.cmd(0x02, 0xAD, 'アドレスを testmem+48 に')
    s.bytes_(le(tm) + le(8)); s.cmd(0x09, 0xC0, '写す testmem → testmem+48（8 バイト）')
    s.bytes_(le(add4)); s.cmd(0x02, 0xAD, 'アドレスを add4 に')
    s.bytes_(le(0x10) + le(0x200) + le(0x3000) + le(0x40000)); s.cmd(0x08, 0xCA, '呼ぶ add4', (0x10 + 0x200 + 0x3000 + 0x40000 + 0x1000) & 0xFFFFFF)
    s.bytes_(le(0x08000000)); s.cmd(0x02, 0xAD, 'アドレスを ROM に')
    s.bytes_([0x01]); s.cmd(0x05, 0xEA, 'ROM には書かない')
    s.cmd(0x01, 0x00, '入力欄を消す')
    s.bytes_(list(range(0x40, 0x50))); s.byte(0x50)
    s.expect[len(s.rows) - 1] = (0xBF, None, '入力欄が 16 を超えた')
    s.cmd(0x01, 0x00, '入力欄を消す')
    s.raw(RT | LT, '逆向きの十字キー', 0xE0)
    s.cmd(0x7F, 0xEB, '知らないコマンド')
    s.cmd(0x03, 0x00, '次のページ')
    s.cmd(0x00, None, '終わる')
    mem[48:56] = mem[0:8]
    s.expect[hash_at] = (0x4A, fnv(bytes(mem[0:40])) & 0xFFFFFF, 'ハッシュ 40 バイト')
    return s, mem


def build_rom(binpath):
    (B / 'hexbin.s').write_text(f'.section .rodata.zz\n.global hexpad_bin\n.global hexpad_bin_end\n.align 2\nhexpad_bin:\n.incbin "{binpath.as_posix()}"\nhexpad_bin_end:\n')
    objs = []
    for src in [H / 'crt0.s', B / 'hexbin.s']:
        o = B / (src.stem + '.o'); rh.tool('as', '-mcpu=arm7tdmi', '-o', o, src); objs.append(o)
    o = B / 'harness2.o'
    rh.tool('gcc', '-mcpu=arm7tdmi', '-mthumb', '-O1', '-ffreestanding', '-nostdlib', '-fno-builtin', '-I', B, '-c', '-o', o, H / 'harness2.c')
    objs.append(o)
    elf = B / 'harness2.elf'
    rh.tool('ld', '-T', H / 'link.ld', '-o', elf, *objs)
    rh.tool('objcopy', '-O', 'binary', elf, B / 'harness2.gba')
    syms = {}
    for line in rh.tool('nm', elf).splitlines():
        a, _, n = line.split()
        syms[n] = int(a, 16)
    return syms


def main():
    B.mkdir(exist_ok=True)
    names = ['AddWindow', 'FillWindowPixelBuffer', 'AddTextPrinterParameterized3', 'ReadKeys', 'RemoveWindow',
             'CopyBgTilemapBufferToVram']
    # 1 回目: 台本の長さは値によらないので、仮の値で組んでアドレスを決める
    s0, _ = make_script(0x02000000, 0x08000000)
    (B / 'script2.h').write_text(s0.header())
    dummy = B / 'dummy.bin'; dummy.write_bytes(b'\x00' * 4)
    s1 = build_rom(dummy)
    hs = {n: s1[n] | 1 for n in names}
    hs['gMain'] = s1['fakeMain']; hs['BG0_MAP'] = 0x0600F800
    hs['PLTT_U'] = s1['fakePlttU']; hs['PLTT_F'] = s1['fakePlttF']
    json.dump(hs, open(B / 'harness_syms.json', 'w'))
    build_hexpad.build(dict(build_hexpad.TILES, **hs), 'harness', build_hexpad.SRC2, flat=True)
    script, mem = make_script(s1['testmem'], s1['add4'] | 1)
    (B / 'script2.h').write_text(script.header())
    s2 = build_rom(B / 'hexpad2_harness.bin')
    assert all(s2[n] == s1[n] for n in names + ['fakeMain', 'testmem', 'add4', 'fakePlttU', 'fakePlttF']), '代役のアドレスが 2 回目で変わった'
    n = len(script.rows)
    mg = subprocess.Popen([str(MGBA), '-g', str(B / 'harness2.gba')], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        time.sleep(2.0)
        res, tm = s2['result'], s2['testmem']
        cmds = ['set pagination off', 'target remote tcp:127.0.0.1:2345', f'break *{s2["harness_done"]:#x}', 'continue',
                f'x/13wx {res:#x}', f'x/{n}wx {res + 52:#x}', f'x/64bx {tm:#x}', 'kill', 'quit']
        args = [str(TC / 'arm-none-eabi-gdb.exe'), '-batch', '-nx']
        for c in cmds: args += ['-ex', c]
        rr = subprocess.run(args, capture_output=True, text=True, timeout=120)
        out = rr.stdout + '\n--stderr--\n' + rr.stderr
    finally:
        mg.kill()
    (B / 'gdb_out2.txt').write_text(out)
    words = [int(x, 16) for x in re.findall(r'0x[0-9a-f]+', '\n'.join(l.split(':', 1)[1] for l in out.splitlines() if re.match(r'^0x[0-9a-f]+:', l)))]
    r = dict(zip(['magic', 'done', 'addWindow', 'fill', 'prints', 'removeWin', 'removeArg', 'copyBg', 'copyArg', 'frames', 'ret', 'calls', 'pal'], words[:13]))
    st = words[13:13 + n]; got = bytes(words[13 + n:13 + n + 64])
    return r, st, got, script, mem


def check():
    r, st, got, script, mem = main()
    errs = []
    if r.get('magic') != 0x48504144: errs.append(f'結果の欄が読めない {r}')   # done は止めた位置（harness_done の入口）ではまだ 0
    if r.get('ret') != 0: errs.append(f"戻り値 {r.get('ret')}")
    if (r.get('addWindow'), r.get('fill'), r.get('prints')) != (1, 0, 0): errs.append(f'窓の準備 {r}')
    if (r.get('removeWin'), r.get('removeArg'), r.get('copyBg'), r.get('copyArg')) != (1, 0, 1, 0): errs.append(f'終わり方 {r}')
    if r.get('pal') != 7: errs.append(f"色の表 {r.get('pal'):#x}（7 = 3 か所に 16 色が入り、終わった後に元に戻った）")
    if r.get('calls') != 1: errs.append(f"add4 を呼んだ回数 {r.get('calls')}")
    if r.get('frames', 0) > 20000: errs.append('台本が尽きてから終わった（終わるコマンドが効いていない）')
    for i, (res, val, what) in sorted(script.expect.items()):
        if res is None: continue
        g = st[i]
        if g >> 24 != res: errs.append(f'{what}: 結果 {g >> 24:02X}（{res:02X} のはず）')
        if val is not None and g & 0xFFFFFF != val: errs.append(f'{what}: 値 {g & 0xFFFFFF:06X}（{val:06X} のはず）')
        print(f'{i:4d} {what}: 結果 {g >> 24:02X} 値 {g & 0xFFFFFF:06X}')
    if got != bytes(mem): errs.append(f'testmem\n    実際 {got.hex()}\n    予定 {bytes(mem).hex()}')
    print('フレーム', r.get('frames'))
    return errs


if __name__ == '__main__':
    errs = check()
    print('合格' if not errs else '不合格:\n  ' + '\n  '.join(errs))
    sys.exit(1 if errs else 0)
