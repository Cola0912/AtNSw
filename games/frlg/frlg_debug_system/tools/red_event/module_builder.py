"""初代レッド戦の RamScript（NPC に話しかけたときの台本＋コード）を組み立てる。

  python frlg_debug_system/tools/red_event/module_builder.py      # 並びを表示する

できる物
  script … SB1+0x3624 に置く本体（最大 995 バイト）。どの番地に置かれても動く
  party  … SB2+<sb2_party_offset> に置くレッドの手持ち（100 バイト × 数）

どこに置かれても動くようにする工夫（docs/red_event_research.md §4）
  1. 文章は setvaddress 0 ＋ vmessage（相対番地）で出す。
  2. コードは callasm 0x081C73B1（ROM の bx r2）で呼ぶ。r2 が引数の 3 バイト目を指しているので、そこから
     ARM で入る（引数の残りと次の 2 バイトが害のない 1 命令になる）。
  3. 戦闘に入ると SaveBlock1 が -124〜+124 バイト（4 の倍数）動くのに、台本の続きの番地は古いまま
     残る。そこで waitstate の前後を、どこから読んでも同じ所へ流れ着く「nop の滑り台」にする。
"""
import json
import struct
import sys
from pathlib import Path

SYS = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(SYS / 'tools' / 'installer'), str(SYS / 'tests' / 'harness'), str(Path(__file__).parent)]
import gametext  # noqa: E402
import trainer_builder as TB  # noqa: E402

DATA = SYS / 'data' / 'red_event'
SRC = SYS / 'src' / 'modules' / 'red_event' / 'red_battle.s'
MAX_SCRIPT = 995
CALL_VIA_R2 = 0x081C73B1        # ROM の _call_via_r2（bx r2）。docs/red_event_research.md で確かめた
ARM_FILL = bytes([0xA0, 0xE1])  # 引数の残り 1C 08 と合わせて ARM の 0xE1A0081C（mov r0, r12, lsl r8）になる
MOVE = 124                      # SaveBlock1 の動く幅の最大（SetSaveBlocksPointers: Random() & 0x7C）

# スクリプト命令（命令表 0x081662A0。番号は pokefirered と同じ）
NOP, END, SPECIAL, SPECIALVAR, WAITSTATE = 0x00, 0x02, 0x25, 0x26, 0x27
COMPARE_LOCAL_TO_VALUE, COMPARE_VAR_TO_VALUE = 0x1C, 0x21
FACEPLAYER, WAITMESSAGE, CLOSEMESSAGE, LOCK, RELEASE, WAITBUTTONPRESS = 0x5A, 0x66, 0x68, 0x6A, 0x6C, 0x6D
SETVADDRESS, VGOTO_IF, VMESSAGE, CALLASM = 0xB8, 0xBB, 0xBD, 0x23
GOTO, DELAY, SETFLAG, FADEOUTBGM, FADEINBGM = 0x05, 0x28, 0x29, 0x37, 0x38
APPLYMOVEMENT, WAITMOVEMENT, LOCKALL, RELEASEALL, YESNOBOX = 0x4F, 0x51, 0x69, 0x6B, 0x6E
FADESCREENSPEED, TEXTCOLOR = 0x98, 0xC7
FADE_FROM_WHITE, FADE_TO_WHITE = 2, 3
COLOR = {'red': 0, 'narr': 3}                   # NPC_TEXT_COLOR_MALE（青）・NEUTRAL（黒）
COND_NE = 5
FLAG_DONE = 0x4A7                               # FLAG_UNUSED_0x4A7（pokefirered で未使用。勝ったら立てる。レポートで残る）
SCRIPT_FIELD_WHITEOUT = 0x081999D4              # EventScript_FieldWhiteOut（checkmoney 1 から始まる並びを ROM で探した）
# 動きの並び（ROM の中で「動き, step_end(0xFE)」になっている所をそのまま指す）
MOVE_FACE_PLAYER = 0x081981A7                   # 4A FE
MOVE_FACE_UP = 0x081721F0                       # 01 FE
MOVE_WALK_SLOW_UP = 0x0816C521                  # 0D FE
# RamScript（SB1+0x3624〜、上限 995）に入りきらない文を置く SB1 の空き（docs/red_event_spec.md §3.6）。
# 台本と同じ SaveBlock1 の中なので、台本からの距離は変わらない（戦闘で SaveBlock1 が動いても vmessage で届く）
RS_SCRIPT_OFF = 0x3624
TEXT_AREAS = {'A': (0x3A94, 64),                # unused_3A94
              'B': (0x35DC, 64)}                # 0x348C〜0x361B（400）のうち、フィールドの置き場 336 の後ろ
