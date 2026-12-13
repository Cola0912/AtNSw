"""エミュレーター: 初代レッド戦の通し試験（RamScript の NPC に話しかけ → 戦闘 → 戦闘のあとの台本）。

  python frlg_debug_system/tests/red_event/run_emu_red.py            # 本番の手持ち（たぶん負ける）
  python frlg_debug_system/tests/red_event/run_emu_red.py --weak     # レッドを Lv5 にして勝つ道を通す

ACE は使わず、台から直接 RAM に書く（実機の前の確認）。見ること:
  1. 話しかけると前のせりふが出て、e-Reader 型（0x808）のトレーナー戦が始まる
  2. 相手の手持ちが trainer.json の 6 匹（種族・レベル・技）になっている
  3. 戦闘のあと、SaveBlock1 が動いても台本が続き、勝ち負けに合ったせりふが出て、回復して終わる
  4. RamScript が消えずに残っている（何度でも戦える）
"""
import argparse
import json
import os
import struct
import sys
import time
from functools import lru_cache
from pathlib import Path

SYS = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(SYS / 'tools' / 'emu'), str(SYS / 'tools' / 'installer'), str(SYS / 'tests' / 'harness'),
                str(SYS / 'tools' / 'red_event')]
import module_builder as MB  # noqa: E402
import pack_flash as PF  # noqa: E402
import run_emu_flash as FL  # noqa: E402
import objects as OBJ  # noqa: E402
import pokemon as P  # noqa: E402
import ramscript as RS  # noqa: E402
import trainer_builder as TB  # noqa: E402
import walk as W  # noqa: E402
from bench import A, B_, DOWN, LEFT, RIGHT, UP, Bench, CB1, FIELD_CB1, SB1PTR, SB2PTR  # noqa: E402

KEY = {'LEFT': LEFT, 'RIGHT': RIGHT, 'UP': UP, 'DOWN': DOWN}
ENEMY_PARTY, PLAYER_PARTY = 0x02023F88, 0x020241E0
BATTLE_TYPE, OUTCOME, VAR_RESULT = 0x02022AA8, 0x02023DE6, 0x02037000
OUT = SYS.parents[0] / 'logs' / 'red_event'


def here(b):
    raw = bytes(b.read(OBJ.BASE, OBJ.SIZE * 8))
    p = OBJ.player([OBJ.parse(raw, i) for i in range(8)])
    return (p['x'], p['y'])


@lru_cache(None)
def world():
    sys.path.insert(0, str(SYS.parent / 'src'))
    from navigation.world import World
    return World()


def map_of(group, num):
    w = world()
    return next(m for m in w.maps.values() if m.header['map_group'] == group and m.header['map_num'] == num)


DIRS = {'UP': (0, -1), 'DOWN': (0, 1), 'LEFT': (-1, 0), 'RIGHT': (1, 0)}


def plan(m, start, goals, blocked):
    """当たり判定（collision が 0 の所だけ通れる）と NPC のいる所を避けて、start から goals のどれかへの最短の道"""
    from collections import deque
    h, w = m.collision.shape
    prev = {start: None}
    q = deque([start])
    while q:
        cur = q.popleft()
        if cur in goals:
            path = []
            while prev[cur] is not None:
                cur, d = prev[cur]
                path.append(d)
            return path[::-1]
        for d, (dx, dy) in DIRS.items():
            nx, ny = cur[0] + dx, cur[1] + dy
            if not (0 <= nx < w and 0 <= ny < h) or (nx, ny) in prev or (nx, ny) in blocked:
                continue
            if m.collision[ny, nx] != 0:
                continue
            prev[(nx, ny)] = (cur, d)
            q.append((nx, ny))
    return None


def walk(b, nx, ny, tries=6):
    """NPC（nx, ny）の隣まで、道を探して 1 マスずつ歩き、NPC の方を向く。ぶつかったら（NPC が動いたなど）探し直す"""
    for _ in range(tries):
        raw = bytes(b.read(OBJ.BASE, OBJ.SIZE * 16))
        objs = [OBJ.parse(raw, i) for i in range(16)]
        me = OBJ.player(objs)
        m = map_of(me['map_group'], me['map_num'])
        blocked = {(o['x'], o['y']) for o in OBJ.npcs(objs)}
        goals = {}
        H, Wd = m.collision.shape
        ok = lambda g: 0 <= g[1] < H and 0 <= g[0] < Wd and m.collision[g[1], g[0]] == 0 and g not in blocked
        counter = world().bvals.get('MB_COUNTER')
        for d, (dx, dy) in DIRS.items():               # NPC の隣のマスと、そこから NPC を向く向き
            g = (nx - dx, ny - dy)
            if ok(g):
                goals[g] = d
            elif 0 <= g[1] < H and 0 <= g[0] < Wd and m.behavior[g[1], g[0]] == counter:
                g2 = (nx - 2 * dx, ny - 2 * dy)        # カウンター越しにも話しかけられる
                if ok(g2):
                    goals[g2] = d
        start = (me['x'], me['y'])
        path = plan(m, start, set(goals), blocked)
        if path is None:
            return False
        pos = start
        for d in path:
            want = (pos[0] + DIRS[d][0], pos[1] + DIRS[d][1])
            for _ in range(3):                          # 向きを変えるだけで終わることがあるので、着くまで押し直す
                b.press(KEY[d], frames=16, after=12)
                if here(b) == want:
                    break
            if here(b) != want:
                break                                   # ふさがれた → 探し直す
            pos = want
        if pos in goals:
            b.press(KEY[goals[pos]], frames=4, after=10)
            return True
    return False


