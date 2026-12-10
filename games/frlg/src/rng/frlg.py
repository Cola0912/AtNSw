"""ファイアレッド（日本語版・Switch）の乱数調整の計算。

2026-12-09 ユーザー「同じようなシステムを組み込んでこのまま自動で乱数調整で狙ってほしい」。
Pokémon Automation（MIT ライセンス、external/ref/frlg_rng）の考え方に合わせて自前で書いた。コードは写していない。

- 乱数: 第3世代の線形合同法 s' = s * 0x41C64E6D + 0x6073（32 ビット）。上位 16 ビットを使う
- もらう・固定シンボルのポケモン（Method 1）: 消費 n のあと、1 回目の乱数が PID の下位、2 回目が上位、
  3・4 回目が個体値（3 回目: HP・攻撃・防御、4 回目: 素早さ・特攻・特防。各 5 ビット）
- 初期シード: タイトル画面で A を押すまでの時間（ms）で決まる。表は Pokémon Automation の
  Resources/PokemonFRLG/RngSeeds/FR_Jpn.json（他人の配布物なので写さず、その場で読む）
- 色違い: (TID ^ SID ^ PID上位 ^ PID下位) < 8
- 待ち時間（Pokémon Automation の prepare_timings と同じ式）:
  タイトル: Delay + 補正(フレーム) × 1 フレームの長さ − 845ms
  つづきから: (つづきからのフレーム + 補正) × 1 フレームの長さ（この間は 1 フレームに 1 消費）
  ゲームの中: (消費 + 補正 + 160) × 1 フレームの長さ ÷ 2（Switch 版はゲームの中で 1 フレームに 2 消費）
"""
import json
from dataclasses import dataclass, field

from common.paths import EXTERNAL
from recognition.nature import NATURES

MULT, ADD = 0x41C64E6D, 0x6073
FRAME_MS = 1000.0 / 59.999977
FIXED_SEED_OFFSET_MS = -845
INGAME_FIXED_ADVANCES = 160
MIN_CSF = 192                     # つづきからの画面で待つフレームの下限（3200ms）
MIN_SEED_DELAY_MS = 29650

TID, SID = 36768, 59891           # 2026-12-06 ユーザーのセーブ（記録 frlg-rng-ids）
CALIB = {"seed": 15.0, "csf": 0.5, "ingame": -1.2}    # ユーザーの補正値（御三家の乱数調整で使ったもの）

PA_SEEDS = EXTERNAL / "PA" / "SerialPrograms-0.71.6-Windows-x64" / "Resources" / "PokemonFRLG" / "RngSeeds" / "FR_Jpn.json"
SEED_COLUMN = "Mono / Help / A"   # サウンド モノラル・ボタンモード ヘルプ・A で決める


def nxt(s):
    return (s * MULT + ADD) & 0xFFFFFFFF


def advance(s, n):
    for _ in range(n):
        s = nxt(s)
    return s


def load_seeds(path=PA_SEEDS, column=SEED_COLUMN):
    """[(タイトルで待つ ms, 初期シード)]"""
    d = json.loads(path.read_text(encoding="utf-8"))
    return [(int(ms), int(sd, 16) if isinstance(sd, str) else int(sd)) for ms, sd in zip(d["Delay"], d[column])]


@dataclass
class Mon:
    pid: int
    ivs: tuple            # (HP, 攻撃, 防御, 特攻, 特防, 素早さ)
    nature: str
    shiny: bool
    gender_value: int     # PID の下位 8 ビット（性別の判定に使う）

    def gender(self, ratio):
        """ratio: 種類の性別の割合（pokefirered の genderRatio。0=♂のみ 254=♀のみ 255=不明）"""
        if ratio in (0, 254, 255):
            return {0: "M", 254: "F", 255: None}[ratio]
        return "F" if self.gender_value < ratio else "M"


def method1(state):
    """state（消費し終えた乱数の状態）から Method 1 のポケモン"""
    a = nxt(state)
    b = nxt(a)
    c = nxt(b)
    d = nxt(c)
    lo, hi = a >> 16, b >> 16
    pid = (hi << 16) | lo
    i1, i2 = c >> 16, d >> 16
    ivs = (i1 & 31, (i1 >> 5) & 31, (i1 >> 10) & 31, (i2 >> 5) & 31, (i2 >> 10) & 31, i2 & 31)
    return Mon(pid, ivs, NATURES[pid % 25], (TID ^ SID ^ hi ^ lo) < 8, pid & 0xFF)


@dataclass
class Target:
    delay_ms: int         # 表の Delay（タイトルで待つ時間）
    seed: int
    advances: int         # 初期シードからの消費数
    mon: Mon
    csf: int = 0          # つづきからの画面で待つフレーム
    ingame: int = 0       # ゲームの中の消費

    def describe(self):
        m = self.mon
        return (f"Seed {self.seed:04X}（Delay {self.delay_ms}ms）消費 {self.advances}（つづきから {self.csf} + ゲーム内 {self.ingame}）"
                f" {m.nature} {'色違い' if m.shiny else '通常色'} 個体値 {'/'.join(map(str, m.ivs))}")


