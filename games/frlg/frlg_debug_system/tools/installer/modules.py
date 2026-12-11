"""モジュール台帳とキャッシュ（優先順位 4）。

RAM に同じものが残っていれば送り直さない。起動の前に毎回ぜんぶ確かめる:
  ID / 版 / 大きさ / ハッシュ / 置き場 / いまのゲームの状態 / ほかのモジュールとの重なり

「RAM に残っている」ことと「そこを安全に押さえてある」ことは別物として扱う。
置き場は docs/bootloader.md の区画（A/B/C/D）だけを使い、区画の外や重なる置き方は拒否する。
"""
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(Path(__file__).parent)]
from dump_rom import fnv  # noqa: E402

# 安全と確かめた窓（docs/ewram_free.md）。ここから外には置かない
WINDOW = (0x0203A180, 0x0203A980)
AREAS = {
    'A': (0x0203A180, 512),      # Stage 2 の実行領域（stage1 の受信バッファ）
    'B': (0x0203A380, 512),      # 受信バッファ（仮置き場）
    'AB': (0x0203A180, 1024),    # A+B をまとめて使う（hexpad v2 の 992 バイトなど）
    'C': (0x0203A580, 384),      # 帯・試験用の stage1 置き場（344 バイト）
    'D': (0x0203A700, 608),      # module の実行領域
    'H': (0x0203A960, 32),       # キャッシュの札（stage1 が入口で見る。20 バイト使う）
}


CACHE_MAGIC = 0x3143414D        # 'MAC1'


def card(mod_addr, data, vlen=None, vhash=None):
    """キャッシュの札 20 バイト（目印・大きさ・照合する長さ・その範囲のハッシュ・番地）

    vlen を指げると、module の先頭 vlen バイトだけを照合する（自分で書き換える部分を外すため）。
    vhash を渡すと、その値をそのまま使う（実機の RAM から取ったハッシュを入れる用）。"""
    import struct
    data = bytes(data)
    vlen = len(data) if vlen is None else vlen
    h = fnv(data[:vlen]) if vhash is None else vhash
    return struct.pack('<IIIII', CACHE_MAGIC, len(data), vlen, h, mod_addr)


def no_card():
    return bytes(20)


def overlaps(area, other):
    a1, n1 = AREAS[area]
    a2, n2 = AREAS[other]
    return a1 < a2 + n2 and a2 < a1 + n1


class Conflict(Exception):
    pass


def area_of(addr, size):
    for k, (a, n) in AREAS.items():
        if a <= addr and addr + size <= a + n:
            return k
    return None


class Module:
    """1 つのモジュール。code は組み立て済みの機械語"""

    def __init__(self, mid, version, code, area, entry_off=0, note=''):
        self.id = mid
        self.version = version
        self.code = bytes(code)
        self.area = area
        self.entry_off = entry_off
        self.note = note
        self.addr = AREAS[area][0]

    @property
    def size(self):
        return len(self.code)

    @property
    def hash(self):
        return fnv(self.code)

    @property
    def entry(self):
        return self.addr + self.entry_off

    def fits(self):
        a, n = AREAS[self.area]
        return self.size <= n

    def __repr__(self):
        return f'<{self.id} v{self.version} {self.size}B {self.addr:08X} 区画{self.area}>'


class Registry:
    """いま RAM に何が載っているかの台帳（PC 側が持つ。実機の中身で必ず確かめ直す）"""

    def __init__(self):
        self.loaded = {}        # area -> (module, 載せた時刻)

    def occupant(self, area):
        return self.loaded.get(area, (None, 0))[0]

    def check(self, h, mod):
        """RAM の中身を見て、そのまま使えるか調べる。(使える?, 理由)"""
        if not mod.fits():
            raise Conflict(f'{mod.id} は区画 {mod.area}（{AREAS[mod.area][1]} バイト）に入らない')
        if area_of(mod.addr, mod.size) != mod.area:
            raise Conflict(f'{mod.id} の置き場が区画の外にはみ出す')
        for k in list(self.loaded):
            if k != mod.area and overlaps(mod.area, k):
                other = self.loaded[k][0]
                return False, f'区画 {mod.area} は {k} の {other.id} と重なる（先に外す）'
        cur = self.occupant(mod.area)
        if cur is not None and cur.id != mod.id:
            return False, f'区画 {mod.area} には {cur.id} が載っている（入れ替える）'
        if cur is not None and (cur.version, cur.hash) != (mod.version, mod.hash):
            return False, f'{mod.id} の版が違う（RAM v{cur.version} → v{mod.version}）'
        got = h.hash(mod.addr, mod.size)
        if got != mod.hash:
            return False, f'ハッシュが違う（実機 {got:08X} / 手元 {mod.hash:08X}）'
        return True, 'そのまま使える'

    def ensure(self, io, h, mod, send, log=print):
        """必要なら送る。send は fastio.send（または同じ形の関数）"""
        ok, why = self.check(h, mod)
        if ok:
            log(f'{mod.id} v{mod.version} は RAM に残っている（再送しない）')
        else:
            log(f'{mod.id} v{mod.version} を送る: {why}')
            send(io, h, mod.addr, mod.code, log=log)
            got = h.hash(mod.addr, mod.size)
            if got != mod.hash:
                raise Conflict(f'{mod.id} のハッシュが合わない（{got:08X}）')
        self.loaded[mod.area] = (mod, time.time())
        return mod.entry

    def drop(self, area):
        self.loaded.pop(area, None)

    def table(self):
        rows = []
        for k in ('A', 'B', 'AB', 'C', 'D'):
            a, n = AREAS[k]
            m = self.occupant(k)
            rows.append((k, a, n, m.id if m else '—', f'v{m.version}' if m else '',
                         m.size if m else 0))
        return rows


def catalog(build_v2=True):
    """今あるモジュールの一覧（置き場つき）"""
    import install_fastboot as FB
    import install_stage1 as S1          # noqa: F401  （stage1 はセーブ側なので台帳には入れない）
    out = {}
    out['fastboot'] = Module('fastboot', 1,
                             FB.build(base=AREAS['A'][0], auto_stage=AREAS['B'][0],
                                      auto_size=AREAS['B'][1], tag='cat'), 'A',
                             note='二段目。module を受け取って検証して写して呼ぶ')
    if build_v2:
        v2 = (ROOT / 'build' / 'hexpad2_switch_jp_fr.bin').read_bytes()
        out['hexpad2'] = Module('hexpad2', 2, v2, 'AB', note='画面つきのメモリエディタ（992）')
    dense = ROOT / 'build' / 'dense_switch_jp_fr.bin'
    if dense.exists():
        out['dense'] = Module('dense', 1, dense.read_bytes(), 'B', note='簡易エディタ（368）')
    return out
