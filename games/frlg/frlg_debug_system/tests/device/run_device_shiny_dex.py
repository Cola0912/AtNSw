"""実機: 色違い 200 種（カントー 150・ファイアレッドで手に入る 152 番以降 50）をボックス 5〜11 に入れる（RAM だけ。残すにはレポート）。

  python frlg_debug_system/tests/device/run_device_shiny_dex.py --dry   # 割り当てを見るだけ（実機は読むだけ）
  python frlg_debug_system/tests/device/run_device_shiny_dex.py

- 中身の決め方は tools/installer/shiny_dex.py、手元の検査は shiny_dex_check.py。
- 親の名前と ID はセーブ（SaveBlock2 の +0x00・+0x0A）から写す。書く前に env_check（読むだけ）。
- ボックス 4 は汎用コード用フシギダネ（3・4 番目）の箱なので入れない（2026-12-12 ユーザー）。前に自分が入れた分だけ、
  ハッシュが記録どおりなのを確かめて 0 に戻す。3・4 番目のハッシュが前後で変わらないことも確かめる。
- 書いてよいのは、80 バイトぜんぶ 0 の枠と、前に自分が書いた枠（ハッシュが記録どおり）だけ。
- 書いた所と中身は logs/box_ace/shiny_dex_written.json に残す（元が 0 なので、戻すなら同じ所を 0 で埋める）。
- 必ずフィールドで、ポケモンセンターのパソコンの真下・上向きから始める。
"""
import argparse
import json
import sys
import time
from pathlib import Path

SYS = Path(__file__).resolve().parents[2]
GAME = SYS.parent
sys.path[:0] = [str(SYS / 'tools' / 'installer'), str(GAME / 'scripts'), str(GAME / 'src')]
import give_mon as G  # noqa: E402
import shiny_dex as SD  # noqa: E402
from dump_rom import fnv  # noqa: E402

SB2PTR = 0x0300423C
BOXES = range(5, 12)
OLD_BOX = 4
OUT = GAME / 'logs' / 'box_ace' / 'shiny_dex_written.json'
ZERO = fnv(bytes(G.SLOT))


def runs_of(items, addr_of):
    """[(key, bytes)] を、アドレスが続いている所ごとにまとめる → [(先頭アドレス, bytes, [key...])]"""
    out = []
    for key, data in items:
        a = addr_of(key)
        if out and out[-1][0] + len(out[-1][1]) == a:
            out[-1][1].extend(data); out[-1][2].append(key)
        else:
            out.append([a, bytearray(data), [key]])
    return out


