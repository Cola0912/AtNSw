"""初代（ゲームボーイ）の曲を、FRLG の音の仕組み（m4a）の GB 音源の曲に変える。

GBA にはゲームボーイと同じ音の回路（矩形波 2・波形メモリ 1・雑音 1）が入っていて、m4a はそれを「CGB の音色」として
鳴らせる。初代の曲の命令（音の高さ・長さ・音量と減衰・デューティ比・波形・ビブラート）を、m4a の命令と
CGB の音色に 1 つずつ置き換える。音の回路が同じなので、音色はほぼ初代のまま鳴る。

曲の中身は手もとの初代 ROM から読む（リポジトリには入れない）。曲の頭は、ch1 の最初の命令の並びで探す。

確かさ:
  - 命令の形と意味: pokered（audio/engine_2.asm、macros/scripts/audio.asm）を読んだ（資料）
  - 音の高さ: 初代はオクターブ n の C が MIDI 36 + 12(n-1)。m4a の MidiKeyToCgbFreq も key 36 = 同じレジスタ値（資料）
  - 長さ: 初代は「長さ × note_type の速さ × tempo / 256」フレーム。m4a の 1 tick を「速さ 1」に合わせる
    （TEMPO = 150 × 256 / tempo / 2。112 なら 171 で、0.3% 遅い）（推定）
  - 減衰: 初代の note_type の減衰は NRx2 のハードの減衰。m4a の CGB 音色も attack 0・decay = 減衰 で同じ値を NRx2 に書く（資料）
  - 音量: m4a の envelopeGoal =（左＋右の音量）/ 16。VOL 127・中央で velocity ≒ 8 × 音量 + 4（推定。エミュで確かめる）
  - ビブラートと perfect pitch はおおよそ（推定）
"""
import struct

SONGS = {
    # 最後のライバル戦（初代のチャンピオン戦）: ch1 の頭の並び（tempo 112・volume 7,7・duty 3・vibrato 6,3,4・…）
    'final_battle': bytes.fromhex('ED0070F077EC03EA0634E8DCB2E560506070'),
    # ジムリーダーに勝った（初代では最後のライバルに勝ったときもこれ）: tempo 112・volume 7,7・duty 3・vibrato 18,3,1・…
    'defeated_gym_leader': bytes.fromhex('ED0070F077EC03EA1231E8ED0070DCA6E425'),
}
WAVE0 = bytes.fromhex('02468ACEFFFEEDDCCBA9876544332211')   # 波形の表の 1 つ目（wave0）

CLOCK = list(range(25)) + [28, 30, 32, 36, 40, 42, 44, 48, 52, 54, 56, 60, 64, 66, 68, 72, 76, 78, 80, 84, 88, 90, 92, 96]

# m4a の命令
FINE, GOTO, PATT, PEND, TEMPO, KEYSH, VOICE, VOL, PAN = 0xB1, 0xB2, 0xB3, 0xB4, 0xBB, 0xBC, 0xBD, 0xBE, 0xBF
LFOS, LFODL, MOD, MODT, TUNE, EOT, TIE = 0xC2, 0xC3, 0xC4, 0xC5, 0xC8, 0xCE, 0xCF


def gb_addr(bank, a):
    return bank * 0x4000 + (a - 0x4000) if a >= 0x4000 else a


def find_song(rom, name):
    """曲の頭（ch1〜ch3 の ROM 上の位置）と、波形の表の位置を返す。"""
    i = rom.find(SONGS[name])
    if i < 0:
        raise ValueError(f'初代 ROM に曲 {name} が見つからない')
    bank = i // 0x4000
    lo = (0x4000 + i % 0x4000).to_bytes(2, 'little')
    h = rom.find(b'\x80' + lo, bank * 0x4000, bank * 0x4000 + 0x4000)
    if h < 0:
        raise ValueError('曲の見出しが見つからない')
    chans = []
    count = (rom[h] >> 6) + 1            # 1 つ目の上位 2 ビット = ch の数 - 1
    for k in range(count):
        p = h + 3 * k
        a = struct.unpack_from('<H', rom, p + 1)[0]
        chans.append((rom[p] & 0x0F, gb_addr(bank, a)))
    w = rom.find(WAVE0, bank * 0x4000, bank * 0x4000 + 0x4000)
    if w < 0:
        raise ValueError('波形の表が見つからない')
    waves = [rom[w + 16 * k: w + 16 * k + 16] for k in range(5)]
    return bank, chans, waves


