import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent / 'tools' / 'installer'), str(HERE.parent / 'tools' / 'analysis')]
import pokemon as P  # noqa: E402
import savefile  # noqa: E402

SAV = HERE.parents[1] / 'data' / 'research' / 'save' / 'switch_jp_fr_74-20.sav'
TID, SID = 36768, 59891


def test_roundtrip_made():
    raw = P.make(25, 10, TID, SID, nature=3, shiny=True, moves=[84, 45, 0, 0], pp=[30, 40, 0, 0])
    d = P.decode(raw)
    assert d['ok'] and d['species'] == 25
    assert P.nature_of(d['pid']) == 3 and P.is_shiny(d['pid'], TID, SID)
    assert d['exp'] == 1000 and d['moves'][:2] == [84, 45]
    assert P.encode(d) == raw


def test_exp_curves():
    assert P.exp_for(100) == 1000000
    assert P.exp_for(100, 'SLOW') == 1250000
    assert P.exp_for(100, 'FAST') == 800000
    assert P.exp_for(100, 'MEDIUM_SLOW') == 1059860
    assert P.exp_for(1) == 1


def test_real_save():
    """本物のセーブで、暗号・検査値・詰め物まで含めて元通りに作り直せること"""
    if not SAV.exists():
        return
    buf = SAV.read_bytes()
    st = savefile.storage(buf)
    sb1 = savefile.save_block1(buf)
    mons = [sb1[0x38:0x38 + 80]] + [st[4 + 80 * i:4 + 80 * (i + 1)] for i in range(14 * 30)]
    n = 0
    for raw in mons:
        if len(raw) < 80 or raw == bytes(80):
            continue
        d = P.decode(raw)
        if d['species'] == 0:
            continue
        n += 1
        assert d['ok'], f'検査値が合わない {d["pid"]:08X}'
        assert P.encode(d) == raw, f'作り直すと違う {d["pid"]:08X}'
    assert n >= 30, f'ポケモンが {n} 匹しか見つからない'
