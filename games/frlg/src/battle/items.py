"""回復の道具（買う・使う）の決まりとバッグの記録。

2026-12-09 ユーザー「傷薬とかの回復アイテムを適宜買ったり使ったりして」。
- 値段: pokefirered src/data/items.json（price）
- 店の品の並び: pokefirered data/maps/*_Mart/scripts.inc（pokemart の .2byte ITEM_...）
- 回復量（pokefirered src/data/pokemon/item_effects.h）: キズぐすり 20・いいキズぐすり 50・すごいキズぐすり 200・まんたんのくすり 全部
- 日本語の名前は画面の文字で道具を探すためのもの（バッグの一覧・店の一覧）
バッグの中身は data/story_replay/bag.json に、数が分かっている道具だけを書く（拾った・買った・使った で増減）。
記録の無い道具は持っていないものとして扱う（実機の状態を推測で補わない）。
"""
import json
import re
from functools import lru_cache

from common.paths import DATA, ROOT

BAG = DATA / "story_replay" / "bag.json"
DECOMP = ROOT / "sources" / "pokefirered"

# 道具の日本語の名前（画面の文字で探す）
NAME_JA = {
    "ITEM_POTION": "キズぐすり", "ITEM_SUPER_POTION": "いいキズぐすり", "ITEM_HYPER_POTION": "すごいキズぐすり",
    "ITEM_MAX_POTION": "まんたんのくすり", "ITEM_FULL_RESTORE": "かいふくのくすり",
    "ITEM_ANTIDOTE": "どくけし", "ITEM_PARALYZE_HEAL": "まひなおし", "ITEM_AWAKENING": "ねむけざまし",
    "ITEM_BURN_HEAL": "やけどなおし", "ITEM_ICE_HEAL": "こおりなおし", "ITEM_FULL_HEAL": "なんでもなおし",
    "ITEM_REVIVE": "げんきのかけら", "ITEM_ESCAPE_ROPE": "あなぬけのヒモ", "ITEM_REPEL": "むしよけスプレー",
    "ITEM_POKE_BALL": "モンスターボール", "ITEM_ORAN_BERRY": "オレンのみ", "ITEM_PECHA_BERRY": "モモンのみ",
    "ITEM_CHERI_BERRY": "クラボのみ", "ITEM_CHESTO_BERRY": "カゴのみ", "ITEM_RAWST_BERRY": "チーゴのみ",
    "ITEM_ASPEAR_BERRY": "ナナシのみ", "ITEM_PERSIM_BERRY": "キーのみ",
    # 2026-12-10 実機のバッグで説明文と合わせて確かめた（キトサンは とくぼう = ZINC、ヨクアタールは めいちゅう = X_ACCURACY）
    "ITEM_STAR_PIECE": "ほしのかけら", "ITEM_ETHER": "ピーピーエイド", "ITEM_ELIXIR": "ピーピーエイダー",
    "ITEM_MAX_ETHER": "ピーピーリカバー", "ITEM_MOON_STONE": "つきのいし", "ITEM_RARE_CANDY": "ふしぎなアメ",
    "ITEM_TINY_MUSHROOM": "ちいさなキノコ", "ITEM_NUGGET": "きんのたま", "ITEM_PEARL": "しんじゅ",
    "ITEM_X_DEFEND": "ディフェンダー", "ITEM_X_SPEED": "スピーダー", "ITEM_X_ACCURACY": "ヨクアタール",
    "ITEM_BLACK_GLASSES": "くろいメガネ", "ITEM_CALCIUM": "リゾチウム", "ITEM_PP_UP": "ポイントアップ",
    "ITEM_IRON": "ブロムヘキシン", "ITEM_PROTEIN": "タウリン", "ITEM_ZINC": "キトサン",
    "ITEM_MASTER_BALL": "マスターボール", "ITEM_GREAT_BALL": "スーパーボール", "ITEM_NET_BALL": "ネットボール",
    "ITEM_NEST_BALL": "ネストボール",
    "ITEM_RETRO_MAIL": "レトロメール", "ITEM_STICK": "ながねぎ", "ITEM_SITRUS_BERRY": "オボンのみ",
}

# HP を回復する道具: 回復量（None は全部）
HEAL_HP = {"ITEM_POTION": 20, "ITEM_SUPER_POTION": 50, "ITEM_HYPER_POTION": 200, "ITEM_MAX_POTION": None,
           "ITEM_FULL_RESTORE": None, "ITEM_ORAN_BERRY": 10}