class Voices:
    def __init__(self):
        self.list = []

    def get(self, key):
        if key not in self.list:
            self.list.append(key)
        return self.list.index(key)

    def blob(self, wave_addrs):
        out = b''
        for kind, a, b in self.list:
            if kind in (1, 2):                   # 矩形波。a = デューティ比、b = 減衰（負は増加）
                if b > 0:
                    env = (0, b, 0, 0)
                elif b == 0:
                    env = (0, 0, 15, 0)
                else:
                    env = (-b, 0, 15, 0)
                out += bytes([kind, 60, 0, 0x08 if kind == 1 else 0]) + struct.pack('<I', a & 3) + bytes(env)
            else:                                # 波形メモリ。a = 波形の番号
                out += bytes([3, 60, 0, 0]) + struct.pack('<I', wave_addrs[a]) + bytes((0, 0, 15, 0))
        return out


class Track:
    """1 つの ch を m4a の命令に変える。呼び出し（sound_call）は、入るときの状態ごとに 1 つの PATT にする。"""

    def __init__(self, rom, bank, ch, start, voices, song, unit):
        self.rom, self.bank, self.ch, self.voices, self.song = rom, bank, ch, voices, song
        self.unit = unit          # 1 tick = note_type の速さ unit 個分
        self.start = start
        self.st = dict(oct=4, speed=12, vol=15, fade=0, duty=2, wave=0, pp=False, vib=None, tempo=None)
        self.pats = {}           # (addr, 状態) -> (番号, 出口の状態)
        self.pat_code = []       # 番号 -> bytes（中の PATT・GOTO の番地は後で埋める）
        self.notes = 0

    # ---------------------------------------------------------------- 状態
    def key_state(self):
        s = self.st
        return (s['oct'], s['speed'], s['vol'], s['fade'], s['duty'], s['wave'], s['pp'], s['vib'], s['tempo'])

    def voice_index(self):
        s = self.st
        if self.ch == 2:
            return self.voices.get((3, s['wave'], 0))
        return self.voices.get((1 if self.ch == 0 else 2, s['duty'], s['fade']))

    def velocity(self):
        s = self.st
        if self.ch == 2:
            return {0: 0, 1: 124, 2: 68, 3: 36}[s['vol'] & 3]
        return min(127, s['vol'] * 8 + 4) if s['vol'] else 0

    # ---------------------------------------------------------------- 書き出し
    def convert(self):
        """ch 全体を変える。戻り値: (本体, [パターン])。番地は ('P', 番号) か ('L', 本体の中の位置) の印で残す。"""
        body = Emit()
        self.emit_state(body, first=True)
        self.walk(self.start, body, top=True)
        return body, self.pat_code

    def emit_state(self, e, first=False):
        s = self.st
        if first:                 # MPlayStart のあとは PAN 中央・MODT 0（音の高さ）・TUNE 0・MOD 0。VOL だけ 64 なので書く
            e.cmd(VOL, 127)
        e.cmd(VOICE, self.voice_index())
        if s['pp'] or not first:
            e.cmd(TUNE, 64 + (4 if s['pp'] else 0))
        if first and not s['vib']:
            return
        if s['vib']:
            d, depth, rate = s['vib']
            frame = (s['tempo'] or 112) * self.unit / 256.0   # 1 tick のフレーム数
            e.cmd(LFODL, min(255, round(d / frame)))
            e.cmd(LFOS, max(1, min(127, round(256 / (2 * (rate + 1) / frame)))))
            e.cmd(MOD, max(1, round(depth * 6.9 / 2 / 6.25)))
        else:
            e.cmd(MOD, 0)

    def walk(self, addr, e, top):
        """addr から ret（パターンの中）か、ch の終わりまで。top のときは無限ループを GOTO にする。"""
        rom = self.rom
        loop_cnt = 1
        seen = {}                 # 無限ループの行き先: (addr, 状態) -> 本体の中の位置
        targets = self.loop_targets() if top else set()
        pc = addr
        while True:
            if pc in targets:
                e.key = e.vel = None  # GOTO で戻ってきたときの key・velocity は分からないので、省かない
                seen.setdefault((pc, self.key_state()), len(e.b))
            c = rom[pc]
            if c < 0xC0:          # 音
                pitch, ln = c >> 4, (c & 15) + 1
                self.note(e, 24 + 12 * self.st['oct'] + pitch, self.ticks(ln))
                pc += 1
            elif c < 0xD0:        # 休み
                e.wait_ticks(self.ticks((c & 15) + 1))
                pc += 1
            elif c < 0xE0:        # note_type
                s = self.st
                s['speed'] = c & 15
                v = rom[pc + 1]
                if self.ch == 2:
                    s['vol'], s['wave'] = v >> 4, v & 15
                else:
                    s['vol'] = v >> 4
                    f = v & 15
                    s['fade'] = -(f & 7) if f & 8 else f
                pc += 2
                e.voice(self.voice_index())
            elif c < 0xE8:        # octave
                self.st['oct'] = 8 - (c & 7)
                pc += 1
            elif c == 0xE8:
                self.st['pp'] = not self.st['pp']
                e.cmd(TUNE, 64 + (4 if self.st['pp'] else 0))
                pc += 1
            elif c == 0xEA:       # vibrato
                d, x = rom[pc + 1], rom[pc + 2]
                self.st['vib'] = (d, x >> 4, x & 15)
                self.emit_state(e)
                pc += 3
            elif c == 0xEB:       # pitch_slide（この曲では使わない）
                pc += 3
            elif c == 0xEC:
                self.st['duty'] = rom[pc + 1] & 3
                e.voice(self.voice_index())
                pc += 2
            elif c == 0xED:
                t = rom[pc + 1] << 8 | rom[pc + 2]
                self.st['tempo'] = t
                self.song['tempo'] = self.song.get('tempo') or t
                e.cmd(TEMPO, max(1, min(255, round(150 * 256 / (t * self.unit) / 2))))
                pc += 3
            elif c in (0xEE, 0xEF, 0xF0, 0xFC):
                pc += 2
            elif c == 0xFD:       # sound_call
                a = gb_addr(self.bank, struct.unpack_from('<H', rom, pc + 1)[0])
                self.call(e, a)
                pc += 3
            elif c == 0xFE:       # sound_loop
                n = rom[pc + 1]
                a = gb_addr(self.bank, struct.unpack_from('<H', rom, pc + 2)[0])
                if n == 0:
                    if not top:
                        raise ValueError('パターンの中の無限ループ')
                    k = (a, self.key_state())
                    if k in seen:
                        e.goto(('L', seen[k]))
                        return
                    pc = a        # 状態が違う: もう一巡変える
                    continue
                if loop_cnt != n:
                    loop_cnt += 1
                    pc = a
                else:
                    loop_cnt = 1
                    pc += 4
            elif c == 0xFF:
                if top:
                    e.raw(bytes([FINE]))
                else:
                    e.raw(bytes([PEND]))
                return
            else:
                pc += 1

    def ticks(self, ln):
        t = ln * self.st['speed']
        if t % self.unit:
            raise ValueError(f'長さ {t} が {self.unit} で割り切れない')
        return t // self.unit

    def loop_targets(self):
        """ch の本体を頭から順に読み、無限ループ（sound_loop 0）の行き先を集める。"""
        rom, pc, out = self.rom, self.start, set()
        size = {0xD: 2, 0xEA: 3, 0xEB: 3, 0xEC: 2, 0xED: 3, 0xEE: 2, 0xEF: 2, 0xF0: 2, 0xFC: 2, 0xFD: 3, 0xFE: 4}
        for _ in range(20000):
            c = rom[pc]
            if c == 0xFF:
                break
            if c == 0xFE and rom[pc + 1] == 0:
                out.add(gb_addr(self.bank, struct.unpack_from('<H', rom, pc + 2)[0]))
                break
            pc += size.get(0xD if 0xD0 <= c < 0xE0 else c, 1)
        return out

    def call(self, e, a):
        k = (a, self.key_state())
        if k not in self.pats:
            idx = len(self.pat_code)
            self.pat_code.append(None)
            self.pats[k] = (idx, None)
            pe = Emit()
            pe.cur_voice = self.voice_index()   # 入るときの m4a の音色は、いまの状態から決まる物と同じ
            self.walk(a, pe, top=False)
            self.pat_code[idx] = pe
            self.pats[k] = (idx, dict(self.st))
        idx, out = self.pats[k]
        e.patt(('P', idx))
        self.st = dict(out)
        e.cur_voice = self.voice_index()        # 出たあとも同じ

    def note(self, e, key, dur):
        vel = self.velocity()
        if vel == 0:
            e.wait_ticks(dur)
            return
        self.notes += 1
        e.note(key, vel, dur)


