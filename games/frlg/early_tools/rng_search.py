"""FRLG Method1（御三家・固定）の狙い個体を、PA同梱の初期シード表から探す。PAの Pokemon_AdvRng.cpp と同じ規約。
python rng_search.py --natures 10,11,14 --min-spe 31 --min-spa 28 --adv-max 30000 --delay-min 32000"""
import argparse, json, os
import numpy as np

NAT_JA = ["がんばりや","さみしがり","ゆうかん","いじっぱり","やんちゃ","ずぶとい","すなお","のんき","わんぱく","のうてんき",
          "おくびょう","せっかち","まじめ","ようき","むじゃき","ひかえめ","おっとり","れいせい","てれや","うっかりや",
          "おだやか","おとなしい","なまいき","しんちょう","きまぐれ"]
SEEDS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "PA", "SerialPrograms-0.71.6-Windows-x64",
                     "Resources", "PokemonFRLG", "RngSeeds", "FR_Jpn.json")
M, A = np.uint32(0x41C64E6D), np.uint32(0x6073)


def nxt(s): return (s * M + A).astype(np.uint32)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--natures", default="10,11,14"); ap.add_argument("--min-spe", type=int, default=31)
    ap.add_argument("--min-spa", type=int, default=28); ap.add_argument("--min-other", type=int, default=0)
    ap.add_argument("--adv-min", type=int, default=940); ap.add_argument("--adv-max", type=int, default=30000)
    ap.add_argument("--delay-min", type=int, default=32000); ap.add_argument("--delay-max", type=int, default=60000)
    ap.add_argument("--column", default="Mono / Help / A"); ap.add_argument("--top", type=int, default=25)
    ap.add_argument("--tid", type=int); ap.add_argument("--sid", type=int, help="指定時は色違いのみ")
    a = ap.parse_args()
    d = json.load(open(SEEDS, encoding="utf-8"))
    delays = np.array(d["Delay"]); seeds_hex = d[a.column]
    sel = (delays >= a.delay_min) & (delays <= a.delay_max)
    delays = delays[sel]; seeds_hex = [s for s, k in zip(seeds_hex, sel) if k]
    seeds = np.array([int(s, 16) for s in seeds_hex], dtype=np.uint32)
    nats = set(int(x) for x in a.natures.split(","))
    with np.errstate(over="ignore"):
        s = nxt(seeds)                      # rngstate_from_seed: 1回進めてから advances 回
        for _ in range(a.adv_min): s = nxt(s)
        s1 = nxt(s); s2 = nxt(s1); s3 = nxt(s2)
        hits = []
        for adv in range(a.adv_min, a.adv_max + 1):
            pid = (s1 & np.uint32(0xFFFF0000)) | (s >> np.uint32(16))
            iv2 = s3 >> np.uint32(16)
            spe = iv2 & 31; spa = (iv2 >> 5) & 31
            ok = (spe >= a.min_spe) & (spa >= a.min_spa) & np.isin(pid % 25, list(nats))
            if a.sid is not None:
                ok &= (np.uint32(a.tid ^ a.sid) ^ (pid >> np.uint32(16)) ^ (pid & np.uint32(0xFFFF))) < 8
            if ok.any():
                iv1 = s2 >> np.uint32(16)
                for i in np.where(ok)[0]:
                    hp, at, df = int(iv1[i] & 31), int((iv1[i] >> 5) & 31), int((iv1[i] >> 10) & 31)
                    sd = int((iv2[i] >> 10) & 31)
                    if min(hp, df, sd) < a.min_other: continue
                    p = int(pid[i])
                    hits.append(dict(seed=seeds_hex[i], delay=int(delays[i]), adv=adv, nature=NAT_JA[p % 25],
                                     ivs=(hp, at, df, int(spa[i]), sd, int(spe[i])), male=(p & 0xFF) >= 31, pid=f"{p:08X}"))
            s, s1, s2, s3 = s1, s2, s3, nxt(s3)
    # 並べ替え: 個体値合計（攻撃は軽視）→消費の少なさ
    hits.sort(key=lambda h: (-(h["ivs"][0] + h["ivs"][2] + h["ivs"][3] * 2 + h["ivs"][4] + h["ivs"][5] * 2 + h["ivs"][1] * 0.5), h["adv"]))
    print(f"hits={len(hits)}  (H-A-B-C-D-S)")
    if a.sid is not None:
        from collections import Counter
        print("性格別:", dict(Counter(h["nature"] for h in hits).most_common()))
    for h in hits[:a.top]:
        iv = "-".join(map(str, h["ivs"]))
        print(f"seed={h['seed']} delay={h['delay']}ms adv={h['adv']:>6} ({h['adv']/120:.0f}s) {h['nature']} {iv} {'♂' if h['male'] else '♀'} pid={h['pid']}")


if __name__ == "__main__":
    main()
