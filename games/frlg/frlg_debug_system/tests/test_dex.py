import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent / 'tools' / 'installer'), str(HERE.parent / 'tools' / 'analysis')]
import dex  # noqa: E402
import savefile  # noqa: E402

SAV = HERE.parents[1] / 'data' / 'research' / 'save' / 'switch_jp_fr_74-20.sav'


def test_bit_of():
    assert dex.bit_of(1) == (0, 1)
    assert dex.bit_of(8) == (0, 0x80)
    assert dex.bit_of(9) == (1, 1)
    assert dex.bit_of(386) == (48, 2)


def test_offsets_against_real_save():
    if not SAV.exists():
        return
    buf = SAV.read_bytes()
    sb1, sb2 = savefile.save_block1(buf), savefile.save_block2(buf)
    assert sb2[dex.DEX + 2] == 0xDA, '全国図鑑の合図が違う'
    seen = sb2[dex.SEEN:dex.SEEN + dex.FLAGS]
    assert sb1[dex.SEEN1:dex.SEEN1 + dex.FLAGS] == seen, '見た の控え 1 が合わない'
    assert sb1[dex.SEEN2:dex.SEEN2 + dex.FLAGS] == seen, '見た の控え 2 が合わない'
    owned = sb2[dex.OWNED:dex.OWNED + dex.FLAGS]
    for i in range(dex.FLAGS):          # 捕まえた は 見た の部分集合
        assert owned[i] & ~seen[i] == 0, f'{i} バイト目で 捕まえた が 見た を超えている'
    n_owned = sum(bin(b).count('1') for b in owned)
    n_seen = sum(bin(b).count('1') for b in seen)
    assert 0 < n_owned < n_seen <= 386, (n_owned, n_seen)
