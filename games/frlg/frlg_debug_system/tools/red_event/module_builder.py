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
VAR_RESULT = 0x800D
SPECIAL_HEAL, SPECIAL_OUTCOME = 0, 180          # HealPlayerParty / GetBattleOutcome（specials 表 0x08166644 の 0 番・180 番。ROM で確かめた）
B_OUTCOME_WON = 1


def text(s):
    """せりふをゲームの文字コードへ。全角の ！ ？ は、ゲームの表（0xAB/0xAC、画面では全角に見える）に合わせる"""
    return gametext.encode(s.replace('！', '!').replace('？', '?'))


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
    rh.tool('as', '-mcpu=arm7tdmi', '-o', o, HOOK_SRC)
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


def build_field(ev=None):
    """自宅 2 階のレッド（SB1+FIELD_OFF に置く塊）。位置に依存しないので 0 番地で組む"""
    import convert_gfx as CG
    ev = ev or load_all()[2]
    f = {**FIELD_DEFAULT, **ev.get('field', {})}
    blob, syms = _asm(FIELD_SRC, 0, 'field_red')
    blob = bytearray(blob)
    cfg = blob.index(bytes([4, 1, 0x30, 0, 6, 6, 18, 7]))   # field_red.s の cfg の初期値（12 バイト）＋ colors（8）
    struct.pack_into('<BBBBBBBBH', blob, cfg, f['map'][0], f['map'][1], f['local_id'], 0, f['x'], f['y'],
                     f['gfx'], f['movement'], FIELD_BUF_OFF)
    pal = CG.palette_bytes(ev.get('classic_palette') or CG.DEFAULT_PALETTE)
    white, light, black = pal[2:4], pal[4:6], pal[8:10]
    blob[cfg + 12:cfg + 20] = b'\x00\x00' + white + light + black
    ow = (DATA / 'graphics' / 'red_ow.2bpp').read_bytes()
    fr = syms['frames']
    blob[fr:fr + 192] = ow[:192]                   # 下・上・左（歩くコマは使わない）
    blob = bytes(blob)
    if len(blob) > FIELD_MAX:
        raise ValueError(f'フィールドの処理が {len(blob)} バイトで置き場（{FIELD_MAX}）に入らない')
    return blob, f


def build_launch(base):
    """VBlank の入口（base に置く）。返り値: (中身, saved の番地)"""
    blob, syms = _asm(LAUNCH_SRC, base, 'field_launch', [('FIELD_OFF', FIELD_OFF)])
    return blob, syms['saved']


def build_flash(ev=None):
    """区画 30・31 に入れる 8192 バイト（見出し＋常駐コード＋初代の絵）"""
    import pack_flash as PF
    from dump_rom import fnv
    ev = ev or load_all()[2]
    hook, entry, saved = assemble_hook(ev)
    img, info = PF.build(hook)
    img = bytearray(img)
    struct.pack_into('<II', img, 0x30, entry, saved)
    struct.pack_into('<I', img, 0x0C, 0)
    struct.pack_into('<I', img, 0x0C, fnv(bytes(img)))
    info.update(entry=entry, saved=saved)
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
            struct.pack_into('<I', self.b, pos, self.labels[name] - base)
        return bytes(self.b)


