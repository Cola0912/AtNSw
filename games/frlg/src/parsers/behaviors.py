"""メタタイル動作属性（metatile behavior）の解析。
include/constants/metatile_behaviors.h から定数、src/metatile_behavior.c から判定関数ごとの対象集合を抽出する。
判定関数は「metatileBehavior == MB_X || ...」だけで書かれた単純なもの、または真偽値テーブル参照のものだけを集合化し、
それ以外（否定・他関数の組み合わせ等）は complex として集合化しない（推測で補完しない）。"""
import re
from common.paths import PFR

DEFINE_RE = re.compile(r"#define\s+(MB_\w+)\s+(0x[0-9A-Fa-f]+|\d+)")


def load_behavior_constants() -> dict:
    """{名前: 値}"""
    txt = (PFR / "include/constants/metatile_behaviors.h").read_text(encoding="utf-8")
    out = {}
    for name, val in DEFINE_RE.findall(txt):
        out[name] = int(val, 0)
    return out


def _tables(src: str) -> dict:
    tables = {}
    for m in re.finditer(r"static const \w+ (s\w+)\[[^\]]*\]\s*=\s*\{(.*?)\};", src, re.S):
        names = re.findall(r"\[(MB_\w+)\]\s*=\s*TRUE", m.group(2))
        if names:
            tables[m.group(1)] = set(names)
    return tables


def load_behavior_functions() -> dict:
    """{関数名(MetatileBehavior_を除く): {"kind": simple|table|complex, "behaviors": [...]} }"""
    src = (PFR / "src/metatile_behavior.c").read_text(encoding="utf-8")
    tables = _tables(src)
    funcs = {}
    heads = list(re.finditer(r"^bool8 MetatileBehavior_(\w+)\(([^)]*)\)", src, re.M))
    for i, m in enumerate(heads):
        if m.group(2).strip() != "u8 metatileBehavior":
            continue   # 向きなど追加引数のある関数は対象外
        name = m.group(1)
        body = src[m.end():heads[i + 1].start() if i + 1 < len(heads) else len(src)]
        if re.match(r"\s*\{\s*return FALSE;\s*\}", body):
            funcs[name] = {"kind": "simple", "behaviors": []}   # 常に偽
            continue
        mbs = re.findall(r"\bMB_\w+", body)
        tab = re.findall(r"\b(s\w+)\[metatileBehavior\]", body)
        calls = re.findall(r"MetatileBehavior_\w+\(", body)
        cond = re.findall(r"\bif\s*\((.*?)\)\s*\n", body, re.S)
        if tab and not mbs and not calls and tab[0] in tables:
            funcs[name] = {"kind": "table", "behaviors": sorted(tables[tab[0]])}
            continue
        rng = re.fullmatch(r"\s*\{\s*if\s*\(metatileBehavior\s*>=\s*(MB_\w+)\s*&&\s*metatileBehavior\s*<=\s*(MB_\w+)\)\s*return TRUE;\s*else\s*return FALSE;\s*\}\s*", body)
        if rng:
            funcs[name] = {"kind": "range", "behaviors": [rng.group(1), rng.group(2)]}
            continue
        simple = False
        if mbs and not calls and not tab:
            # 比較が "metatileBehavior == MB_" のみで || 連結、否定(!=,!)なし
            core = " ".join(cond) if cond else body
            if "!=" not in core and "&&" not in core and "!" not in core.replace("!=", ""):
                toks = re.sub(r"[\s()]", "", core)
                parts = [p for p in toks.split("||") if p]
                simple = all(re.fullmatch(r"metatileBehavior==MB_\w+", p) for p in parts) and parts
        if simple:
            funcs[name] = {"kind": "simple", "behaviors": sorted(set(mbs))}
        else:
            funcs[name] = {"kind": "complex", "behaviors": sorted(set(mbs)), "calls": sorted(set(c[:-1] for c in calls))}
    return funcs