def rare3_mons(tid, sid, ot_name):
    """data/rare3/（tools/installer/rare3.py --save の出力）を読む。親は架空の持ち主なので主人公とは比べない"""
    d = GAME / 'data' / 'rare3'
    lst = json.loads((d / 'list.json').read_text(encoding='utf-8'))['pokemon']
    files = sorted(d.glob('*.pk3'))
    assert len(files) == len(lst), 'rare3 の一覧とファイルの数が合わない'
    out = []
    for f, e in zip(files, lst):
        raw = f.read_bytes()[:80]
        sp = e['species'] if str(e['species']).startswith('SPECIES_') else f"SPECIES_{e['species']}"
        out.append((raw, dict(species=sp, species_id=SD.P.decode(raw)['species'], comment=f"rare3: {e['section']} {e.get('comment') or ''}".strip())))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--dry', action='store_true')
    ap.add_argument('--batch', default='dex', help='dex / extra / dist1 / dist2 をカンマでつないでよい')
    ap.add_argument('--clear-old', action='store_true',
                    help='前に入れて残っている自分の個体（記録とハッシュが一致する物だけ）を 0 にする（2026-12-13 ユーザー「上書きして良い」）')
    ap.add_argument('--home-only', action='store_true',
                    help='HOME に送れる個体だけ（home_rules.reasons が空の物）を入れる（2026-12-13 ユーザー「送れない個体は飛ばして」）')
    ap.add_argument('--fill', action='store_true', help='空きが足りなければ、並びの前から入るだけ入れて残りは次の回に回す')
    ap.add_argument('--redo', default='', help='上書きしてよい枠（箱:番号 をカンマ区切り。ユーザーが許した所だけ）')
    ap.add_argument('--old6v', action='store_true', help='PKHeX で作った PID・個体値を使わず、前の 6V で組み立てる')
    a = ap.parse_args()
    assert not set(BOXES) & G.KEEP_OUT
    SD.use_legal_pidiv(not a.old6v)      # 2026-12-14 ユーザー「作り直して書き直す」: タマゴ以外は PKHeX で合法になる PID・個体値

    import boot
    import box_ace
    import env_check
    import fastio
    from hexpad2_io import Hexpad2, Hexpad2Error
    io = box_ace.Io(note='色違い 200 種')
    try:
        try:                                   # v2 が開いたままなら、何も押さずにそのまま使う
            h = Hexpad2(io); h.read()
            print('v2 は開いたまま', flush=True)
        except Hexpad2Error:
            h = boot.open_v2_module(io)
        print('ACE の環境を確かめる（読むだけ）…', flush=True)
        if not env_check.check(h):
            print('環境に気になる所があるので、書き込まずに止める', flush=True)
            h.exit()
            return 1
        sb2 = int.from_bytes(h.dump(SB2PTR, 4), 'little')
        head = bytes(h.dump(sb2, 0x10))
        ot_name, otid = head[0:7], int.from_bytes(head[0x0A:0x0E], 'little')
        tid, sid = otid & 0xFFFF, otid >> 16
        print(f'主人公: 名前 {ot_name.hex()} ID {tid:05d}（裏 {sid:05d}）', flush=True)
        import dist3
        mons = []
        for bt in a.batch.split(','):
            if bt in SD.BATCHES:
                mons += SD.build_all(tid, sid, ot_name, batch=bt)
            elif bt == 'rare3':
                mons += rare3_mons(tid, sid, ot_name)
            else:
                mons += dist3.build_batch(bt, tid, sid, ot_name)
        if a.home_only:
            import home_rules
            n0 = len(mons)
            mons = [m for m in mons if not home_rules.reasons(m[0])]
            print(f'HOME に送れない {n0 - len(mons)} 匹を飛ばした', flush=True)
        print(f'{len(mons)} 匹を組み立てた', flush=True)
        by_hash = {fnv(raw): i for i, (raw, _) in enumerate(mons)}
        storage = int.from_bytes(h.dump(G.STORAGE_PTR, 4), 'little')
        addr = lambda bs: G.slot_addr(storage, *bs)                 # noqa: E731
        log = json.loads(OUT.read_text(encoding='utf-8')) if OUT.exists() else []
        mine = {(e['box'], e['slot']): int(e['hash'], 16) for e in log}
        known = {int(e['hash'], 16) for e in log}      # 記録にある自分の個体（ユーザーが別の枠へ動かした物も）
        redo = {tuple(int(x) for x in t.split(':')) for t in a.redo.split(',') if t}
        assert not {b for b, _ in redo} & G.KEEP_OUT

        # ---- ボックス 4: 前に入れた分を 0 に戻す
        keep = {s: h.hash(addr((OLD_BOX, s)), G.SLOT) for s in (3, 4)}
        clear = []
        for (b, s), v in sorted(mine.items()):
            if b != OLD_BOX:
                continue
            if s in (3, 4):
                raise SystemExit('記録にボックス 4 の 3・4 番目がある。おかしいので止める')
            cur = h.hash(addr((b, s)), G.SLOT)
            if cur == v:
                clear.append(((b, s), bytes(G.SLOT)))
            elif cur != ZERO:
                raise SystemExit(f'ボックス 4 の {s} 番目が記録と違う。触らずに止める')
        for (b, s), v in sorted(mine.items()):
            if b in BOXES:
                cur = h.hash(addr((b, s)), G.SLOT)
                if cur != v:
                    print(f'  記録では箱 {b} の {s} 番目に自分の個体があるはずが、今は {"空" if cur == ZERO else "別の中身"}', flush=True)
        print(f'ボックス 4: 0 に戻す枠 {len(clear)}（3・4 番目のハッシュ {keep[3]:08X} {keep[4]:08X}）', flush=True)

        # ---- ボックス 5〜11: 書ける枠を探す
        free, done = [], set()
        for b in BOXES:
            if h.hash(addr((b, 1)), G.SLOT * G.PER_BOX) == fnv(bytes(G.SLOT * G.PER_BOX)):
                free += [(b, s) for s in range(1, G.PER_BOX + 1)]
                continue
            for s in range(1, G.PER_BOX + 1):
                v = h.hash(addr((b, s)), G.SLOT)
                if v in by_hash:
                    done.add(by_hash[v])
                elif v == ZERO or mine.get((b, s)) == v or (b, s) in redo or (a.clear_old and v in known):
                    free.append((b, s))
                    if v != ZERO and mine.get((b, s)) != v:
                        mine[(b, s)] = v                 # 動かされた自分の個体。この枠の今の中身として覚える
                else:
                    raw = bytes(h.dump(addr((b, s)), G.SLOT))
                    d = SD.P.decode(raw)
                    print(f"  箱 {b} の {s} 番目は知らない個体なので飛ばす（種族 {d['species']}・検査値 {'一致' if d['ok'] else '不一致'}"
                          f"・親 ID {d['tid']:05d}/{d['sid']:05d}・色違い {SD.P.is_shiny(d['pid'], d['tid'], d['sid'])}"
                          f"・ハッシュ {v:08X}）", flush=True)
        todo = [i for i in range(len(mons)) if i not in done]
        print(f'ボックス置き場 {storage:08X}／書ける枠 {len(free)}／入れ済み {len(done)}／これから {len(todo)}', flush=True)
        if a.fill and len(free) < len(todo):
            later = todo[len(free):]
            todo = todo[:len(free)]
            print(f'空きが足りないので {len(later)} 匹は次の回（先頭: {mons[later[0]][1].get("species")}）', flush=True)
        if len(free) < len(todo):
            raise SystemExit('空きが足りないので、何も書かない')
        plan = list(zip(free, todo))
        if a.clear_old:
            used = {bs for bs, _ in plan}
            for bs in free:
                if bs not in used and bs in mine and h.hash(addr(bs), G.SLOT) == mine[bs]:
                    clear.append((bs, bytes(G.SLOT)))
            print(f'前の残り（自分の記録と一致）を 0 にする枠 {sum(1 for bs, _ in clear if bs[0] in BOXES)}', flush=True)
        wruns = runs_of([(bs, mons[i][0]) for bs, i in plan], addr)
        cruns = runs_of(clear, addr)
        print(f'0 に戻す {len(cruns)} 回・書く {len(wruns)} 回（{sum(len(r[1]) for r in wruns)} バイト）', flush=True)
        for ad, data, keys in cruns + wruns:
            print(f'  {ad:08X} {len(data):5d} バイト: 箱 {keys[0][0]}-{keys[0][1]} 〜 箱 {keys[-1][0]}-{keys[-1][1]}', flush=True)
        if a.dry:
            h.exit()
            return 0

        def save_log():
            OUT.write_text(json.dumps(log, ensure_ascii=False, indent=1), encoding='utf-8')

        t0 = time.time()
        for ad, data, keys in cruns:
            fastio.ensure(h)
            fastio.send(io, h, ad, bytes(data))
            for bs in keys:
                if h.hash(addr(bs), G.SLOT) != ZERO:
                    raise SystemExit(f'箱 {bs} が 0 にならない。ここで止める')
                log = [e for e in log if (e['box'], e['slot']) != bs]
            save_log()
        if {s: h.hash(addr((OLD_BOX, s)), G.SLOT) for s in (3, 4)} != keep:
            raise SystemExit('ボックス 4 の 3・4 番目が変わった。ここで止める')
        print('ボックス 4 を元に戻した（3・4 番目は変わっていない）', flush=True)
        byslot = dict(plan)
        for n, (ad, data, keys) in enumerate(wruns, 1):
            for bs in keys:                      # 書く直前にもう一度確かめる
                v = h.hash(addr(bs), G.SLOT)
                if not (v == ZERO or mine.get(bs) == v or bs in redo):
                    raise SystemExit(f'箱 {bs} が変わっている。ここで止める')
            print(f'[{n}/{len(wruns)}] {len(keys)} 匹 {len(data)} バイトを送る…', flush=True)
            fastio.ensure(h)
            fastio.send(io, h, ad, bytes(data))
            for bs in keys:
                raw, pl = mons[byslot[bs]]
                if h.hash(addr(bs), G.SLOT) != fnv(raw):
                    raise SystemExit(f'箱 {bs} のハッシュが合わない。ここで止める')
                log = [e for e in log if (e['box'], e['slot']) != bs]
                log.append(dict(box=bs[0], slot=bs[1], species=pl['species'], species_id=pl['species_id'],
                                hash=f'{fnv(raw):08X}', raw=raw.hex(), batch=a.batch, letter=pl.get('letter'),
                                event=pl.get('comment')))
            save_log()
        print(f'入れ終わった（{time.time() - t0:.0f} 秒）。残すにはレポートを書く', flush=True)
        h.exit()
        return 0
    finally:
        io.close()


if __name__ == '__main__':
    sys.exit(main())