# 状態異常を治す道具: 治す状態（runner の _status_code: psn / par / slp / brn / frz）。"all" は全部
CURE = {"ITEM_ANTIDOTE": {"psn", "tox"}, "ITEM_PARALYZE_HEAL": {"par"}, "ITEM_AWAKENING": {"slp"}, "ITEM_BURN_HEAL": {"brn"},
        "ITEM_ICE_HEAL": {"frz"}, "ITEM_FULL_HEAL": {"psn", "tox", "par", "slp", "brn", "frz"},
        "ITEM_FULL_RESTORE": {"psn", "tox", "par", "slp", "brn", "frz"},
        "ITEM_PECHA_BERRY": {"psn", "tox"}, "ITEM_CHERI_BERRY": {"par"}, "ITEM_CHESTO_BERRY": {"slp"},
        "ITEM_RAWST_BERRY": {"brn"}, "ITEM_ASPEAR_BERRY": {"frz"}}

# 買っておく数（店にあれば。上から順に、お金が足りる分だけ）。HP の道具は強いほうを優先して1種類だけ持つ
# 2026-12-09 実機のおこづかい 9016 円。ボール（図鑑埋め）を先に買うので、回復の道具は控えめに
STOCK_HP = (("ITEM_HYPER_POTION", 4), ("ITEM_SUPER_POTION", 5), ("ITEM_POTION", 6))
STOCK_CURE = (("ITEM_ANTIDOTE", 3), ("ITEM_PARALYZE_HEAL", 2), ("ITEM_AWAKENING", 2), ("ITEM_BURN_HEAL", 2))


@lru_cache(maxsize=1)
def prices():
    """{道具: 値段}（items.json）"""
    data = json.loads((DECOMP / "src" / "data" / "items.json").read_text(encoding="utf-8"))
    rows = data["items"] if isinstance(data, dict) else data
    return {r["itemId"]: r.get("price", 0) for r in rows}


@lru_cache(maxsize=1)
def mart_lists():
    """{店のマップ（MAP_CERULEAN_CITY_MART）: [品, ...]}（scripts.inc の並び。ITEM_NONE まで）"""
    out = {}
    for f in (DECOMP / "data" / "maps").glob("*_Mart/scripts.inc"):
        txt = f.read_text(encoding="utf-8", errors="replace")
        m = re.search(r"_Mart_Items::\s*((?:\s*\.2byte ITEM_\w+)+)", txt)
        if not m:
            continue
        items = []
        for it in re.findall(r"ITEM_\w+", m.group(1)):
            if it == "ITEM_NONE":
                break
            items.append(it)
        d = f.parent.name                                    # CeruleanCity_Mart
        out["MAP_" + re.sub(r"(?<=[a-z])(?=[A-Z])|(?<=[a-zA-Z])(?=[0-9])", "_", d).upper()] = items
    return out


def load_bag(path=BAG):
    try:
        return {k: int(v) for k, v in json.loads(path.read_text(encoding="utf-8")).items() if int(v) > 0}
    except (OSError, ValueError):
        return {}


def save_bag(bag, path=BAG):
    path.write_text(json.dumps({k: v for k, v in sorted(bag.items()) if v > 0}, ensure_ascii=False, indent=1),
                    encoding="utf-8")


def add(bag, item, n=1):
    bag[item] = bag.get(item, 0) + n
    if bag[item] <= 0:
        bag.pop(item, None)
    return bag


def shopping_list(mart, bag, have_money=None):
    """mart で買うもの [(品, 一覧での位置, 値段, 欲しい数)]。HP の道具は店にある中で強いもの1種類。
    have_money が分かっていれば、上から順に買える分だけ"""
    items = mart_lists().get(mart) or []
    out = []
    for it, want in STOCK_HP:
        if it in items:
            n = want - bag.get(it, 0)
            if n > 0:
                out.append((it, items.index(it), prices().get(it, 0), n))
            break
    for it, want in STOCK_CURE:
        if it in items:
            n = want - bag.get(it, 0)
            if n > 0:
                out.append((it, items.index(it), prices().get(it, 0), n))
    if have_money is not None:
        left, cut = have_money, []
        for it, idx, pr, n in out:
            k = min(n, left // pr) if pr else n
            if k > 0:
                cut.append((it, idx, pr, k))
                left -= k * pr
        out = cut
    return out


def best_hp_item(bag, missing_hp):
    """missing_hp（減っている HP）を回復するのに、無駄の少ない道具。持っていなければ None。
    減った量以上を回復できる中でいちばん弱いもの。無ければいちばん強いもの"""
    have = [it for it in HEAL_HP if bag.get(it, 0) > 0]
    if not have:
        return None

    def amount(it):
        return 10 ** 6 if HEAL_HP[it] is None else HEAL_HP[it]
    enough = [it for it in have if amount(it) >= missing_hp]
    if enough:
        return min(enough, key=amount)
    return max(have, key=amount)


def cure_item(bag, status):
    """状態異常 status（psn / par / slp / brn / frz）を治す道具。治すだけの道具を、なんでもなおし より先に使う"""
    have = [it for it, st in CURE.items() if status in st and bag.get(it, 0) > 0 and it != "ITEM_FULL_RESTORE"]
    if not have:
        return None
    return min(have, key=lambda it: (len(CURE[it]), prices().get(it, 0)))