# ナビゲーションで使う分類 → 判定関数名（PFR の metatile_behavior.c に存在するもののみ使用）
CATEGORY_FUNCS = {
    "tall_grass": ["IsTallGrass"],
    "long_grass": ["IsLongGrass"],
    "surfable": ["IsSurfable"],
    "waterfall": ["IsWaterfall"],
    "jump_east": ["IsJumpEast"], "jump_west": ["IsJumpWest"],
    "jump_north": ["IsJumpNorth"], "jump_south": ["IsJumpSouth"],
    "north_blocked": ["IsNorthBlocked"], "south_blocked": ["IsSouthBlocked"],
    "east_blocked": ["IsEastBlocked"], "west_blocked": ["IsWestBlocked"],
    "warp_door": ["IsWarpDoor"],
    "non_anim_door": ["IsNonAnimDoor"],
    "ladder": ["IsLadder"],
    "escalator": ["IsEscalator"],
    "east_arrow_warp": ["IsEastArrowWarp"], "west_arrow_warp": ["IsWestArrowWarp"],
    "north_arrow_warp": ["IsNorthArrowWarp"], "south_arrow_warp": ["IsSouthArrowWarp"],
    "stair_warp_left": ["IsDirectionalUpLeftStairWarp", "IsDirectionalDownLeftStairWarp"],
    "stair_warp_right": ["IsDirectionalUpRightStairWarp", "IsDirectionalDownRightStairWarp"],
    "warp_pad": ["IsWarpPad"],
    "deep_south_warp": ["IsDeepSouthWarp"],
    "union_room_warp": ["IsUnionRoomWarp"],
    "cracked_floor": ["IsCrackedFloor"],
    "thin_ice": ["IsThinIce"], "cracked_ice": ["IsCrackedIce"],
    "slide_east": ["IsSlideEast"], "slide_west": ["IsSlideWest"],
    "slide_north": ["IsSlideNorth"], "slide_south": ["IsSlideSouth"],
    "strength_button": ["IsStrengthButton"],
    "bridge": ["IsBridge"],
    "short_grass": ["IsShortGrass"],
    "indoor_encounter": ["IsIndoorEncounter"],
    "mountain": ["IsMountain"],
    "puddle": ["IsPuddle"],
    "sand": ["IsSand"], "deep_sand": ["IsDeepSand"],
    "fall_warp": ["IsFallWarp"],
    "ice": ["IsIce"],
    "forced_east": ["IsEastwardCurrent", "IsWalkEast"], "forced_west": ["IsWestwardCurrent", "IsWalkWest"],
    "forced_north": ["IsNorthwardCurrent", "IsWalkNorth"], "forced_south": ["IsSouthwardCurrent", "IsWalkSouth"],
    "spin_right": ["IsSpinRight"], "spin_left": ["IsSpinLeft"], "spin_up": ["IsSpinUp"], "spin_down": ["IsSpinDown"],
    "stop_spinning": ["IsStopSpinning"],
    "counter": ["IsCounter"],
    "sign": ["IsSignpost"],
    "running_disallowed": ["IsRunningDisallowed"],
}


def build_categories(funcs: dict, consts: dict) -> tuple[dict, list]:
    """{分類: set(値)} と、解決できなかった分類のリスト"""
    cats, unresolved = {}, []
    for cat, fnames in CATEGORY_FUNCS.items():
        vals, ok = set(), False
        for fn in fnames:
            f = funcs.get(fn)
            if f is None:
                continue
            if f["kind"] == "range":
                lo, hi = consts[f["behaviors"][0]], consts[f["behaviors"][1]]
                vals |= set(range(lo, hi + 1)); ok = True
            elif f["kind"] in ("simple", "table"):
                vals |= {consts[b] for b in f["behaviors"] if b in consts}
                ok = True
            else:
                unresolved.append(f"{cat}:{fn}(complex)")
        if ok:
            cats[cat] = vals
        elif not any(fn in funcs for fn in fnames):
            unresolved.append(f"{cat}:関数なし{fnames}")
    return cats, unresolved
