"""各マップの「境界ブロック」（マップの外側を埋める絵）の画像を作る。位置推定（localize.py）が、
地形画像の外側を黒でなくこの絵で埋めて照合するために使う。

  python scripts/render_borders.py        # data/templates/border/MAP_*.png（境界ブロック1組。1マス16px）

ゲームはマップの外側（隣のマップがつながっていない所）を、レイアウトの border.bin の metatile で埋めて描く。
並びは pokefirered の src/fieldmap.c GetBorderBlockAt による: マップ座標 (x, y) の外側のマスは
border[(x mod 幅) + (y mod 高さ) * 幅]（VMap 座標から MAP_OFFSET を引き、負にならないよう幅の8倍を足して剰余）。
2026-12-06: トキワの森 (4,13)・(5,13) は画面の左2〜3列がマップの外（木）なのに、地形画像の外側が黒で一致度が 0.56〜0.63 に下がっていた。
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from common.paths import TEMPLATES  # noqa: E402
from parsers.maps import load_maps  # noqa: E402
from parsers.tilesets import load_tilesets  # noqa: E402
from rendering.render import MetatileRenderer, _save  # noqa: E402

TILE = 16


def main(argv):
    maps, ts = load_maps(), load_tilesets()
    mr = MetatileRenderer(ts)
    out = TEMPLATES / "border"
    only = set(argv) or None
    n, skipped = 0, []
    for mid, m in maps.items():
        if only and mid not in only:
            continue
        lay = m.layout
        if lay is None or lay.border is None:
            skipped.append(mid)
            continue
        imgs, valid, _ = mr.metatile_images(lay.primary_tileset, lay.secondary_tileset)
        b = (lay.border & 0x03FF).astype(int)
        if not valid[b].all():
            skipped.append(mid)
            continue
        bh, bw = b.shape
        img = imgs[b].transpose(0, 2, 1, 3, 4).reshape(bh * TILE, bw * TILE, 3)
        _save(out / f"{mid}.png", img)
        n += 1
    print(json.dumps({"border_images": n, "skipped": len(skipped), "skipped_examples": skipped[:8]}, ensure_ascii=False))


if __name__ == "__main__":
    main(sys.argv[1:])