TEXT_PLACE = {'gone0': 'A', 'gone1': 'A', 'wintv0': 'B', 'question': 'B', 'yes0': 'B'}
VAR_RESULT = 0x800D
SPECIAL_HEAL, SPECIAL_OUTCOME = 0, 180          # HealPlayerParty / GetBattleOutcome（specials 表 0x08166644 の 0 番・180 番。ROM で確かめた）
B_OUTCOME_WON = 1


def text(s):
    """せりふをゲームの文字コードへ。全角の ！ ？ は、ゲームの表（0xAB/0xAC、画面では全角に見える）に合わせる"""
    return gametext.encode(s.replace('！', '!').replace('？', '?').replace('ー', '-'))   # 長音は 0xAE（charmap の 'ー'）


def load_all():
    rd = lambda n: json.loads((DATA / n).read_text(encoding='utf-8'))
    return TB.load(), rd('dialogue.json'), rd('event_config.json')


HOOK_SRC = SRC.parent / 'battle_hook.s'
HOOK_BASE = 0x020399B0       # gSaveDataBuffer（0x020399AC〜0x0203A9AB）の中。ROM から名指しされない 0x020399B0〜0x0203A065
HOOK_LIMIT = 0x0203A060      # ここまで（v2・fastboot の区画 A 0x0203A180 より手前）


def assemble_hook(ev):
    """戦闘中の常駐コードを HOOK_BASE + 0x40 で組み、肩書きの置き換え（KEY → REPL）を末尾の表に書く。
    返り値: (中身, 入口の番地 +1, saved の番地)"""
    import pack_flash as PF
    import run_harness as rh
    b = rh.B
    b.mkdir(exist_ok=True)
    base = HOOK_BASE + PF.HOOK_OFF
    o, elf, out = b / 'battle_hook.o', b / 'battle_hook.elf', b / 'battle_hook.bin'
    import os
    test = ['--defsym', 'TEST_SHIFT=1'] if os.environ.get('RED_TEST_SHIFT') else []   # 試験だけ（run_emu_red）
    rh.tool('as', '-mcpu=arm7tdmi', '--defsym', f'DEC_OFF={dec_off()}', *test, '-o', o, HOOK_SRC)
    rh.tool('ld', '-Ttext', f'{base:#x}', '-e', f'{base:#x}', '-o', elf, o)
    rh.tool('objcopy', '-O', 'binary', elf, out)
    syms = {}
    for line in rh.tool('nm', elf).splitlines():
        a, _, name = line.split()
        syms[name] = int(a, 16)
    blob = bytearray(out.read_bytes())
    key = gametext.encode(ev.get('title_from', 'しゅじんこう'), end=False)
    repl = gametext.encode(ev['title'], end=False) if ev.get('title') else key
    if len(repl) > len(key) or len(key) + len(repl) > 30:
        raise ValueError('肩書きは元（しゅじんこう、6 文字）以下の長さにする')
    t = syms['key_len'] - base
    blob[t:t + 2 + len(key) + len(repl)] = bytes([len(key), len(repl)]) + key + repl
    blob = blob[:t + 2 + len(key) + len(repl)]          # 表は最後にあるので、使わない余白は区画に入れない
    blob = bytes(blob).ljust((len(blob) + 3) & ~3, b'\x00')
    if base + len(blob) > HOOK_LIMIT:
        raise ValueError(f'常駐コードが {len(blob)} バイトで置き場に入らない')
    return blob, syms['hook_vblank'] | 1, syms['saved']


FIELD_SRC = SRC.parent / 'field_red.s'
LAUNCH_SRC = SRC.parent / 'field_launch.s'
FIELD_OFF = 0x3120           # SB1 の空き（ふしぎなおくりもの、824 バイト）。docs/red_event_spec.md §3.6
FIELD_MAX = 824
FIELD_BUF_OFF = 0x348C       # SB1 の空き（400 バイト）。表 10×8 ＋ 絵 256 = 336
FIELD_DEFAULT = {'map': [4, 1], 'local_id': 0x30, 'x': 6, 'y': 6, 'gfx': 18, 'movement': 7}


