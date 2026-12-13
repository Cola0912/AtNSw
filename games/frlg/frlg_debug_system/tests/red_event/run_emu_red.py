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
import struct
import sys
import time
from functools import lru_cache
from pathlib import Path

SYS = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(SYS / 'tools' / 'emu'), str(SYS / 'tools' / 'installer'), str(SYS / 'tests' / 'harness'),
                str(SYS / 'tools' / 'red_event')]
import module_builder as MB  # noqa: E402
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


def walk(b, nx, ny):
    px, py = here(b)
    tx, ty, face = W.side(px, py, nx, ny)
    W.walk_to(lambda: here(b), lambda k: b.press(KEY[k], frames=18, after=14), tx, ty, limit=120)
    if here(b) != (tx, ty):
        return False
    b.press(KEY[face], frames=4, after=10)
    return True


GMAIN_CB2 = 0x030022E4
DISP_STR = 0x020228F8       # gDisplayedStringBattle
BATTLE_MONS = 0x02023B40     # gBattleMons（1 体 88 バイト）。+0x0C 技 4 つ、+0x24 PP 4 つ
HELD_KEYS = 0x030022E0 + 0x28


@lru_cache(None)
def move_power():
    import re
    txt = (TB.PFR / 'src/data/battle_moves.h').read_text(encoding='utf-8')
    ids = TB.consts('include/constants/moves.h', 'MOVE_')
    out = {}
    for name, body in re.findall(r'\[(MOVE_\w+)\]\s*=\s*\{([^}]*)\}', txt, re.S):
        m = re.search(r'\.power\s*=\s*(\d+)', body)
        if name in ids and m:
            out[ids[name]] = int(m.group(1))
    return out


def best_move(b):
    """いま場に出ている自分のポケモンの技のうち、PP が残っていていちばん威力の高いもの（0〜3）"""
    raw = bytes(b.read(BATTLE_MONS, 0x2C))
    moves = struct.unpack_from('<4H', raw, 0x0C)
    pp = raw[0x24:0x28]
    pw = move_power()
    cand = [(pw.get(m, 0), -i, i) for i, m in enumerate(moves) if m and pp[i]]
    return max(cand)[2] if cand else 0