def build(cfg=None, dlg=None, ev=None, classic=None):
    t, d, e = load_all()
    cfg, dlg, ev = cfg or t, dlg or d, ev or e
    party = TB.build(cfg, classic=classic)
    hdr = TB.header(cfg)
    s = Script()

    # ---- 戦う前
    s.put(LOCK, FACEPLAYER)
    if ev.get('heal_before'):
        s.put(SPECIAL, struct.pack('<H', SPECIAL_HEAL))
    v0 = s.setvaddress()
    for i, _ in enumerate(dlg['before']):
        s.message(f'before{i}', v0)
    if dlg['before']:
        s.put(CLOSEMESSAGE)
    while (s.here() + 3) % 4:            # 引数の 3 バイト目（bx r2 の飛び先）を 4 バイト境界にする（ARM で入る）
        s.put(NOP)
    s.put(CALLASM, struct.pack('<I', CALL_VIA_R2), ARM_FILL)
    entry = s.here()
    # コードは長さが決まってから置く（番地の差を --defsym で渡すため、一度仮に組んで長さを知る）
    hdefs = {'HOOK_BASE': HOOK_BASE}
    probe = assemble({'HDR_OFF': 0x1001, 'PARTY_OFF': 0x1002, 'PARTY_LEN': 0x1003, 'RESUME_OFF': 0x1004,
                      **hdefs})  # 小さい値は movs に縮み、同じ値は1つにまとまるので、別々の大きな値で
    code_len = (len(probe) + 3) & ~3
    hdr_pos = entry + code_len
    texts_pre = hdr_pos + len(hdr)
    pre_texts = [text(x) for x in dlg['before']]
    pos = texts_pre
    for i, tx in enumerate(pre_texts):
        s.labels[f'before{i}'] = pos
        pos += len(tx)
    # 滑り台: W-MOVE+1 .. W-3 は nop、W-2 = compare_local_to_value 0,0（W-1 と W を引数として飲み込む）、
    # W = waitstate、W+1 .. W+MOVE は nop。古い番地 W+1 から読み直すと、ずれが +4k なら W-3-… の nop から
    # 入って W-2 の命令で W を飛び越え、ずれが -4k なら W+1 より後ろの nop から入る。どちらも後ろへ流れる。
    sled_start = pos
    W = sled_start + (MOVE - 1)
    code = assemble({'HDR_OFF': hdr_pos - entry, 'PARTY_OFF': ev['sb2_party_offset'],
                     'PARTY_LEN': len(party), 'RESUME_OFF': W - entry, **hdefs})
    assert len(code) <= code_len
    s.put(code.ljust(code_len, b'\x00'))
    s.put(hdr)
    for tx in pre_texts:
        s.put(tx)
    assert s.here() == sled_start
    s.put(bytes([NOP]) * (W - 2 - sled_start))
    s.put(COMPARE_LOCAL_TO_VALUE, 0, WAITSTATE)
    assert s.here() == W + 1 and s.b[W] == WAITSTATE
    s.put(bytes([NOP]) * MOVE)

    # ---- 戦ったあと（ここから先は新しい番地で読まれる）
    v1 = s.setvaddress()
    s.put(SPECIALVAR, struct.pack('<HH', VAR_RESULT, SPECIAL_OUTCOME))
    if ev.get('heal_after', True):
        s.put(SPECIAL, struct.pack('<H', SPECIAL_HEAL))
    s.put(COMPARE_VAR_TO_VALUE, struct.pack('<HH', VAR_RESULT, B_OUTCOME_WON))
    s.put(VGOTO_IF, 1)
    s.rel('won', v1)
    for i, _ in enumerate(dlg['after_lose']):
        s.message(f'lose{i}', v1)
    s.put(CLOSEMESSAGE, RELEASE, END)
    s.label('won')
    for i, _ in enumerate(dlg['after_win']):
        s.message(f'win{i}', v1)
    s.put(CLOSEMESSAGE, RELEASE, END)
    for key, lines in (('lose', dlg['after_lose']), ('win', dlg['after_win'])):
        for i, x in enumerate(lines):
            s.label(f'{key}{i}')
            s.put(text(x))
    script = s.done()
    if len(script) > MAX_SCRIPT:
        raise ValueError(f'RamScript が {len(script)} バイト（上限 {MAX_SCRIPT}）')
    info = {'entry': entry, 'code_len': len(code), 'hdr': hdr_pos, 'sled': (sled_start, W + MOVE),
            'waitstate': W, 'after': v1, 'size': len(script)}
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