class Emit:
    def __init__(self):
        self.b = bytearray()
        self.fix = []             # (位置, 印)
        self.key = self.vel = None
        self.cur_voice = None

    def raw(self, bs):
        self.b += bs

    def cmd(self, c, v):
        self.b += bytes([c, v])
        if c == VOICE:
            self.cur_voice = v

    def voice(self, v):
        if v != self.cur_voice:
            self.cmd(VOICE, v)

    def wait(self, ln, speed):
        self.wait_ticks(ln * speed)

    def wait_ticks(self, t):
        while t > 0:
            w = max(x for x in CLOCK if x <= t)
            self.b.append(0x80 + CLOCK.index(w))
            t -= w

    def note(self, key, vel, dur):
        if dur <= 99:
            i = max(j for j in range(1, len(CLOCK)) if CLOCK[j] <= dur)
            gtp = dur - CLOCK[i]
            self.b.append(0xCF + i)
            if gtp:
                self.b += bytes([key, vel, gtp])
                self.key, self.vel = key, vel
            elif key != self.key or vel != self.vel:
                self.b.append(key)
                if vel != self.vel:
                    self.b.append(vel)
                self.key, self.vel = key, vel
            self.wait_ticks(dur)
        else:
            self.b += bytes([TIE, key, vel])
            self.key, self.vel = key, vel
            self.wait_ticks(dur)
            self.b.append(EOT)

    def patt(self, mark):
        self.b.append(PATT)
        self.fix.append((len(self.b), mark))
        self.b += b'\0\0\0\0'
        self.key = self.vel = None
        self.cur_voice = None
        # パターンの中で音色が変わることがあるので、戻ったあとの音色は「分からない」にしておく

    def goto(self, mark):
        self.b.append(GOTO)
        self.fix.append((len(self.b), mark))
        self.b += b'\0\0\0\0'


