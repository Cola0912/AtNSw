"""ROM の種族表（gBaseStats）を読む。

switch_jp_fr の gBaseStats は 0x0820AA94（フシギダネの数値で探して確かめた）。
1 件 28 バイト。番号は**内部の種族番号**で、全国図鑑の番号とは別
（例: ヤミラミは全国 302 だが内部 322、ヌケニンは全国 292 だが内部 303）。
"""
import sys
from pathlib import Path

GAME = Path(__file__).resolve().parents[3]
ROM = GAME / 'data' / 'research' / 'rom' / 'switch_jp_fr.gba'
BASE_STATS = 0x0820AA94
ENTRY = 28
CURVES = ('MEDIUM_FAST', 'ERRATIC', 'FLUCTUATING', 'MEDIUM_SLOW', 'FAST', 'SLOW')
TYPES = ('ノーマル', 'かくとう', 'ひこう', 'どく', 'じめん', 'いわ', 'むし', 'ゴースト', 'はがね',
         '???', 'ほのお', 'みず', 'くさ', 'でんき', 'エスパー', 'こおり', 'ドラゴン', 'あく')

_ROM = None


def rom():
    global _ROM
    if _ROM is None:
        _ROM = ROM.read_bytes()
    return _ROM


def entry(species):
    o = BASE_STATS - 0x08000000 + species * ENTRY
    return rom()[o:o + ENTRY]


def base(species):
    e = entry(species)
    return {
        'stats': list(e[0:6]),                 # HP 攻撃 防御 素早さ 特攻 特防
        'types': (e[6], e[7]),
        'catch_rate': e[8], 'exp_yield': e[9],
        'gender': e[0x10], 'friendship': e[0x12],
        'curve': CURVES[e[0x13]] if e[0x13] < len(CURVES) else 'MEDIUM_FAST',
        'abilities': (e[0x16], e[0x17]),
    }


def find(stats, types=None):
    """数値（と型）から内部の種族番号を探す。資料の数値と突き合わせるとき用。"""
    want = bytes(stats) + (bytes(types) if types else b'')
    return [i for i in range(412) if entry(i)[:len(want)] == want]


if __name__ == '__main__':
    for s in map(int, sys.argv[1:] or ['322', '303']):
        b = base(s)
        print(s, b, TYPES[b['types'][0]], TYPES[b['types'][1]])