def _asm(src, base, name, defs=()):
    import run_harness as rh
    b = rh.B
    b.mkdir(exist_ok=True)
    o, elf, out = b / f'{name}.o', b / f'{name}.elf', b / f'{name}.bin'
    d = []
    for k, v in defs:
        d += ['--defsym', f'{k}={v:#x}']
    rh.tool('as', '-mcpu=arm7tdmi', *d, '-o', o, src)
    rh.tool('ld', '-Ttext', f'{base:#x}', '-e', f'{base:#x}', '-o', elf, o)
    rh.tool('objcopy', '-O', 'binary', elf, out)
    syms = {}
    for line in rh.tool('nm', elf).splitlines():
        a, _, nm = line.split()
        syms[nm] = int(a, 16)
    return out.read_bytes(), syms


FIELD_SB2_OFF = 0x584        # SB2 の空き（バトルタワーの余白 filler_4D1 0x581〜0x897）: 初代のコマ 192 ＋ ファミコンの台本
FAMICOM_OFF = FIELD_SB2_OFF + 192
FAMICOM_MAX = 0x898 - FAMICOM_OFF
MAP_EVENTS_2F = 0x08377054   # ROM の自宅 2 階の MapEvents（bgEvents 0x08377030 を指す。ROM で探した）


def build_famicom(dlg=None):
    """勝ったあとにファミコンを調べたときの台本（どこに置いても動く: setvaddress 0 ＋ vmessage）"""
    dlg = dlg or load_all()[1]
    s = Script()
    v = s.setvaddress()
    s.put(LOCKALL, TEXTCOLOR, COLOR['narr'])
    for i, _ in enumerate(dlg['famicom']):
        s.message(f'f{i}', v)
    s.put(CLOSEMESSAGE, RELEASEALL, END)
    for i, x in enumerate(dlg['famicom']):
        s.label(f'f{i}')
        s.put(text(x))
    b = s.done()
    if len(b) > FAMICOM_MAX:
        raise ValueError(f'ファミコンの台本が {len(b)} バイト（上限 {FAMICOM_MAX}）')
    return b


def build_field(ev=None):
    """自宅 2 階のレッド。返り値 (SB1+FIELD_OFF に置く塊, 設定, SB2+FIELD_SB2_OFF に置く物)。位置に依存しないので 0 番地で組む"""
    import convert_gfx as CG
    _, dlg, ev0 = load_all()
    ev = ev or ev0
    f = {**FIELD_DEFAULT, **ev.get('field', {})}
    blob, syms = _asm(FIELD_SRC, 0, 'field_red')
    blob = bytearray(blob)
    cfg = syms['cfg']
    struct.pack_into('<BBBBBBBBHHBBHIHH', blob, cfg, f['map'][0], f['map'][1], f['local_id'], FLAG_DONE & 7,
                     f['x'], f['y'], f['gfx'], f['movement'], FIELD_BUF_OFF, 0xEE0 + (FLAG_DONE >> 3),
                     f.get('famicom_x', 6), f.get('famicom_y', 5), FAMICOM_OFF, MAP_EVENTS_2F, FIELD_SB2_OFF, 0)
    pal = CG.palette_bytes(ev.get('classic_palette') or CG.DEFAULT_PALETTE)
    white, light, black = pal[2:4], pal[4:6], pal[8:10]
    c = syms['colors']
    blob[c:c + 8] = b'\x00\x00' + white + light + black
    blob = bytes(blob)
    if len(blob) > FIELD_MAX:
        raise ValueError(f'フィールドの処理が {len(blob)} バイトで置き場（{FIELD_MAX}）に入らない')
    ow = (DATA / 'graphics' / 'red_ow.2bpp').read_bytes()
    sb2 = ow[:192] + build_famicom(dlg)             # 下・上・左（歩くコマは使わない）＋ ファミコンの台本
    dec, _ = _asm(DECODE_SRC, 0, 'decode_pic')      # 戦闘中の絵の展開（battle_hook.s が SB2 + DEC_OFF を呼ぶ）
    sb2 = sb2.ljust(dec_off(dlg) - FIELD_SB2_OFF, b'\0') + dec
    if FIELD_SB2_OFF + len(sb2) > 0x898:
        raise ValueError(f'SB2 の空き（0x898 まで）に入らない: {FIELD_SB2_OFF + len(sb2):#x}')
    return blob, f, sb2


DECODE_SRC = SRC.parent / 'decode_pic.s'


