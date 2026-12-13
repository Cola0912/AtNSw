"""初代（赤・緑）の ROM を確かめる。中身はどこにも送らず、ハッシュとヘッダだけを表示する。

  python frlg_debug_system/tools/red_event/identify_rom.py [ROM ...]

引数を省くと F:\\AutoNSW\\実機データ\\Game Boy の赤・緑を見る。pokegreen の roms.sha1 と比べる。
"""
import hashlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[5]
DEFAULT = [ROOT / '実機データ' / 'Game Boy' / 'Pokémon Red.gb', ROOT / '実機データ' / 'Game Boy' / 'Pokémon Green.GB']
KNOWN = {   # pokegreen（Narishma-gb）の roms.sha1
    'ef74c79cded14204ac79e77f4964d9cb25003120': '日本語 赤 V1.1（pokered11.gb）',
    '4b97cd44aa3f0dd290bfe7b3ac17b7bd8270897b': '日本語 緑 V1.1（pokegreen11.gb）',
}
SHA1_FILE = ROOT / 'external' / 'ref' / 'pokegreen' / 'roms.sha1'


def known():
    k = dict(KNOWN)
    if SHA1_FILE.exists():
        for line in SHA1_FILE.read_text(encoding='utf-8').splitlines():
            parts = line.split()
            if len(parts) == 2:
                k.setdefault(parts[0].lower(), parts[1].lstrip('*'))
    return k


def identify(path):
    b = Path(path).read_bytes()
    title = b[0x134:0x144].split(b'\x00')[0].decode('ascii', 'replace')
    sha1 = hashlib.sha1(b).hexdigest()
    return {'path': str(path), 'size': len(b), 'title': title, 'dest': b[0x14A], 'version': b[0x14C],
            'sha1': sha1, 'sha256': hashlib.sha256(b).hexdigest(), 'match': known().get(sha1)}


def main(paths):
    ok = True
    for p in paths or DEFAULT:
        if not Path(p).exists():
            print(f'見つからない: {p}'); ok = False; continue
        r = identify(p)
        print(f'{r["path"]}\n  {r["size"]} バイト／タイトル {r["title"]}／仕向け {r["dest"]}（0 は日本）／版 {r["version"]}')
        print(f'  SHA-1 {r["sha1"]}\n  SHA-256 {r["sha256"]}')
        print(f'  対応: {r["match"] or "分からない（pokegreen の対応版ではない）"}')
        ok = ok and r['match'] is not None
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