def fight_turn(b):
    """試験だけの工夫: 場に出ている自分のポケモン（gBattleMons[0]）の技 4 つを、いちばん威力の高い技で
    そろえ、PP も足しておく。こうすればカーソルの位置や画面の開くタイミングに関係なく、A だけで必ずその技が出る
    （前はカーソルを動かすボタンが技の画面が開く前に効かず、リサイクルを選び続けていた）。
    変えるのはエミュレーターの戦闘中の自分側のメモリだけ"""
    raw = bytes(b.read(BATTLE_MONS, 0x2C))
    moves = struct.unpack_from('<4H', raw, 0x0C)
    if len(set(moves)) != 1 or raw[0x24] < 5:
        best = moves[best_move(b)]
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


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--obj', type=int, default=4, help='台本を結びつける NPC の番号（タマムシのセンター 1 階の右下の人＝4）')
    ap.add_argument('--weak', action='store_true', help='レッドの手持ちを Lv5 にする（勝つ道の試験）')
    a = ap.parse_args()
    cfg = TB.load()
    if a.weak:
        cfg = json.loads(json.dumps(cfg))
        for m in cfg['party']:
            m['level'] = 5
    script, party, info = MB.build(cfg=cfg)
    err = MB.check_sled(script, info)
    log, errs = [], []
    say = lambda s: (log.append(s), print(s, flush=True))
    say(f'RamScript {len(script)} バイト・手持ち {len(party)} バイト・滑り台 {err or "合格"}')
    with Bench() as b:
        b.to_field()
        sb1, sb2 = b.u32(SB1PTR), b.u32(SB2PTR)
        raw = bytes(b.read(OBJ.BASE, OBJ.SIZE * 8))
        objs = [OBJ.parse(raw, i) for i in range(8)]
        me = OBJ.player(objs)
        cands = [o for o in OBJ.npcs(objs) if o['id'] == a.obj]
        tgt = None
        for o in cands:                              # 歩いて隣に立てる NPC を選ぶ（カウンターの奥は届かない）
            if walk(b, o['x'], o['y']):
                tgt = o
                break
        if tgt is None:
            print('不合格: 隣に立てる NPC が無い'); return 1
        b.write(sb2 + 0x160, party)
        b.write(sb1 + RS.OFF_SUM, RS.build(script, tgt['map_group'], tgt['map_num'], tgt['id']))
        say(f'SB1 {sb1:08X} SB2 {sb2:08X}／NPC {tgt["id"]}（{tgt["x"]},{tgt["y"]}）に結びつけた')
        mine0 = party_summary(bytes(b.read(PLAYER_PARTY, 600)))
        b.press(A, frames=8, after=60)
        shot(b, 'red_01_before', log)
        started = False
        for i in range(len(MB.load_all()[1]['before'])):       # 前のせりふを送る
            b.press(A, frames=8, after=40)
        for i in range(40):                          # 画面の切り替えが終わって戦闘に入るまで（押さずに待つ）
            cb2 = b.u32(0x030022E4)
            say(f'  {i * 0.5:4.1f} 秒 cb1 {b.u32(CB1):08X} cb2 {cb2:08X} 型 {b.u32(BATTLE_TYPE):X}')
            if b.u32(CB1) != FIELD_CB1:
                started = True
                break
            b.run(0.5)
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
            t0 = time.time()
            n = 0
            while b.u32(CB1) != FIELD_CB1 and time.time() - t0 < 900:
                n += 1
                if b.u32(GMAIN_CB2) != battle_cb2:
                    switch_in(b)                 # 倒れて手持ちの画面が出た
                else:
                    fight_turn(b)
                if n == 3:
                    shot(b, 'red_04_battle', log)
            if b.u32(CB1) != FIELD_CB1:
                errs.append('戦闘が終わらない（15 分）')
        if started:
            out = b.read(OUTCOME, 1)[0]
            b.run(1.0)
            sb1b = b.u32(SB1PTR)
            say(f'戦闘の結果 {out}（1 勝ち 2 負け）／SB1 {sb1:08X} → {sb1b:08X}（ずれ {sb1b - sb1:+d}）')
            shot(b, 'red_05_after', log)
            # せりふは B で送る（A だと台本が終わったあとにもう一度話しかけて、2 回目の戦闘が始まってしまう）
            for _ in range(8):
                b.press(B_, frames=8, after=40)
            b.run(1.5)
            res = b.u16(VAR_RESULT)
            say(f'VAR_RESULT {res}')
            if res != out:
                errs.append(f'台本が戦闘のあとに続いていない（VAR_RESULT {res}・結果 {out}）')
            mine = party_summary(bytes(b.read(PLAYER_PARTY, 600)))
            hurt = [m for m in mine if m['hp'] != m['max_hp']]
            say(f'回復: {"全員満タン" if not hurt else hurt}')
            if hurt:
                errs.append('戦闘のあとに回復していない')
            hdr = bytes(b.read(b.u32(SB1PTR) + RS.OFF_HDR, 4))
            if hdr[0] != 0x33:
                errs.append('RamScript が消えた')
            hook = b.u32(0x03002740)
            say(f'戦闘のあとの VBlank の口 {hook:08X}（常駐が外れていれば 0x0203A801 以外）')
            if hook == 0x0203A801:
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
            say(f'自分の手持ち（前）{[(m["species"], m["level"]) for m in mine0]}')
    say('合格' if not errs else '不合格:\n  ' + '\n  '.join(errs))
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / f'run_emu_red{"_weak" if a.weak else ""}.txt').write_text('\n'.join(log), encoding='utf-8')
    return 1 if errs else 0


if __name__ == '__main__':
    sys.exit(main())