def dec_off(dlg=None):
    """decode_pic.s を置く SB2 の位置（ファミコンの台本のうしろ、4 の倍数）"""
    return (FAMICOM_OFF + len(build_famicom(dlg)) + 3) & ~3


def build_launch(base):
    """VBlank の入口（base に置く）。返り値: (中身, saved の番地)"""
    m = {**FIELD_DEFAULT, **load_all()[2].get('field', {})}['map']
    blob, syms = _asm(LAUNCH_SRC, base, 'field_launch', [('FIELD_OFF', FIELD_OFF), ('HOME_MAP', m[0] | m[1] << 8)])
    return blob, syms['saved']


GB_ROM = Path(__file__).resolve().parents[5] / '実機データ' / 'Game Boy' / 'Pokémon Red.gb'


def build_flash(ev=None):
    """区画 30・31 に入れる 8192 バイト。

    +0x00 'RED' 版 2、+0x04〜+0x0B（pack_flash と同じ: 絵の数・常駐の位置 0x40・常駐の長さ・表の位置）
    +0x0C FNV、+0x30 入口・saved、+0x38 u16 絵の LZ77 の位置、+0x3A u16 戦闘の曲の LZ77 の位置（0 = 曲なし）、
    +0x3C u16 勝利の曲の LZ77 の位置（0 = なし。区画の終わりまで置く）
    +0x40 常駐コード（そのまま。話しかけたときに red_battle.s が HOOK_BASE へ読む。機械語は LZ77 でほとんど縮まない）
    そのあと LZ77 の絵（pack_flash の形の見出し＋表＋絵。sprites[2] へ展開）、LZ77 の戦闘の曲（sprites[3] の頭へ展開）、
    LZ77 の勝利の曲（sprites[2] の絵のうしろへ写しておき、勝ったときに sprites[3] へ展開）。
    曲は classic_audio のときだけ、手もとの初代 ROM から作る（gb_music.py）。"""
    import pack_flash as PF
    import gb_music
    import lz10
    from dump_rom import fnv
    ev = ev or load_all()[2]
    hook, entry, saved = assemble_hook(ev)
    pics, pinfo = PF.build(b'')
    pics = pics[:pinfo['end']]
    zp = lz10.compress(pics)
    zs = zv = b''
    sinfo = vinfo = {}
    if ev.get('classic_audio') and GB_ROM.exists():
        gb = GB_ROM.read_bytes()
        song, sinfo = gb_music.build(gb, 'final_battle')
        vic, vinfo = gb_music.build(gb, 'defeated_gym_leader')
        if max(len(song), len(vic)) > 0x1200:
            raise ValueError('曲が sprites[3] の作業場（+0x1200）に重なる')
        zs, zv = lz10.compress(song), lz10.compress(vic)
    img = bytearray(b'\xff' * PF.SIZE)
    img[0:0x40] = bytes(0x40)
    img[0:4] = b'RED\x02'
    struct.pack_into('<HHHH', img, 4, len(pinfo['pics']), PF.HOOK_OFF, len(hook), 0)
    img[0x40:0x40 + len(hook)] = hook
    hook_end = 0x40 + len(hook)
    p_off = (hook_end + 3) & ~3
    s_off = (p_off + len(zp) + 3) & ~3 if zs else 0
    v_off = (s_off + len(zs) + 3) & ~3 if zv else 0
    end = v_off + len(zv) if zv else (s_off + len(zs)) if zs else p_off + len(zp)
    if zs:      # battle_hook.s の field_start: 区画 31 の s_off〜v_off を 0x1200 の置き場の後ろ寄せに読み、頭へ展開する
        if s_off < 4096 or not v_off:
            raise ValueError('戦闘の曲が区画 31 に入っていない')
        if not lz10.check_inplace(zs, 0x1200, 0x1200 - (v_off - s_off)):
            raise ValueError('戦闘の曲を、フィールドの置き場（0x1200）の中で展開できない')
    if zv and ((len(pics) + 3) & ~3) + (PF.SIZE - v_off) > PF.SIZE:
        raise ValueError('勝利の曲を sprites[2] の絵のうしろに写せない')
    if hook_end > 4096:
        raise ValueError('常駐コードが区画 30 に入らない')
    if end > PF.SIZE:
        raise ValueError(f'区画に入らない（{end} バイト／{PF.SIZE}。常駐 {len(hook)}・絵 {len(zp)}・曲 {len(zs)}）')
    if zs and s_off < sinfo['size']:
        raise ValueError('曲の展開先が圧縮された曲に重なる')
    img[p_off:p_off + len(zp)] = zp
    if zs:
        img[s_off:s_off + len(zs)] = zs
    if zv:
        img[v_off:v_off + len(zv)] = zv
    struct.pack_into('<II', img, 0x30, entry, saved)
    struct.pack_into('<HHH', img, 0x38, p_off, s_off, v_off)
    struct.pack_into('<I', img, 0x0C, fnv(bytes(img)))
    info = {'pics': pinfo['pics'], 'hook': len(hook), 'pics_lz': len(zp), 'pics_raw': len(pics),
            'song_lz': len(zs), 'song_raw': sinfo.get('size', 0), 'victory_lz': len(zv),
            'victory_raw': vinfo.get('size', 0), 'end': end, 'entry': entry, 'saved': saved,
            'p_off': p_off, 's_off': s_off, 'v_off': v_off}
    return bytes(img), info