def split(advances, csf_pref=600, min_ingame=0):
    """消費数を「つづきから」と「ゲームの中」に分ける。ゲームの中は 2 ずつ進むので偶数にする"""
    csf = max(MIN_CSF, min(csf_pref, advances - min_ingame))
    if (advances - csf) % 2:
        csf += 1
    return csf, advances - csf


def search(natures, min_ivs=(0,) * 6, adv_range=(1500, 8000), shiny=True, seeds=None, limit=50,
           min_ingame=0, csf_pref=600, filt=None):
    """色違い・性格・個体値の条件に合う目標を、消費の少ない順に"""
    seeds = seeds if seeds is not None else load_seeds()
    want = set(natures)
    out = []
    lo, hi = adv_range
    for ms, sd in seeds:
        s = advance(sd, lo)
        for n in range(lo, hi):
            m = method1(s)
            s = nxt(s)
            if shiny and not m.shiny:
                continue
            if want and m.nature not in want:
                continue
            if any(v < w for v, w in zip(m.ivs, min_ivs)):
                continue
            if filt is not None and not filt(m):
                continue
            csf, ing = split(n, csf_pref, min_ingame)
            out.append(Target(ms, sd, n, m, csf, ing))
    out.sort(key=lambda t: (t.advances, t.delay_ms))
    return out[:limit]


@dataclass
class Timings:
    seed_ms: float
    csf_ms: float
    ingame_ms: float
    notes: list = field(default_factory=list)


def timings(t: Target, calib=None):
    """目標から、押すまでの待ち時間（ms）"""
    c = dict(CALIB, **(calib or {}))
    seed_ms = t.delay_ms + c["seed"] * FRAME_MS + FIXED_SEED_OFFSET_MS
    csf_ms = (t.csf + c["csf"]) * FRAME_MS
    ingame_ms = (t.ingame + c["ingame"] + INGAME_FIXED_ADVANCES) * FRAME_MS / 2
    tm = Timings(seed_ms, csf_ms, ingame_ms)
    if seed_ms < MIN_SEED_DELAY_MS:
        tm.notes.append("タイトルで待つ時間が 30 秒より短い")
    if csf_ms < 3200:
        tm.notes.append("つづきからで待つ時間が 3200ms より短い")
    return tm


STAT_KEYS = ("HP", "Attack", "Defense", "SpAttack", "SpDefense", "Speed")   # Mon.ivs と同じ並び


def stats(base, ivs, nature, level):
    """努力値 0 の実数値（Mon.ivs と同じ並び: HP・攻撃・防御・特攻・特防・素早さ）。base は {HP, Attack, ...}"""
    from recognition.nature import effect
    up, down = effect(nature)
    out = []
    for k, iv in zip(STAT_KEYS, ivs):
        v = (2 * base[k] + iv) * level // 100
        if k == "HP":
            out.append(v + level + 10)
            continue
        v += 5
        if k == up:
            v = v * 110 // 100
        elif k == down:
            v = v * 90 // 100
        out.append(v)
    return tuple(out)


def neighbors(t: Target, seeds=None, seed_span=3, adv_span=400):
    """外れたときの見当: 目標の近くのシード・消費で、できるポケモン（[(シードのずれ, 消費のずれ, Mon)]）"""
    seeds = seeds if seeds is not None else load_seeds()
    idx = next(i for i, (ms, sd) in enumerate(seeds) if ms == t.delay_ms and sd == t.seed)
    out = []
    for di in range(-seed_span, seed_span + 1):
        j = idx + di
        if not 0 <= j < len(seeds):
            continue
        sd = seeds[j][1]
        s = advance(sd, max(0, t.advances - adv_span))
        for n in range(max(0, t.advances - adv_span), t.advances + adv_span):
            out.append((di, n - t.advances, method1(s)))
            s = nxt(s)
    return out


def identify(t: Target, nature=None, observed=None, base=None, level=None, gender=None, ratio=None, seeds=None,
             seed_span=2, adv_span=800):
    """受け取ったポケモン（性格・実数値・性別）から、当たった (シードのずれ, 消費のずれ, Mon) の候補。近い順。
    observed は Mon.ivs と同じ並びの実数値（読めない所は None）"""
    out = []
    for di, dn, m in neighbors(t, seeds, seed_span=seed_span, adv_span=adv_span):
        if nature and m.nature != nature:
            continue
        if gender and ratio is not None and m.gender(ratio) != gender:
            continue
        if observed and base:
            calc = stats(base, m.ivs, m.nature, level)
            if any(o is not None and o != c for o, c in zip(observed, calc)):
                continue
        out.append((di, dn, m))
    out.sort(key=lambda x: (abs(x[0]), abs(x[1])))
    return out