def build(rom, name='final_battle', priority=0):
    """m4a の曲を作る。戻り値: (bytes, 情報)。

    形: u16 数 n ＋ u16 位置 × n（番地を書いた所）＋ 4 の倍数までのすき間 ＋ 曲（見出しは info['hdr_off']）。
    番地は bytes の頭からの位置で書いてあるので、置いた番地を表の各位置（4 バイト）に足せば、どこに置いても鳴る。
    常駐コードは、表のすぐあと（4 の倍数にそろえた所）を見出しとして MPlayStart に渡す。

    1 tick は「速さ 3」（速さ 12 の 16 分音符 = 4 tick）にする。長さがみな 1 バイトの待ち（W04〜W64）で書けて、
    TEMPO = 150 × 256 /（3 × 112）/ 2 = 57（0.25% 遅い）。割り切れない曲は 1 にする。"""
    for unit in (3, 1):
        try:
            blob, info = _build(rom, 0, name, priority, unit)
            pre = (2 + 2 * info['reloc_n'] + 3) & ~3
            blob, info = _build(rom, pre, name, priority, unit)
            assert (2 + 2 * info['reloc_n'] + 3) & ~3 == pre
            table = struct.pack(f'<H{info["reloc_n"]}H', info['reloc_n'], *[r + pre for r in info['reloc']])
            out = table.ljust(pre, b'\0') + blob
            info.update(hdr_off=pre, size=len(out))
            return out, info
        except ValueError as e:
            if 'で割り切れない' not in str(e):
                raise