GMAIN_CB2 = 0x030022E4
DISP_STR = 0x020228F8       # gDisplayedStringBattle
GFX_PTR = 0x02023F78        # gMonSpritesGfxPtr
SPRITES = 0x020205B8        # gSprites
SPRITE_IDS = 0x02023CA0     # gBattlerSpriteIds


@lru_cache(None)
def classic_pics():
    """名前 → 初代の絵を 64×64 の 4bpp にしたもの（戦闘中のコードが描くはずのもの）"""
    return {name: PF.decode_pic(PF.encode_pic(g), yoff) for name, kind, fp, g, yoff in PF.pics()}


def enemy_pic(b):
    """敵の置き場（sprites[1] の 1 コマ目）と、敵のスプライトの VRAM のタイル。どの初代の絵と一致するか"""
    gfx = b.u32(GFX_PTR)
    if not gfx:
        return None, None
    buf = bytes(b.read(b.u32(gfx + 8), 0x800))
    sid = b.read(SPRITE_IDS + 1, 1)[0]
    attr2 = b.u16(SPRITES + sid * 0x44 + 4)
    vram = bytes(b.read(0x06010000 + (attr2 & 0x3FF) * 32, 0x800))
    pics = classic_pics()
    name_buf = next((n for n, d in pics.items() if d == buf), None)
    name_vram = next((n for n, d in pics.items() if d == vram), None)
    return name_buf, name_vram
BATTLE_MONS = 0x02023B40     # gBattleMons（1 体 88 バイト）。+0x0C 技 4 つ、+0x24 PP 4 つ
HELD_KEYS = 0x030022E0 + 0x28


@lru_cache(None)
def move_table():
    """技の番号 → (威力, タイプ, 命中)。命中 0 は必ず当たる技"""
    import re
    txt = (TB.PFR / 'src/data/battle_moves.h').read_text(encoding='utf-8')
    ids = TB.consts('include/constants/moves.h', 'MOVE_')
    types = TB.consts('include/constants/pokemon.h', 'TYPE_')
    out = {}
    for name, body in re.findall(r'\[(MOVE_\w+)\]\s*=\s*\{([^}]*)\}', txt, re.S):
        pw = re.search(r'\.power\s*=\s*(\d+)', body)
        ty = re.search(r'\.type\s*=\s*(TYPE_\w+)', body)
        ac = re.search(r'\.accuracy\s*=\s*(\d+)', body)
        if name in ids and pw and ty and ac:
            out[ids[name]] = (int(pw.group(1)), types.get(ty.group(1), 0), int(ac.group(1)))
    return out


def move_power():
    return {k: v[0] for k, v in move_table().items()}


@lru_cache(None)
def type_chart():
    """(技のタイプ, 受けるタイプ) → 倍率（gTypeEffectiveness。書いてない組は 1）"""
    import re
    txt = (TB.PFR / 'src/battle_main.c').read_text(encoding='utf-8')
    body = txt[txt.index('const u8 gTypeEffectiveness'):]
    body = body[:body.index('};')]
    types = TB.consts('include/constants/pokemon.h', 'TYPE_')
    mul = {'TYPE_MUL_NO_EFFECT': 0.0, 'TYPE_MUL_NOT_EFFECTIVE': 0.5, 'TYPE_MUL_SUPER_EFFECTIVE': 2.0, 'TYPE_MUL_NORMAL': 1.0}
    out = {}
    for atk, dfn, m in re.findall(r'(TYPE_\w+),\s*(TYPE_\w+),\s*(TYPE_MUL_\w+)', body):
        if atk in types and dfn in types:
            out[(types[atk], types[dfn])] = mul[m]
    return out


SWIFT = 129          # スピードスター（必ず当たる。効く技が無いときの逃げ道）


def best_move_id(b):
    """場の自分の技のうち、相手（gBattleMons[1]）への 威力 × 相性 × 命中 がいちばん大きいもの。
    どれも効かない（地面技しか無いのにリザードン、など）ときはスピードスター"""
    me = bytes(b.read(BATTLE_MONS, 0x2C))
    foe = bytes(b.read(BATTLE_MONS + 0x58, 0x2C))
    t1, t2 = foe[0x21], foe[0x22]
    moves = struct.unpack_from('<4H', me, 0x0C)
    mt, tc = move_table(), type_chart()
    best, score = SWIFT, 0.0
    for m in moves:
        if not m or m not in mt:
            continue
        pw, ty, acc = mt[m]
        eff = tc.get((ty, t1), 1.0) * (tc.get((ty, t2), 1.0) if t2 != t1 else 1.0)
        sc = pw * eff * (1.0 if acc == 0 else acc / 100)
        if sc > score:
            best, score = m, sc
    return best


SPLASH = 150


