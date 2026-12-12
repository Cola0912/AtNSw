"""実機: カントー 151 匹の色違いを、正規に手に入れた体でボックス 4〜11 の空き枠に入れる（RAM だけ。残すにはレポート）。

  python frlg_debug_system/tests/device/run_device_shiny_dex.py --dry   # 組み立てて割り当てを見るだけ（実機は読むだけ）
  python frlg_debug_system/tests/device/run_device_shiny_dex.py

- 中身の決め方は tools/installer/shiny_dex.py（出会った場所・レベル・ボール・育てた進化・技）。
- 親の名前と ID はセーブ（SaveBlock2 の +0x00・+0x0A）から写す。
- 書く前に env_check（読むだけ）。箱 1・3・12・13・14 には触らない（give_mon.KEEP_OUT）。
- 80 バイトぜんぶ 0 の枠にしか書かない。同じ個体（ハッシュ一致）がもう入っていれば飛ばすので、途中で止まってもやり直せる。
- 書いた所は logs/box_ace/shiny_dex_written.json に残す。元は空（0）なので、戻すなら同じ所を 0 で埋める。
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
BOXES = range(4, 12)
OUT = GAME / 'logs' / 'box_ace' / 'shiny_dex_written.json'


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--dry', action='store_true')
    ap.add_argument('--redo', default='', help='上書きしてよい枠（箱:番号 をカンマ区切り。書きかけで止まった所）')
    a = ap.parse_args()
    assert not set(BOXES) & G.KEEP_OUT

    import boot
    import box_ace
    from hexpad2_io import Hexpad2, Hexpad2Error
    import env_check
    io = box_ace.Io(note='色違い 151 匹')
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
        print('151 匹を組み立てる…', flush=True)
        mons = SD.build_all(tid, sid, ot_name)
        by_hash = {fnv(raw): i for i, (raw, _) in enumerate(mons)}

        storage = int.from_bytes(h.dump(G.STORAGE_PTR, 4), 'little')
        zero = fnv(bytes(G.SLOT))
        log = json.loads(OUT.read_text(encoding='utf-8')) if OUT.exists() else []
        mine = {(e['box'], e['slot']): int(e['hash'], 16) for e in log}      # 前に自分が書いた所（作り直しで上書きしてよい）
        redo = {tuple(int(x) for x in t.split(':')) for t in a.redo.split(',') if t}
        free, done = [], set()
        for b in BOXES:
            for s in range(1, G.PER_BOX + 1):
                v = h.hash(G.slot_addr(storage, b, s), G.SLOT)
                if v in by_hash:
                    done.add(by_hash[v])
                elif v == zero or mine.get((b, s)) == v or (b, s) in redo:
                    free.append((b, s))
        todo = [i for i in range(len(mons)) if i not in done]
        print(f'ボックス置き場 {storage:08X}／書ける枠 {len(free)}（前に書いた所 {sum(1 for f in free if f in mine)}・'
              f'指定 {sum(1 for f in free if f in redo)}）／入れ済み {len(done)} 匹／これから {len(todo)} 匹', flush=True)
        if len(free) < len(todo):
            raise SystemExit('空きが足りないので、何も書かない')
        plan = list(zip(todo, free))
        # 枠が続いている所はまとめて 1 回で送る（1 匹ずつだと準備に毎回 1 分かかる）
        runs = []
        for i, (b, s) in plan:
            addr = G.slot_addr(storage, b, s)
            if runs and runs[-1][0] + len(runs[-1][1]) == addr:
                runs[-1][1].extend(mons[i][0]); runs[-1][2].append((i, b, s))
            else:
                runs.append([addr, bytearray(mons[i][0]), [(i, b, s)]])
        print(f'{len(runs)} 回に分けて送る（合わせて {sum(len(r[1]) for r in runs)} バイト）', flush=True)
        if a.dry:
            for addr, data, items in runs:
                print(f'  {addr:08X} {len(data)} バイト: 箱 {items[0][1]}-{items[0][2]} 〜 箱 {items[-1][1]}-{items[-1][2]}')
            h.exit()
            return 0
        import fastio
        t0 = time.time()
        for n, (addr, data, items) in enumerate(runs, 1):
            for i, b, s in items:                   # 書く直前にもう一度、書いてよい所か確かめる
                v = h.hash(G.slot_addr(storage, b, s), G.SLOT)
                if not (v == zero or mine.get((b, s)) == v or (b, s) in redo):
                    raise SystemExit(f'箱 {b} の {s} 番目が変わっている。ここで止める')
            print(f'[{n}/{len(runs)}] 箱 {items[0][1]}-{items[0][2]} 〜 箱 {items[-1][1]}-{items[-1][2]}'
                  f'（{len(items)} 匹、{len(data)} バイト）', flush=True)
            fastio.ensure(h)
            fastio.send(io, h, addr, bytes(data))
            for i, b, s in items:
                v = h.hash(G.slot_addr(storage, b, s), G.SLOT)
                if v != fnv(mons[i][0]):
                    raise SystemExit(f'箱 {b} の {s} 番目のハッシュが合わない。ここで止める')
                log = [e for e in log if (e['box'], e['slot']) != (b, s)]
                log.append(dict(box=b, slot=s, species=mons[i][1]['species'],
                                species_id=mons[i][1]['species_id'], hash=f'{fnv(mons[i][0]):08X}'))
                mine[(b, s)] = fnv(mons[i][0])
            OUT.write_text(json.dumps(log, ensure_ascii=False, indent=1), encoding='utf-8')
        print(f'入れ終わった（{time.time() - t0:.0f} 秒）。残すにはレポートを書く', flush=True)
        h.exit()
        return 0
    finally:
        io.close()


if __name__ == '__main__':
    sys.exit(main())