def assemble(defs):
    import run_harness as rh
    args = []
    for k, v in defs.items():
        args += ['--defsym', f'{k}={v:#x}']
    b = rh.B
    b.mkdir(exist_ok=True)
    o, elf, out = b / 'red_battle.o', b / 'red_battle.elf', b / 'red_battle.bin'
    rh.tool('as', '-mcpu=arm7tdmi', *args, '-o', o, SRC)
    rh.tool('ld', '-Ttext', '0', '-e', '0', '-o', elf, o)
    rh.tool('objcopy', '-O', 'binary', elf, out)
    return out.read_bytes()


class Script:
    """相対番地を後から埋めるための小さな組み立て台"""

    def __init__(self):
        self.b = bytearray()
        self.fix = []          # (書く位置, ラベル, 基準の位置)
        self.labels = {}

    def here(self):
        return len(self.b)

    def put(self, *xs):
        for x in xs:
            self.b += bytes(x) if not isinstance(x, int) else bytes([x])

    def label(self, name):
        self.labels[name] = self.here()

    def setvaddress(self):
        pos = self.here()
        self.put(SETVADDRESS, struct.pack('<I', 0))
        return pos

    def rel(self, name, base):
        self.fix.append((self.here(), name, base))
        self.put(bytes(4))

    def message(self, name, base):
        self.put(VMESSAGE)
        self.rel(name, base)
        self.put(WAITMESSAGE, WAITBUTTONPRESS)

    def done(self):
        for pos, name, base in self.fix:
            struct.pack_into('<I', self.b, pos, (self.labels[name] - base) & 0xFFFFFFFF)
        return bytes(self.b)