def fight_turn(b, lose=False):
    """試験だけの工夫: 場に出ている自分のポケモン（gBattleMons[0]）の技 4 つを、いま相手にいちばん効く技で
    そろえ、PP も足しておく。こうすればカーソルの位置や画面の開くタイミングに関係なく、A だけで必ずその技が出る。
    相手が替わったら選び直す。変えるのはエミュレーターの戦闘中の自分側のメモリだけ"""
    best = SPLASH if lose else best_move_id(b)
    raw = bytes(b.read(BATTLE_MONS, 0x2C))
    moves = struct.unpack_from('<4H', raw, 0x0C)
    if moves != (best,) * 4 or raw[0x24] < 5:
        b.write(BATTLE_MONS + 0x0C, struct.pack('<4H', best, best, best, best))
        b.write(BATTLE_MONS + 0x24, bytes([30, 30, 30, 30]))
    b.press(A, frames=4, after=30)


def switch_in(b):
    """手持ちの画面: 元気なポケモンまで下へ動いて A →「いれかえる」A"""
    mine = bytes(b.read(PLAYER_PARTY, 600))
    alive = [i for i in range(6) if any(mine[i * 100:i * 100 + 4]) and struct.unpack_from('<H', mine, i * 100 + 86)[0] > 0]
    if not alive:
        b.press(A, frames=4, after=30); return
    for k in (UP,) * 6:
        b.press(k, frames=3, after=5)
    for _ in range(alive[0]):
        b.press(DOWN, frames=3, after=6)
    b.press(A, frames=4, after=20)
    b.press(A, frames=4, after=40)


def party_summary(raw):
    out = []
    for i in range(6):
        r = raw[i * 100:(i + 1) * 100]
        if not any(r[:4]):
            continue
        d = P.decode(r[:80])
        lv, hp, mhp = r[84], *struct.unpack_from('<HH', r, 86)
        out.append({'species': d['species'], 'level': lv, 'hp': hp, 'max_hp': mhp, 'moves': d['moves']})
    return out


def shot(b, name, log):
    p = b.shot()
    if p:
        OUT.mkdir(parents=True, exist_ok=True)
        dst = OUT / f'{name}.png'
        dst.write_bytes(Path(p).read_bytes())
        log.append(f'  画面: {dst}')


LAUNCH_EMU = 0x0203A900     # 入口の置き場（実機と同じ）
INTR_VBLANK = 0x03002740
PAL_FADE = 0x020379E8
MAP_HEADER = 0x02036D2C     # gMapHeader（+4 events）


def ow_expected(frame):
    """field_red.s の expand と同じ: 2bpp 4 タイル → 4bpp 16×32（上半分は透明）"""
    out = bytearray(128)
    for t in range(4):
        for y in range(8):
            lo, hi = frame[t * 16 + y * 2], frame[t * 16 + y * 2 + 1]
            for p in range(4):
                c = []
                for x in (2 * p, 2 * p + 1):
                    c.append(((lo >> (7 - x)) & 1) | (((hi >> (7 - x)) & 1) << 1))
                out.append(c[0] | c[1] << 4)
    return bytes(out)


def find_obj(b, local_id):
    raw = bytes(b.read(OBJ.BASE, OBJ.SIZE * 16))
    for i in range(16):
        o = OBJ.parse(raw, i)
        if o.get('active') and o['id'] == local_id:
            return o, raw[i * OBJ.SIZE:(i + 1) * OBJ.SIZE]
    return None, None


