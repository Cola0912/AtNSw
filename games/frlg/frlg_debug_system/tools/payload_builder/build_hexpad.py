"""hexpad.s を組み立てて、置き場所に依存しないバイト列（.bin）と一覧（.lst）を作る。

  python build_hexpad.py --profile switch_jp_fr     # 実機用（profile.json のアドレス）
  python build_hexpad.py --harness                  # 試験用 ROM 用（tests/harness のスタブのアドレス）
出力は build/ 以下（git に入れない）。
"""
import argparse
import hashlib
import json
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TC = ROOT.parents[2] / 'external' / 'toolchains' / 'armgnu' / 'bin'
SRC = ROOT / 'src' / 'ram_writer' / 'hexpad.s'
OUT = ROOT / 'build'
B_OFFSET = 0xE18 - 0xB20   # 前半 SB2+0xB20、後半 SB2+0xE18
A_MAX = 0xC98 - 0xB20      # flag3 の完成版エディタ（SB2+0xC98）の手前まで
B_MAX = 0xF20 - 0xE18      # 暗号の鍵（SB2+0xF20）の手前まで

TILES = {'TILE_N': 0xF0A0, 'TILE_R': 0xF0B1, 'TILE_BLANK': 0xF09F, 'BG0_MAP': 0x0600F800}
ROM_NAMES = ['AddWindow', 'FillWindowPixelBuffer', 'AddTextPrinterParameterized3', 'ReadKeys', 'RemoveWindow',
             'CopyBgTilemapBufferToVram']


def profile_syms(name):
    p = json.load(open(ROOT / 'profiles' / name / 'profile.json', encoding='utf-8'))
    syms = dict(TILES)
    for n in ROM_NAMES:
        e = p['rom'].get(n)
        if not e:
            raise SystemExit(f'{name}: {n} のアドレスがプロファイルに無い')
        syms[n] = int(e['addr'], 16)
    syms['gMain'] = int(p['gMain']['addr'], 16)
    return syms


def harness_syms():
    m = json.load(open(ROOT / 'build' / 'harness_syms.json'))
    return dict(TILES, **{k: m[k] for k in ROM_NAMES + ['gMain', 'BG0_MAP']})


def build(syms, tag):
    OUT.mkdir(exist_ok=True)
    obj = OUT / f'hexpad_{tag}.o'; elf = OUT / f'hexpad_{tag}.elf'; bin_ = OUT / f'hexpad_{tag}.bin'
    defs = []
    for k, v in syms.items():
        defs += ['--defsym', f'{k}={v:#x}']
    subprocess.run([str(TC / 'arm-none-eabi-as.exe'), '-mcpu=arm7tdmi', '-mthumb', *defs, '-o', str(obj), str(SRC)], check=True)
    # 前半を 0、後半を B_OFFSET に置く（SB2+0xB20 と SB2+0xE18 の差）
    lds = OUT / 'hexpad.ld'
    lds.write_text(f'SECTIONS {{ .hp_a 0 : {{ *(.hp_a) }} .hp_b {B_OFFSET:#x} : {{ *(.hp_b) }} }}\n')
    subprocess.run([str(TC / 'arm-none-eabi-ld.exe'), '-T', str(lds), '-e', 'hexpad', '-o', str(elf), str(obj)], check=True)
    subprocess.run([str(TC / 'arm-none-eabi-objcopy.exe'), '-O', 'binary', str(elf), str(bin_)], check=True)
    hdr = subprocess.run([str(TC / 'arm-none-eabi-objdump.exe'), '-h', str(elf)], check=True, capture_output=True, text=True).stdout
    sizes = {m[0]: int(m[1], 16) for m in re.findall(r'\s(\.hp_[ab])\s+([0-9a-f]+)', hdr)}
    if sizes['.hp_a'] > A_MAX or sizes['.hp_b'] > B_MAX:
        raise SystemExit(f'大きすぎる: 前半 {sizes[".hp_a"]}/{A_MAX} 後半 {sizes[".hp_b"]}/{B_MAX}')
    print(f'前半 {sizes[".hp_a"]}/{A_MAX} バイト、後半 {sizes[".hp_b"]}/{B_MAX} バイト')
    lst = subprocess.run([str(TC / 'arm-none-eabi-objdump.exe'), '-d', str(elf)], check=True, capture_output=True, text=True).stdout
    (OUT / f'hexpad_{tag}.lst').write_text(lst, encoding='utf-8')
    b = bin_.read_bytes()
    print(f'{bin_.name}: {len(b)} バイト sha256 {hashlib.sha256(b).hexdigest()[:16]}')
    return b


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('--profile'); ap.add_argument('--harness', action='store_true')
    a = ap.parse_args()
    if a.harness:
        build(harness_syms(), 'harness')
    else:
        build(profile_syms(a.profile or 'switch_jp_fr'), a.profile or 'switch_jp_fr')