def _build(rom, base, name, priority, unit):
    bank, chans, waves = find_song(rom, name)
    voices = Voices()
    song = {}
    tracks = []
    for cid, a in chans:
        t = Track(rom, bank, cid, a, voices, song, unit)
        body, pats = t.convert()
        tracks.append((body, pats, t.notes))
    # 音色・TUNE・MOD は状態が変わったときにすぐ書く。だから m4a の側の音色は、いつも初代の状態から決まる物と同じ。
    # パターンの中身も、入るときの状態だけで決まる（同じ状態で呼ばれたら同じパターンを使う）。
    n = len(tracks)
    head_len = 8 + 4 * n
    vg_off = head_len
    vg_len = 12 * len(voices.list)
    wave_off = vg_off + vg_len
    used = sorted({v[1] for v in voices.list if v[0] == 3})           # 使う波形だけ入れる
    wave_addrs = {w: base + wave_off + 16 * k for k, w in enumerate(used)}
    out = bytearray(head_len) + voices.blob(wave_addrs) + b''.join(waves[w] for w in used)
    track_addrs = []
    reloc = [4] + [8 + 4 * k for k in range(n)]           # 番地を書いた所（あとで base を足し直せるように）
    reloc += [vg_off + 12 * i + 4 for i, v in enumerate(voices.list) if v[0] == 3]
    info = {'tracks': [], 'voices': len(voices.list)}
    for body, pats, notes in tracks:
        start = len(out)
        track_addrs.append(base + start)
        out += body.b
        pat_pos = []
        for p in pats:
            pat_pos.append(len(out))
            out += p.b
        # 番地を埋める
        def fill(em, em_start):
            for pos, (kind, v) in em.fix:
                target = base + (start + v if kind == 'L' else pat_pos[v])
                struct.pack_into('<I', out, em_start + pos, target)
                reloc.append(em_start + pos)
        fill(body, start)
        for p, pp in zip(pats, pat_pos):
            fill(p, pp)
        info['tracks'].append({'body': len(body.b), 'patterns': len(pats), 'pattern_bytes': sum(len(p.b) for p in pats),
                               'notes': notes})
        while len(out) % 4:
            out.append(0)
    struct.pack_into('<BBBBI', out, 0, n, 0, priority, 0, base + vg_off)
    for k, a in enumerate(track_addrs):
        struct.pack_into('<I', out, 8 + 4 * k, a)
    info['reloc'] = reloc
    info['reloc_n'] = len(reloc)
    while len(out) % 4:
        out.append(0)
    info['size'] = len(out)
    info['tempo'] = song.get('tempo')
    info['unit'] = unit
    return bytes(out), info


if __name__ == '__main__':
    import sys
    from pathlib import Path
    root = Path(__file__).resolve().parents[5]
    rom = (root / '実機データ' / 'Game Boy' / 'Pokémon Red.gb').read_bytes()
    blob, info = build(rom)
    print(info)


def relocate(blob, addr):
    """build の形の曲を addr に置いたときの形にし、見出しの番地を返す（常駐コードがするのと同じ）。"""
    b = bytearray(blob)
    n = struct.unpack_from('<H', b, 0)[0]
    for k in range(n):
        p = struct.unpack_from('<H', b, 2 + 2 * k)[0]
        v = struct.unpack_from('<I', b, p)[0]
        struct.pack_into('<I', b, p, (v + addr) & 0xFFFFFFFF)
    return bytes(b), addr + ((2 + 2 * n + 3) & ~3)