def field_setup(b, near, say, errs, log):
    """フィールドの処理を入れ、近くの NPC の一時台本（warp）で自宅 2 階へ飛び、出てきたレッドを返す"""
    blob, f, sb2data = MB.build_field()
    sb1 = b.u32(SB1PTR)
    b.write(sb1 + MB.FIELD_OFF, blob)
    b.write(b.u32(SB2PTR) + MB.FIELD_SB2_OFF, sb2data)
    launch, saved_at = MB.build_launch(LAUNCH_EMU)
    b.write(LAUNCH_EMU, launch)
    b.write(saved_at, struct.pack('<I', b.u32(INTR_VBLANK)))
    b.write(0x02037020, bytes(4))                   # sStartMenuCallback の残りを消す（install_red.py と同じ）
    b.write(INTR_VBLANK, struct.pack('<I', LAUNCH_EMU | 1))
    say(f'フィールドの処理 {len(blob)} バイトを SB1+0x{MB.FIELD_OFF:X}、入口 {len(launch)} バイトを {LAUNCH_EMU:08X} に入れた')
    gx, gy = 8, 6                                 # 着く所（ファミコンの右、レッドから 2 マス）
    warp = bytes([0x39, f['map'][0], f['map'][1], 0xFF]) + struct.pack('<hh', gx, gy) + bytes([0x27, 0x02])
    b.write(sb1 + RS.OFF_SUM, RS.build(warp, near['map_group'], near['map_num'], near['id']))
    b.press(A, frames=8, after=10)
    fades = []
    for _ in range(40):
        b.run(0.05)
        fades.append(bytes(b.read(PAL_FADE, 12)).hex())
    t0 = time.time()
    while time.time() - t0 < 20:
        b.run(0.5)
        sb1 = b.u32(SB1PTR)
        loc = bytes(b.read(sb1 + 4, 2))
        if tuple(loc) == tuple(f['map']) and b.u32(CB1) == FIELD_CB1:
            break
    else:
        errs.append('自宅 2 階に着かない'); return None
    say(f'自宅 2 階に着いた（SB1 {sb1:08X}）')
    say('  gPaletteFade の候補（暗転中→あと）: ' + ' / '.join(sorted(set(fades))[:6]) + ' → ' + bytes(b.read(PAL_FADE, 12)).hex())
    red = None
    t0 = time.time()
    while time.time() - t0 < 5 and red is None:
        b.run(0.2)
        red, raw = find_obj(b, f['local_id'])
    if red is None:
        errs.append('レッドが出てこない'); return None
    b.run(0.5)
    red, raw = find_obj(b, f['local_id'])
    say(f'レッドが出た: 番号 {red["id"]}・({red["x"]},{red["y"]})（{f["x"]},{f["y"]} のはず）・gfx {raw[5]}・向き {raw[0x18] & 15}')
    if (red['x'], red['y']) != (f['x'], f['y']):
        errs.append('レッドの場所が違う')
    spr = SPRITES + raw[4] * 0x44
    images = b.u32(spr + 0x0C)
    want_tbl = b.u32(SB1PTR) + MB.FIELD_BUF_OFF
    attr2 = b.u16(spr + 4)
    vram = bytes(b.read(0x06010000 + (attr2 & 0x3FF) * 32, 256))
    ow = (MB.DATA / 'graphics' / 'red_ow.2bpp').read_bytes()
    face = raw[0x18] & 15
    fi = 0 if face == 1 else 1 if face == 2 else 2
    want = ow_expected(ow[fi * 64:fi * 64 + 64])
    pal = (attr2 >> 12) & 15
    cols = struct.unpack('<4H', bytes(b.read(0x02037528 + 0x200 + pal * 32, 8)))
    say(f'  images {images:08X}（{want_tbl:08X} のはず）・VRAM のタイル {"初代と一致" if vram == want else "不一致"}・'
        f'パレット {pal} の 1〜3 番 {[hex(c) for c in cols[1:]]}')
    if images != want_tbl:
        errs.append('レッドのスプライトの images が自前の表になっていない')
    if vram != want:
        errs.append('レッドの VRAM が初代の絵になっていない')
    shot(b, 'red_field_01', log)
    if not walk(b, red['x'], red['y']):              # レッドの隣まで歩いて、レッドの方を向く
        errs.append('レッドの隣に立てない'); return None
    return red


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--obj', type=int, default=None, help='台本を結びつける NPC の番号（省くと、近い順に歩いて隣に立てる人を選ぶ）')
    ap.add_argument('--no-flash', action='store_true', help='区画 30・31 を書かない（FRLG の絵のまま戦う）')
    ap.add_argument('--sav', default=None, help='使うセーブ（省くと bench.SAV＝いちばん新しい実機のセーブ）')
    ap.add_argument('--field', action='store_true', help='自宅 2 階に飛び、常駐が出すレッド（初代の姿）と戦う')
    ap.add_argument('--launch', type=lambda v: int(v, 0), default=None, help='入口の置き場（例 0x030049E8。IWRAM の候補を試す）')
    ap.add_argument('--lose', action='store_true', help='自分の手持ちを HP 1 にして「はねる」だけで戦い、負ける道を通す')
    ap.add_argument('--decline', action='store_true', help='「しょうぶを うけますか？」で いいえ を選ぶ道を通す')
    ap.add_argument('--weak', action='store_true', help='レッドの手持ちを Lv5 にする（勝つ道の試験）')
    a = ap.parse_args()
    global LAUNCH_EMU
    if a.launch:
        LAUNCH_EMU = a.launch
    cfg = TB.load()
    if a.weak:
        cfg = json.loads(json.dumps(cfg))
        for m in cfg['party']:
            m['level'] = 5
    script, party, info = MB.build(cfg=cfg)   # 動かす人はレッドの番号（--field で無いときは、結びつけた NPC に合わせて組み直す）
    err = MB.check_sled(script, info)
    log, errs = [], []
    say = lambda s: (log.append(s), print(s, flush=True))
    say(f'RamScript {len(script)} バイト・手持ち {len(party)} バイト・滑り台 {err or "合格"}')
    with Bench(**({'sav': a.sav} if a.sav else {})) as b:
        b.to_field()
        sb1, sb2 = b.u32(SB1PTR), b.u32(SB2PTR)
        raw = bytes(b.read(OBJ.BASE, OBJ.SIZE * 8))
        objs = [OBJ.parse(raw, i) for i in range(8)]
        me = OBJ.player(objs)
        cands = [o for o in OBJ.npcs(objs) if a.obj is None or o['id'] == a.obj]
        cands.sort(key=lambda o: abs(o['x'] - me['x']) + abs(o['y'] - me['y']))
        tgt = None
        for o in cands:                              # 歩いて隣に立てる NPC を選ぶ（カウンターの奥は届かない）
            if walk(b, o['x'], o['y']):
                tgt = o
                break
        if tgt is None:
            print('不合格: 隣に立てる NPC が無い'); return 1
        if a.field:
            tgt = field_setup(b, tgt, say, errs, log)
            if tgt is None:
                say('不合格:\n  ' + '\n  '.join(errs)); return 1
            sb1, sb2 = b.u32(SB1PTR), b.u32(SB2PTR)
        if not a.no_flash:                           # 区画 30・31 に常駐コードと初代の絵を書く
            img, finfo = MB.build_flash()
            stub, vars_at = FL.build_stub()
            for i, sec in enumerate((30, 31)):
                b.write(FL.BUF, img[i * 4096:(i + 1) * 4096])
                r = FL.call(b, stub, vars_at, FL.PROGRAM, sec, FL.BUF)
                if r != 0:
                    errs.append(f'区画 {sec} に書けない')
            say(f'区画 30・31 に書いた（{finfo["end"]} バイト、常駐 {finfo["hook"]} バイト）')
        if not a.field:
            script, party, info = MB.build(cfg=cfg, local_id=tgt['id'])
        b.write(sb2 + 0x160, party)
        b.write(sb1 + RS.OFF_SUM, RS.build(script, tgt['map_group'], tgt['map_num'], tgt['id']))
        for off, data in info['sb1_extra']:          # 台本に入りきらない文
            b.write(sb1 + off, data)
        say(f'SB1 {sb1:08X} SB2 {sb2:08X}／NPC {tgt["id"]}（{tgt["x"]},{tgt["y"]}）に結びつけた')
        mine0 = party_summary(bytes(b.read(PLAYER_PARTY, 600)))
        if a.lose:                                   # 負ける道: 先頭を HP 1、ほかを HP 0 にする（エミュの RAM だけ）
            for i in range(6):                       # 1 匹倒れたら負けなので、手持ちの画面の操作を通らない
                if any(b.read(PLAYER_PARTY + i * 100, 4)):
                    b.write(PLAYER_PARTY + i * 100 + 86, struct.pack('<H', 1 if i == 0 else 0))

        b.press(A, frames=8, after=60)
        shot(b, 'red_01_before', log)
        started = False
        dlg = MB.load_all()[1]
        for i in range(len(dlg['before'])):          # 前のせりふを送る
            b.press(A, frames=8, after=40)
        b.run(0.8)
        shot(b, 'red_01b_question', log)             # しょうぶを うけますか？
        if a.decline:
            b.press(B_, frames=8, after=40)          # いいえ
            for _ in range(len(dlg['no']) + 1):
                b.press(B_, frames=8, after=40)
            b.run(1.0)
            cb1 = b.u32(CB1)
            red_ok = True
            if a.field:
                f = {**MB.FIELD_DEFAULT, **MB.load_all()[2].get('field', {})}
                red_ok = find_obj(b, f['local_id'])[0] is not None
            p0 = here(b)
            for k in ('DOWN', 'LEFT', 'RIGHT', 'UP'):
                b.press(KEY[k], frames=16, after=16)
                if here(b) != p0:
                    break
            moved = here(b) != p0
            say(f'いいえ: 戦闘 {"無し" if cb1 == FIELD_CB1 else "あり"}・レッド {"いる" if red_ok else "いない"}・動ける {moved}')
            if cb1 != FIELD_CB1: errs.append('いいえ なのに戦闘が始まった')
            if not red_ok: errs.append('いいえ のあとレッドが消えた')
            if not moved: errs.append('いいえ のあと動けない')
            say('合格' if not errs else '不合格:\n  ' + '\n  '.join(errs))
            return 1 if errs else 0
        b.press(A, frames=8, after=40)               # はい
        for i in range(len(dlg['yes'])):
            b.press(A, frames=8, after=40)
        b.run(1.0)                                   # 白く光る
        for i in range(len(dlg['yes_after_flash'])):
            b.press(A, frames=8, after=20)
        b.run(0.4)
        shot(b, 'red_02_mono', log)                  # 画面が一瞬モノクロになる
        faded = struct.unpack('<256H', bytes(b.read(0x02037528, 512)))     # BG の 256 色
        n_gray = sum(((c & 31) == ((c >> 5) & 31) == ((c >> 10) & 31)) for c in faded)
        gray = n_gray >= 200                         # 切り替えの演出（ボールの絵など）が自分の色を少し入れる
        say(f'戦闘に入る前の色: BG 256 色のうち灰色 {n_gray}')
        if not gray:
            errs.append('戦闘に入る前に画面がモノクロになっていない')
        classic = MB.load_all()[2].get('classic_audio') and MB.GB_ROM.exists() and not a.no_flash
        trans_bgm = []
        for i in range(40):                          # 画面の切り替えが終わって戦闘に入るまで（押さずに待つ）
            cb2 = b.u32(0x030022E4)
            if classic and b.u32(CB1) == FIELD_CB1:      # 場面転換の間の曲（初代の曲がフィールドのヒープで鳴っているはず）
                bgm = b.u32(0x084617C8)
                trans_bgm.append((b.u32(bgm), b.u32(bgm + 4)))
            say(f'  {i * 0.5:4.1f} 秒 cb1 {b.u32(CB1):08X} cb2 {cb2:08X} 型 {b.u32(BATTLE_TYPE):X}')
            if b.u32(CB1) != FIELD_CB1:
                started = True
                break
            b.run(0.5)
        if classic:
            say('場面転換の間の曲（見出し, status）: ' + ' '.join(f'{h:08X}/{st:X}' for h, st in trans_bgm))
            if not trans_bgm or any(not (0x02000000 <= h < 0x02040000) or st & 0x80000000 or (st & 7) != 7
                                    for h, st in trans_bgm):
                errs.append('場面転換の間に初代の曲が鳴っていない（第 3 世代の曲か無音）')
        if not started:
            errs.append('戦闘が始まらない')
            shot(b, 'red_02_nobattle', log)
        else:
            # 肩書き: 始めの文が出る間、戦闘の文章（gDisplayedStringBattle）を 0.1 秒ごとに見る
            ev = MB.load_all()[2]
            key = MB.gametext.encode(ev.get('title_from', 'しゅじんこう'), end=False)
            repl = MB.gametext.encode(ev.get('title', 'しゅじんこう'), end=False)
            saw_key = saw_repl = False
            for k in range(40):
                b.run(0.1)
                st = bytes(b.read(DISP_STR, 64))
                saw_key |= key in st
                saw_repl |= st.startswith(repl)
                if k == 25:
                    shot(b, 'red_03b_title', log)
            if not a.no_flash:
                nb, nv = enemy_pic(b)
                say(f'始めの絵: 置き場 {nb}・VRAM {nv}（red のはず）')
                if nb != 'red' or nv != 'red':
                    errs.append('始めのレッドの絵が初代になっていない')
            say(f'肩書き: 置き換えた文が出た {saw_repl}／元の肩書きが残っていた {saw_key}／常駐の口 {b.u32(0x03002740):08X}')
            if ev.get('title') and (saw_key or not saw_repl):
                errs.append('肩書きが置き換わっていない')
            bt = b.u32(BATTLE_TYPE)
            enemy = party_summary(bytes(b.read(ENEMY_PARTY, 600)))
            say(f'戦闘の型 0x{bt:X}（0x808 のはず）')
            for m in enemy:
                say(f'  相手 種族 {m["species"]} Lv{m["level"]} HP {m["hp"]}/{m["max_hp"]} 技 {m["moves"]}')
            want = [TB.species_id(m['species']) for m in cfg['party']]
            if [m['species'] for m in enemy] != want:
                errs.append(f'相手の手持ちが違う: {[m["species"] for m in enemy]} / {want}')
            if bt & 0x808 != 0x808:
                errs.append('e-Reader 型になっていない')
            shot(b, 'red_03_intro', log)
            battle_cb2 = b.u32(GMAIN_CB2)
            last_pic, seen_foe, shot_at = None, set(), {}
            saw_victory = {'gen3': False, 'gb': 0, 'battle': b.u32(b.u32(0x084617C8))}
            t0 = time.time()
            n = 0
            while b.u32(CB1) != FIELD_CB1 and time.time() - t0 < 900:
                n += 1
                if b.u32(GMAIN_CB2) != battle_cb2:
                    switch_in(b)                 # 倒れて手持ちの画面が出た
                else:
                    fight_turn(b, a.lose)
                hdr_now = b.u32(b.u32(0x084617C8))   # いま BGM で鳴っている曲の見出し
                if hdr_now == 0x086A3C10:
                    saw_victory['gen3'] = True       # 第 3 世代の勝利の曲（MUS_VICTORY_TRAINER）のまま
                elif b.read(OUTCOME, 1)[0] == 1 and 0x02000000 <= hdr_now < 0x02040000 and hdr_now != saw_victory['battle']:
                    saw_victory['gb'] = hdr_now
                if n == 3:
                    shot(b, 'red_04_battle', log)
                    ev_cfg = MB.load_all()[2]
                    bgm = b.u32(0x084617C8)              # gMPlayInfo_BGM（+0 songHeader、+4 status）
                    if ev_cfg.get('classic_audio') and MB.GB_ROM.exists() and not a.no_flash:
                        gfx = b.u32(0x02023F78)
                        s3 = b.u32(gfx + 16) if gfx else 0
                        head, st = b.u32(bgm), b.u32(bgm + 4)
                        nrel = struct.unpack('<H', bytes(b.read(s3, 2)))[0] if s3 else 0
                        want_h = s3 + ((2 + 2 * nrel + 3) & ~3)      # gb_music.build の形: 番地を直す表のうしろが見出し
                        say(f'初代の曲: 見出し {head:08X}（sprites[3] {s3:08X} の表のうしろ {want_h:08X} のはず）、status {st:08X}')
                        if head != want_h or st & 0x80000000 or (st & 7) != 7:
                            errs.append('初代の曲が鳴っていない')
                        si = b.u32(0x03007FF0)
                        cg = b.u32(si + 0x1C)
                        for k in range(4):
                            rows = []
                            for c in range(3):
                                ch = bytes(b.read(cg + 0x40 * c, 0x10))
                                rows.append(f'ch{c + 1} 状態 {ch[0]:02X} key {ch[8]} 音量 {ch[9]}/{ch[10]}')
                            say('GB 音源: ' + '、'.join(rows))
                            b.run(0.25)
                        heard = b.u32(bgm)
                        if heard != head:
                            errs.append('初代の曲が途中で止まった')
                    else:
                        song = b.u16(0x030010C0)             # sCurrentMapMusic（PlayNewMapMusic 0x08074A30 の literal）
                        want_song = ev_cfg.get('battle_bgm', 299)
                        say(f'戦闘の曲 {song}（{want_song} のはず）')
                        if song != want_song:
                            errs.append('戦闘の曲が差し替わっていない')
                    if not a.no_flash:                   # 敵の HP の枠・バーが灰色のパレットを使っているか
                        sp = bytes(b.read(SPRITES, 0x44 * 64))
                        found = []
                        for i in range(64):
                            e = sp[i * 0x44:(i + 1) * 0x44]
                            if not e[0x3E] & 1:
                                continue
                            tmpl = struct.unpack_from('<I', e, 0x14)[0]
                            if tmpl in (0x08216624, 0x0821668C):
                                pn = struct.unpack_from('<H', e, 4)[0] >> 12
                                cols = struct.unpack('<16H', bytes(b.read(0x02037528 + 0x200 + pn * 32, 32)))
                                gray = all((c & 31) == ((c >> 5) & 31) == ((c >> 10) & 31) for c in cols)
                                found.append((hex(tmpl), pn, gray))
                        say(f'敵の枠・バーのスプライト（型, パレット, 灰色）: {found}')
                        if not found or not all(g for _, _, g in found):
                            errs.append('敵の HP の枠・バーが灰色になっていない')
                        if any(pn < 4 for _, pn, _ in found):
                            errs.append('灰色の枠がポケモン用に予約されたパレット（0〜3）を使っている')
                        mine_pal = struct.unpack('<16H', bytes(b.read(0x02037528 + 0x200, 32)))   # 自分のポケモン（OBJ 0 番）
                        n_col = sum(not ((c & 31) == ((c >> 5) & 31) == ((c >> 10) & 31)) for c in mine_pal[1:])
                        say(f'自分のポケモンのパレット（OBJ 0 番）の色のある色: {n_col} / 15')
                        if n_col < 3:
                            errs.append('自分のポケモンのパレットまで灰色になった')
                if n in (6, 9):
                    shot(b, f'red_04_battle_{n}', log)
                if n == 7 and os.environ.get('RED_QUAKE_SHOTS'):   # じしんの揺れの最中を細かく撮る（調べもの用）
                    for k in range(12):
                        b.run(0.08)
                        shot(b, f'quake_{k:02d}', log)
                if not a.no_flash and b.u32(CB1) != FIELD_CB1:
                    foe = b.u16(BATTLE_MONS + 0x58)
                    nb, nv = enemy_pic(b)
                    key = (foe, nb, nv)
                    if key != last_pic:
                        last_pic = key
                        say(f'  敵 種族 {foe}: 置き場 {nb}・VRAM {nv}')
                        if foe and foe not in seen_foe and nb and nv:
                            seen_foe.add(foe)
                            shot_at[foe] = n + 2         # ボールから出る光が消えてから写す
                    if shot_at.get(foe) == n and nb and nv:
                        shot(b, f'red_04_foe_{foe}', log)
            if b.u32(CB1) != FIELD_CB1:
                errs.append('戦闘が終わらない（15 分）')
        if started:
            out = b.read(OUTCOME, 1)[0]
            if out == 1 and MB.load_all()[2].get('classic_audio') and MB.GB_ROM.exists() and not a.no_flash:
                say(f'勝利の曲: 初代 {saw_victory["gb"]:08X}（0 でないはず）・第 3 世代が聞こえた {saw_victory["gen3"]}')
                if not saw_victory['gb'] or saw_victory['gen3']:
                    errs.append('勝利の曲が初代に替わっていない')
            b.run(1.0)
            sb1b = b.u32(SB1PTR)
            if not a.no_flash and out == 1 and len(seen_foe) < 6:
                errs.append(f'初代の絵になった敵が {len(seen_foe)} 匹だけ（6 匹のはず）')
            if out != (2 if a.lose else 1):
                errs.append(f'結果が {"負け" if a.lose else "勝ち"} になっていない（{out}）')
            say(f'戦闘の結果 {out}（1 勝ち 2 負け）／SB1 {sb1:08X} → {sb1b:08X}（ずれ {sb1b - sb1:+d}）')
            shot(b, 'red_05_after', log)
            # せりふは B で送る（A だと台本が終わったあとにもう一度話しかけて、2 回目の戦闘が始まってしまう）
            for k in range(26 if a.lose else 14):    # 負けは「めのまえが まっくらに」→ 回復の会話まで送る
                b.press(B_, frames=8, after=50)
                if k == 3:
                    shot(b, 'red_05b_tv', log)
            b.run(4.0)                               # 数秒の無音 → 元の曲
            res = b.u16(VAR_RESULT)
            say(f'VAR_RESULT {res}')
            if not a.lose and res != out:
                errs.append(f'台本が戦闘のあとに続いていない（VAR_RESULT {res}・結果 {out}）')
            sb1n = b.u32(SB1PTR)
            done = bool(b.read(sb1n + 0xEE0 + (MB.FLAG_DONE >> 3), 1)[0] >> (MB.FLAG_DONE & 7) & 1)
            say(f'終わりの旗 0x{MB.FLAG_DONE:X}: {done}（勝ちなら True・負けなら False のはず）')
            if done != (out == 1):
                errs.append('終わりの旗が結果と合わない')
            if a.lose:
                loc = tuple(b.read(sb1n + 4, 2))
                say(f'負けたあとの場所 {loc}（目の前が真っ暗 → 最後に回復した所）')
                if a.field and loc == tuple(MB.FIELD_DEFAULT['map']):
                    errs.append('負けたのに自宅 2 階のまま（目の前が真っ暗にならない）')
            mine = party_summary(bytes(b.read(PLAYER_PARTY, 600)))
            hurt = [m for m in mine if m['hp'] != m['max_hp']]
            say(f'回復: {"全員満タン" if not hurt else hurt}')
            if hurt:
                errs.append('戦闘のあとに回復していない')
            hdr = bytes(b.read(b.u32(SB1PTR) + RS.OFF_HDR, 4))
            if hdr[0] != 0x33:
                errs.append('RamScript が消えた')
            hook = b.u32(0x03002740)
            say(f'戦闘のあとの VBlank の口 {hook:08X}（常駐が外れていれば 0x0800071D のような ROM の番地）')
            if MB.HOOK_BASE <= hook < MB.HOOK_LIMIT:
                errs.append('戦闘のあとも常駐が外れていない')
            # 動けるか（台本が release まで行ったか）
            p0 = here(b)
            for k in ('DOWN', 'UP', 'LEFT', 'RIGHT'):
                b.press(KEY[k], frames=16, after=16)
                if here(b) != p0:
                    break
            if here(b) == p0:
                errs.append('戦闘のあと動けない（台本が終わっていない）')
            shot(b, 'red_06_end', log)
            # 曲が鳴っているか（gMPlayTable[0].info = BGM の MusicPlayerInfo。+4 status: 下位 16 ビット = 鳴っている
            # トラック、最上位 = 一時停止）。台本の最後の無音のあと、元の曲に戻っているはず
            bgm = b.u32(0x084617C8)
            st = b.u32(bgm + 4)
            say(f'台本のあとの曲: 番号 {b.u16(0x030010C0)}、status {st:08X}（一時停止でなく、鳴っているトラックがあるはず）')
            if st & 0x80000000 or not st & 0xFFFF:
                errs.append('台本のあと曲が鳴っていない')
            if a.field and not a.lose:               # 勝ったあと: レッドが消え、ファミコンの台本が差し替わる
                f = {**MB.FIELD_DEFAULT, **MB.load_all()[2].get('field', {})}
                red, raw = find_obj(b, f['local_id'])
                say(f'勝ったあとのレッド: {"いない" if red is None else "まだいる"}')
                if red is not None:
                    errs.append('勝ったあともレッドが消えない')
                ev_ptr = b.u32(MAP_HEADER + 4)
                want_ev = b.u32(SB1PTR) + MB.FIELD_BUF_OFF
                say(f'gMapHeader.events {ev_ptr:08X}（{want_ev:08X} のはず）')
                if ev_ptr != want_ev:
                    errs.append('ファミコンの台本が差し替わっていない（gMapHeader.events）')
                if walk(b, f.get('famicom_x', 6), f.get('famicom_y', 5)):   # ファミコンを調べる
                    b.press(A, frames=8, after=60)
                    shot(b, 'red_07_famicom1', log)
                    b.press(A, frames=8, after=60)
                    shot(b, 'red_07_famicom2', log)
                    b.press(A, frames=8, after=60)
                    shot(b, 'red_07_famicom3', log)
                    b.press(A, frames=8, after=60)
                    b.run(1.0)
                else:
                    errs.append('ファミコンの前に立てない')
                hook = b.u32(INTR_VBLANK)
                say(f'戦ったあとの VBlank の口 {hook:08X}（入口 {LAUNCH_EMU | 1:08X} に戻っているはず）')
                if hook != LAUNCH_EMU | 1:
                    errs.append('戦ったあと VBlank の口が入口に戻っていない')
                # レポートの画面が開いたら入口が自分で外れるか（sStartMenuCallback を StartCB_Save2 にして見る。
                # メニューが閉じている間はゲームはこの値を呼ばないので、見たら元に戻す）
                START_CB, SAVE2 = 0x02037020, 0x08072581
                _, saved_at = MB.build_launch(LAUNCH_EMU)
                nxt = b.u32(saved_at)
                keep = b.u32(START_CB)
                b.write(START_CB, struct.pack('<I', SAVE2))
                b.step_frames(3)
                hook2 = b.u32(INTR_VBLANK)
                b.write(START_CB, struct.pack('<I', keep))
                say(f'レポートの画面で VBlank の口 {hook2:08X}（入口が外れて {nxt:08X} のはず）')
                if hook2 != nxt:
                    errs.append('レポートの画面が開いても入口が外れない')
            say(f'自分の手持ち（前）{[(m["species"], m["level"]) for m in mine0]}')
    say('合格' if not errs else '不合格:\n  ' + '\n  '.join(errs))
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / f'run_emu_red{"_weak" if a.weak else ""}{"_lose" if a.lose else ""}.txt').write_text('\n'.join(log), encoding='utf-8')
    return 1 if errs else 0


if __name__ == '__main__':
    sys.exit(main())