def build(cfg=None, dlg=None, ev=None, classic=None, local_id=None):
    """台本（docs/red_event_spec.md §3.9）。local_id = 動かす人（レッド）の番号（省くと自宅 2 階の設定）"""
    t, d, e = load_all()
    cfg, dlg, ev = cfg or t, dlg or d, ev or e
    if local_id is None:
        local_id = {**FIELD_DEFAULT, **ev.get('field', {})}['local_id']
    party = TB.build(cfg, classic=classic)
    hdr = TB.header(cfg)
    s = Script()
    lines = {}                                       # ラベル → 文

    def say(key, items, base):
        color = None
        for i, (who, x) in enumerate(items):
            if COLOR[who] != color:
                color = COLOR[who]
                s.put(TEXTCOLOR, color)
            lines[f'{key}{i}'] = x
            s.message(f'{key}{i}', base)

    def move(addr):
        s.put(APPLYMOVEMENT, struct.pack('<HI', local_id, addr), WAITMOVEMENT, struct.pack('<H', 0))

    def flash(times=1, speed=0):
        for _ in range(times):
            s.put(FADESCREENSPEED, FADE_TO_WHITE, speed, FADESCREENSPEED, FADE_FROM_WHITE, speed)

    # ---- 戦う前（SaveBlock1 はまだ動かない。setvaddress の基準 v0）
    s.put(LOCK, FACEPLAYER)
    if ev.get('heal_before'):
        s.put(SPECIAL, struct.pack('<H', SPECIAL_HEAL))
    v0 = s.setvaddress()
    say('before', dlg['before'], v0)
    s.put(TEXTCOLOR, COLOR['narr'], VMESSAGE)
    s.rel('question', v0)
    lines['question'] = dlg['question']
    s.put(WAITMESSAGE, YESNOBOX, 20, 8)
    s.put(COMPARE_VAR_TO_VALUE, struct.pack('<HH', VAR_RESULT, 1), VGOTO_IF, COND_NE)
    s.rel('no', v0)
    say('yes', dlg['yes'], v0)
    s.put(CLOSEMESSAGE)
    flash(2)                                         # 「まぶしく ひかりだした！」
    say('yesf', dlg['yes_after_flash'], v0)
    s.put(CLOSEMESSAGE)
    while (s.here() + 3) % 4:            # 引数の 3 バイト目（bx r2 の飛び先）を 4 バイト境界にする（ARM で入る）
        s.put(NOP)
    s.put(CALLASM, struct.pack('<I', CALL_VIA_R2), ARM_FILL)
    entry = s.here()
    # コードは長さが決まってから置く（番地の差を --defsym で渡すため、一度仮に組んで長さを知る）
    # 299 = MUS_VS_CHAMPION。初代の曲（classic_audio）は常駐が鳴らすので、ここでは 0 = 止めるだけ
    hdefs = {'HOOK_BASE': HOOK_BASE,
             'BGM_SONG': 0 if ev.get('classic_audio') and GB_ROM.exists() else ev.get('battle_bgm', 299)}
    probe = assemble({'HDR_OFF': 0x1001, 'PARTY_OFF': 0x1002, 'PARTY_LEN': 0x1003, 'RESUME_OFF': 0x1004,
                      **hdefs})  # 小さい値は movs に縮み、同じ値は1つにまとまるので、別々の大きな値で
    code_len = (len(probe) + 3) & ~3
    hdr_pos = entry + code_len
    # 戦う前の文と「いいえ」の道は、見出しのあと・滑り台の前に置く（戦う前は番地が変わらない）
    pre = Script()
    pre.b = bytearray(hdr_pos + len(hdr))
    pre_labels = {}
    for key in [k for k in lines if k not in TEXT_PLACE]:
        pre_labels[key] = pre.here()
        pre.put(text(lines[key]))
    pre_labels['no'] = pre.here()
    col = COLOR[dlg['no'][0][0]] if dlg['no'] else COLOR['red']
    pre.put(TEXTCOLOR, col)
    no_lines = []
    for i, (who, x) in enumerate(dlg['no']):
        pre.put(VMESSAGE)
        no_lines.append((pre.here(), f'no{i}'))
        pre.put(bytes(4), WAITMESSAGE, WAITBUTTONPRESS)
    pre.put(CLOSEMESSAGE, RELEASE, END)
    for i, (who, x) in enumerate(dlg['no']):
        pre_labels[f'no{i}'] = pre.here()
        pre.put(text(x))
    for at, key in no_lines:
        struct.pack_into('<I', pre.b, at, pre_labels[key] - v0)
    s.labels.update(pre_labels)
    sled_start = pre.here()
    # 滑り台: W-MOVE+1 .. W-3 は nop、W-2 = compare_local_to_value 0,0（W-1 と W を引数として飲み込む）、
    # W = waitstate、W+1 .. W+MOVE は nop。古い番地 W+1 から読み直すと、ずれが +4k なら W-3-… の nop から
    # 入って W-2 の命令で W を飛び越え、ずれが -4k なら W+1 より後ろの nop から入る。どちらも後ろへ流れる。
    W = sled_start + (MOVE - 1)
    code = assemble({'HDR_OFF': hdr_pos - entry, 'PARTY_OFF': ev['sb2_party_offset'],
                     'PARTY_LEN': len(party), 'RESUME_OFF': W - entry, **hdefs})
    assert len(code) <= code_len
    s.put(code.ljust(code_len, b'\x00'))
    s.put(hdr)
    s.put(bytes(pre.b[s.here():sled_start]))
    assert s.here() == sled_start
    s.put(bytes([NOP]) * (W - 2 - sled_start))
    s.put(COMPARE_LOCAL_TO_VALUE, 0, WAITSTATE)
    assert s.here() == W + 1 and s.b[W] == WAITSTATE
    s.put(bytes([NOP]) * MOVE)

    # ---- 戦ったあと（ここから先は新しい番地で読まれる。基準 v1）
    v1 = s.setvaddress()
    s.put(SPECIALVAR, struct.pack('<HH', VAR_RESULT, SPECIAL_OUTCOME))
    if ev.get('heal_after', True):
        s.put(SPECIAL, struct.pack('<H', SPECIAL_HEAL))
    s.put(COMPARE_VAR_TO_VALUE, struct.pack('<HH', VAR_RESULT, B_OUTCOME_WON))
    s.put(VGOTO_IF, 1)
    s.rel('won', v1)
    # 負け: 「…………」のあと、ふつうの負け（目の前が真っ暗 → 最後に回復した所）。旗は立てない＝何度でも挑める
    say('lose', dlg['after_lose'], v1)
    s.put(CLOSEMESSAGE, TEXTCOLOR, COLOR['narr'], GOTO, struct.pack('<I', SCRIPT_FIELD_WHITEOUT))
    s.label('won')
    say('win', dlg['after_win'], v1)
    s.put(CLOSEMESSAGE)
    move(MOVE_FACE_PLAYER)
    say('winf', dlg['after_win_face'], v1)
    s.put(CLOSEMESSAGE)
    move(MOVE_FACE_UP)
    say('wintv', dlg['after_win_tv'], v1)
    s.put(CLOSEMESSAGE)
    move(MOVE_WALK_SLOW_UP)
    s.put(FADESCREENSPEED, FADE_TO_WHITE, 0)
    s.put(SETFLAG, struct.pack('<H', FLAG_DONE))     # 常駐がこれを見て、次のフレームでレッドを消す
    s.put(DELAY, struct.pack('<H', 8))
    s.put(FADESCREENSPEED, FADE_FROM_WHITE, 0)
    flash(1)
    say('gone', dlg['after_win_gone'], v1)
    s.put(CLOSEMESSAGE)
    # 数秒の無音 → 元の曲。fadeoutbgm は曲を一時停止にするだけなので、fadeinbgm で戻す
    # （fadedefaultbgm は「マップの曲と違うときだけ流し直す」ので、同じ曲のまま止まって無音が続いた）
    s.put(FADEOUTBGM, 2, DELAY, struct.pack('<H', 150), FADEINBGM, 2)
    s.put(RELEASE, END)
    for key in [k for k in lines if k.startswith(('lose', 'win', 'gone')) and k not in TEXT_PLACE]:
        s.label(key)
        s.put(text(lines[key]))
    extra = {}                                       # SB1 の空きに置く文
    for key, area in TEXT_PLACE.items():
        if key not in lines:
            continue
        off, cap = TEXT_AREAS[area]
        buf = extra.setdefault(off, bytearray())
        s.labels[key] = off + len(buf) - RS_SCRIPT_OFF
        buf += text(lines[key])
        if len(buf) > cap:
            raise ValueError(f'SB1+0x{off:X} の文が {len(buf)} バイト（上限 {cap}）')
    script = s.done()
    if len(script) > MAX_SCRIPT:
        raise ValueError(f'RamScript が {len(script)} バイト（上限 {MAX_SCRIPT}）')
    info = {'entry': entry, 'code_len': len(code), 'hdr': hdr_pos, 'sled': (sled_start, W + MOVE),
            'waitstate': W, 'after': v1, 'size': len(script),
            'sb1_extra': [(off, bytes(b)) for off, b in sorted(extra.items())]}
    return script, party, info


def check_sled(script, info):
    """滑り台の自己点検: ずれ -124〜+124（4 の倍数）のどれでも、古い番地から読み始めて
    waitstate に当たらずに「戦ったあと」の setvaddress に着くこと"""
    W, after = info['waitstate'], info['after']
    lens = {NOP: 1, COMPARE_LOCAL_TO_VALUE: 3}
    for delta in range(-MOVE, MOVE + 1, 4):
        p = W + 1 - delta
        while p != after:
            op = script[p]
            if op not in lens:
                return f'ずれ {delta:+d}: {p} で 0x{op:02X} に当たった'
            p += lens[op]
    return None


if __name__ == '__main__':
    sc, pa, inf = build()
    print(f'RamScript {inf["size"]} バイト（上限 {MAX_SCRIPT}）／手持ち {len(pa)} バイト')
    print(f'  コード入口 +{inf["entry"]}（4 の倍数か: {inf["entry"] % 4 == 0}）、長さ {inf["code_len"]}')
    print(f'  滑り台 +{inf["sled"][0]}〜+{inf["sled"][1]}、waitstate +{inf["waitstate"]}、戦ったあと +{inf["after"]}')
    err = check_sled(sc, inf)
    print('  滑り台の点検:', err or '全部のずれで合格')
