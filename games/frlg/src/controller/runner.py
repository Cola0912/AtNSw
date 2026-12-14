"""自動進行の実行部。手順（data/story_replay/procedure.json）を、画面を見ながら1手ずつ実行する。

ループ: 画面を見る → 会話・はい/いいえ・戦闘なら処理する → フィールドなら位置を推定する
        → 目的地までの経路を探す → 最初の1歩だけ入力する → また画面を見る（閉ループ）
- 1歩ごとに位置を確かめるので、ぶつかり・NPC・ワープのずれがあっても、その場から経路を探し直す
- 速さより確実さを優先する（ユーザーの方針）
- レポート（セーブ）は書かない。ポケモンをもらう手順（gift_mon）と固定シンボル（static_encounter）では、
  色違いの乱数調整のために止まる。ただし catch_static の付いた固定シンボル（カビゴン。2026-12-08 ユーザー「カビゴンは捕まえる」）は
  乱数調整せずに捕まえる。逃げる・倒すと二度と会えないので、逃げるべき場面では止まる
- 野生のポケモンとの戦闘は、色違いかどうかの判定がまだ無いので止まる（色違いを逃げないため）
"""
import json
import re
import time

import cv2
import numpy as np
from collections import deque
from dataclasses import dataclass, field

from navigation.gamestate import GameState
from battle.brain import (first_strike, load_party, matchup, switch_in_damage, move_cursor_presses, new_uid, pick_move, save_party, species_of,
                          status_move, uid_of, weaken_move, wild_level_range)
from battle.calc import TURN_TIE
from battle.data import moves as moves_data
from navigation.items import approaches, load_collected, mark_collected, pickups
from navigation.pathfind import Caps, Costs, Options, State, find_route, map_graph
from recognition.battle import (MonRecognizer, caught_mark, double_field, encounter_species, hp_fraction, opp_hp_fraction, opp_name,
                                wild_gender)
from recognition.hpdigits import battle_hp, opp_level
from recognition.localize import to_gba
from recognition.screen import sign_box, text_waiting
from recognition.textwatch import STREAM, TextWatcher
from common.paths import DATA, LOGS as LOGS_DIR
from controller.safety import SafetyMonitor, incoming_damage, my_max_hp_low
from controller import double as dbl
from telemetry.client import NullTelemetry, det

# 文で読んだ状態異常（表示名）→ ダメージ計算の状態（calc.Mon.status。やけどは物理半減、まひは素早さ 1/4）
_STATUS_CODE = {"やけど": "brn", "まひ": "par", "どく": "psn", "もうどく": "tox", "ねむり": "slp", "こおり": "frz"}


def _status_code(conds):
    return next((_STATUS_CODE[c] for c in conds or [] if c in _STATUS_CODE), "")


FIELD_ACCEPT = 0.72          # 位置推定をフィールドとみなす下限（実機の暗い画面で 0.845、会話・戦闘の誤一致は 0.86 以下）
NEAR_MARGIN = 0.03           # 予想位置の近くの一致を、最良の一致よりこれだけ低くても採る
STILL_OFFSET = 3             # マス揃いからのずれ（px）がこれ以下なら立ち止まっている
# 一致度が FIELD_ACCEPT に届かなくても、続きの位置（直前の位置・行き先の近く、同じマップ）で、
# 別のマップの候補より大きく高ければフィールドとみなす（実機: トキワの森の北の入口で 0.63、2番目の別マップは 0.26）
LOW_ACCEPT = 0.55
# 霧のかかったマップ（ポケモンタワーの 3F より上。画面に霧が重なり、位置推定の一致度が 0.55〜0.7 に下がる）
FOG_MAPS = {f"MAP_POKEMON_TOWER_{i}F" for i in range(3, 8)}
FOG_LOW_ACCEPT = 0.38        # 霧のマップの下限（6F でイタコが 3 人並ぶ所は 0.42。別のマップの最良は 0.30）
LOW_MARGIN = 0.15            # 森の中は別マップ（きのみのもり 0.42）も似る。実機の森の北: 0.625 と 0.418
LOW_NEAR = 3                 # 直前の位置・行き先からのマス数
LOW_MARGIN_FAR = 0.08        # つながっていないマップとの差（ワープしないと行けないので、似ていても小さい差でよい）
LOW_FAR_MARGIN = 0.15        # 直前の位置の近くの候補を、遠くの最良の候補（どちらも FIELD_ACCEPT 未満）より優先してよい差
STEP_MS = 267               # 1マス歩く時間（16フレーム、59.73fps）
STEP_EXACT = 16 / 59.7275 * 1000   # 続けて歩くときの1マスの時間（ms）。予約入力の切り替え時刻の計算に使う
SWITCH_EARLY = STEP_EXACT / 2      # 方向の切り替えは、その区間の最後の1マスの真ん中で行う（前後に半マス分の余裕）
RUN_EXACT = 8 / 59.7275 * 1000    # 走る（B を押しながら）ときの1マスの時間（8フレーム）
# 自転車の1マスの時間（6フレーム: bike.c → PlayerRideWaterCurrent → MOVE_SPEED_FAST_2 の 2,3,3,2,3,3 ドット）
BIKE_EXACT = 6 / 59.7275 * 1000
BIKE_MOUNT_MIN = 6                # これより短い区間では自転車に乗らない（乗るのに 1 秒ほどかかる）
MAX_CHAIN = 40                     # 1回の予約で歩く最大マス数
WARP_WAIT_MAX = 16                 # ワープの床に乗ってからマップが変わるまで待つ回数（0.15 秒ずつ、約 2.4 秒）
WARP_ARRIVE_S = 0.35               # ワープで着いてから次の入力までの待ち
DOOR_OPEN_DIFF = 12.0              # カードキーの扉: 押す前と後の正面の画面の差がこれ以上なら開いた
HOLD_EARLY_MS = 60          # 長押しは n マス分よりこれだけ早く離す
TURN_MS = 60                # 向きが違うとき、向き変更の分だけ長く押す（実機の値は未確認。足りなければ閉ループで補う）
OPPOSITE = {"UP": "DOWN", "DOWN": "UP", "LEFT": "RIGHT", "RIGHT": "LEFT"}
DIRS_XY = {"UP": (0, -1), "DOWN": (0, 1), "LEFT": (-1, 0), "RIGHT": (1, 0)}
# 出ると中の仕掛けが戻るマップ（Route23 の OnTransition が VAR_MAP_SCENE_VICTORY_ROAD_* を 0 にする）。回復はセンターより道具を先に
RESET_ON_EXIT_MAPS = {"MAP_VICTORY_ROAD_1F", "MAP_VICTORY_ROAD_2F", "MAP_VICTORY_ROAD_3F"}
# フラグが立つと台本（setmetatile）で通れるようになるマス。地図の衝突は変わらないので経路探索に教える
# 倒すまで setmetatile の柵が閉じているマス（マップを読み込むたびの台本 OnLoad）。経路探索の地図には無いので、ふさがったマスとして渡す
TRAINER_BARRIERS = {
    "MAP_ROCKET_HIDEOUT_B1F": (["TRAINER_TEAM_ROCKET_GRUNT_12"], [(20, 19), (21, 19), (20, 20), (21, 20)]),
    "MAP_ROCKET_HIDEOUT_B4F": (["TRAINER_TEAM_ROCKET_GRUNT_16", "TRAINER_TEAM_ROCKET_GRUNT_17"],
                               [(17, 12), (18, 12), (17, 13), (18, 13)]),
}
FLAG_OPENS = {
    "FLAG_FOUND_BOTH_VERMILION_GYM_SWITCHES": ("MAP_VERMILION_CITY_GYM", [(4, 6), (5, 6), (6, 6), (4, 7), (5, 7), (6, 7)]),
}
# 旗が立つと起きなくなる座標イベント（マップに入ったときの台本が VAR_TEMP_* を変える。経路探索は VAR_TEMP を UNKNOWN とする）
# グレンジムの扉: ひみつのカギを拾う（FLAG_HIDE_POKEMON_MANSION_B1F_SECRET_KEY）と、島に入るたび VAR_TEMP_1 = 1 になり
# 「かぎが かかっている」の床が起きない（CinnabarIsland_EventScript_CheckUnlockGym）
FLAG_COORD_PASS = {
    "FLAG_HIDE_POKEMON_MANSION_B1F_SECRET_KEY": [("MAP_CINNABAR_ISLAND", 20, 5)],
}
# 踏んでも変数を書き換えるだけで何も起きない座標イベント（いつでも通ってよい）
# クチバ港: 船から町へ戻るときの床（VermilionCity_EventScript_ExitedTicketCheck は乗船券の確認を戻すだけ）。
# これを通れないとみなして、サント・アンヌ号の中から町のポケモンセンターへ回復に行けなかった
HARMLESS_COORD = {("MAP_VERMILION_CITY", 22, 32), ("MAP_VERMILION_CITY", 23, 32)}
# 旗が立っていれば、会話が出るだけで通り抜けられる座標イベント
# クチバ港の乗船券の確認（VermilionCity_EventScript_CheckTicket）: ふねのチケットを持っていれば見せて通る
TEXT_ONLY_COORD = {
    "FLAG_GOT_SS_TICKET": [("MAP_VERMILION_CITY", 22, 33), ("MAP_VERMILION_CITY", 23, 33)],
}


def hold_ms(n, d, facing):
    """n マス（2 以上）を長押しで歩くときの押す長さ（ms）。

    離した時点で歩き始めていたマスは最後まで進むので、離す時刻が「n マス目を歩いている間」に入ればよい。
    - 向きが d と分かっている: n マス目の終わりより HOLD_EARLY_MS 早く離す
    - 向きが d と違うと分かっている: 向き変えの TURN_MS だけ長く押す
    - 向きが分からない（戦闘のあとの候補の集合で、d も入っている）: 2 つの場合の両方で n マス目に入るよう、
      その重なり（TURN_MS 〜 STEP_MS）の真ん中で離す。前は「違う」とみなして n*STEP_MS 押していたため、
      実際は d を向いていると、離す時刻がちょうどマスの境目になり、数 ms の揺れで 1 マス行き過ぎ・足りないが出た
      （2026-12-08 トキワの森。M5Stack の独自ファームで 5 回）"""
    if isinstance(facing, frozenset):
        if facing == frozenset([d]):
            facing = d
        elif d not in facing:
            facing = None          # d ではないと分かっている
        else:
            return round((n - 1) * STEP_MS + (TURN_MS + STEP_MS) / 2)
    return n * STEP_MS - HOLD_EARLY_MS + (0 if facing == d else TURN_MS)
SPIN_ORDER = ("UP", "RIGHT", "DOWN", "LEFT")   # その場で回る順（時計回り）


_TMHM_CACHE = {}


def can_learn_tmhm(species, item):
    """pokefirered の src/data/pokemon/tmhm_learnsets.h で、その種がそのわざマシン・ひでんマシンを覚えられるか。
    表が読めないときは True（止めない）。ITEM_HM06 → HM06_*、ITEM_TM26 → TM26_*"""
    import re
    if not _TMHM_CACHE:
        from pathlib import Path
        p_ = Path(__file__).resolve().parents[2] / "sources" / "pokefirered" / "src" / "data" / "pokemon" / "tmhm_learnsets.h"
        try:
            txt = p_.read_text(encoding="utf-8")
        except OSError:
            return True
        for m_ in re.finditer(r"\[(SPECIES_\w+)\]\s*=\s*TMHM_LEARNSET\((.*?)\),\n", txt, re.S):
            _TMHM_CACHE[m_.group(1)] = set(re.findall(r"TMHM\(((?:TM|HM)\d\d)_", m_.group(2)))
    key = item.replace("ITEM_", "")
    if species not in _TMHM_CACHE:
        return True
    return key in _TMHM_CACHE[species]


class Stop(Exception):
    """自動では続けられない（ユーザーの判断が要る）"""


class StopRequested(Stop):
    """停止予約（scripts/request_stop.py）で、区切りのよいところ（フィールド・戦闘外）で止まった"""


def stop_request_path(dry_run=False):
    return LOGS_DIR / ("stop_request_dry.json" if dry_run else "stop_request.json")


@dataclass
class Ctx:
    answers: list = field(default_factory=list)     # これから答える はい/いいえ（True=はい）
    battle: str | None = None                       # "trainer" なら戦う
    log: list = field(default_factory=list)
    ui: int = 0                                     # 処理した会話・戦闘の画面の数
    last_ui: str | None = None                      # 直前に処理した画面の種類（フィールドに戻ると None）
    in_battle: str | None = None                    # 戦闘中なら "trainer" / "wild"
    mon: dict | None = None                         # 野生戦の相手（種類・色違い）
    fled: bool = False
    catching: bool = False                          # 捕まえようとしている（ボールを投げる）
    ball_only: bool = False                         # 弱らせ役が削られたので、主力に入れ替えてボールだけ投げる
    catch_target: bool = False                      # 捕まえたい相手（途中で逃げることにしても、倒さないようにする）
    throws: int = 0
    weaken: int = 0                                 # 捕まえる前に弱らせた回数
    switched: bool = False                          # 手持ちを入れ替えた
    order: list | None = None                       # 入れ替えたあとの戦闘中の手持ち画面の並び（入れ替えは先頭と k 番目の交換）
    tactic_switches: int = 0                        # 形勢・混乱・命中の低下で入れ替えた回数（この戦闘）
    benched: set = field(default_factory=set)       # 形勢が悪くて引っ込めた (uid, 相手の種類)。同じ相手には戻さない
    learning: str | None = None                     # 覚えようとしている技（「〜を おぼえたい」の文）
    forget_slot: int | None = None                  # 「わすれさせますか?」に はい と答えた後、技の画面で選ぶ位置（0〜3）
    forget_wait: int = 0                            # 技の画面が出るのを待った回数
    switch_mt: float = 0.0                          # 入れ替えを始めた時刻（time.monotonic）。これより前に見えた「〜は どうする?」は古い
    training: bool = False                          # 育てる途中のポケモンが自分で戦っている
    train_turns: int = 0                            # 育てる戦いで攻撃したターン数
    seen: set = field(default_factory=set)          # この戦闘で場に出た自分のポケモン（努力値が入る手持ち）
    avoid: bool = False                             # 野生戦の相手から逃げる（努力値が目的と違う）
    # 画面の文字から分かったこと（recognition/textwatch.py）
    text_species: str | None = None                 # 「やせいの 〜が とびだしてきた」の種類
    result: str | None = None                       # 文で確かめた戦闘の結果 fled / caught / defeated
    decline_q: tuple | None = None                  # 覚えない技の問いで最後に答えた問い（技, forget_q / giveup_q）
    last_q: str | None = None                       # 直前の問いの種類 nickname_q / forget_q / want_learn
    yn_answered: tuple | None = None                # 最後に答えた問いの文と時刻（枠が閉じても残す）
    yn_last: tuple | None = None                    # 最後に答えた はい/いいえ（問いの種類, 問いの文, 答え）。枠が閉じたら None
    evo: str | None = None                          # 進化しかけている種類（「〜の ようすが」）
    evo_uid: str | None = None                      # 進化しそうな手持ちの uid（同じ種類が2匹いるとき、レベルが上がった方）
    evo_done: str | None = None                     # 「おめでとう」で進化の記録を直した後の種類（二重に直さない）
    active: str | None = None                       # 「〜は どうする?」の種類（場に出ている自分のポケモン）
    wild_decided: bool | None = None                 # 野生の相手への方針: False=これから決める、True=決めた、None=決める相手がいない
    trainer_mon: dict | None = None                 # トレーナー戦で相手が繰り出したポケモン（「〜は 〜を くりだした」の種類）
    trainer_id: str | None = None                   # この戦闘の相手のトレーナー（手持ちのデータから 1 人に決まったとき）
    trainer_seen: list = field(default_factory=list)  # この戦闘で相手が繰り出した種類（どのトレーナーかを絞る）
    status_tries: int = 0                           # 捕まえる前に状態異常の技を使った回数
    q_wait: int = 0                                 # 技の問いの はい/いいえ が出るのを待った回数（_hold_for_question）
    # ダブルバトル（controller/double.py）
    double: bool = False                            # ダブルバトル中
    what_do_mt: float = 0.0                         # 最後の「〜は どうする?」が見えた時刻
    d_last_t: float = 0.0                           # 最後に 1 匹分の行動を選び終えた時刻
    d_last_pos: str | None = None                   # 最後に行動を選んだ自分の位置 "L"/"R"
    d_wait: int = 0                                 # 「〜は どうする?」の新しい文を待った回数
    d_opp: dict = field(default_factory=dict)       # 相手の位置 → 種類・レベル など
    d_turn: int = 0                                 # ダブルバトルのターン数（左を選んだ回数）


class Runner:
    def __init__(self, world, pad, source, localizer, classifier, log=print, sleep=time.sleep,
                 settle=0.12, max_steps=600, encounter_cost=20.0, dry_run=True, max_hold=8):
        self.w, self.pad, self.src = world, pad, source
        self.loc, self.cls = localizer, classifier
        self.ace_want = {}          # 任意コード実行の準備で捕まえに来た種類（scripts/ace_prep.py）
        # デバッグ表示（OBS）へのテレメトリー。既定は何もしない。ev_train などが Telemetry を入れる
        self.tm = NullTelemetry()
        self.dataset = None              # 認識データセットの収集（telemetry.dump.Collector）。None なら集めない
        self._log_fn = log
        self.log = self._log
        self.sleep, self.settle = sleep, settle
        self.max_steps = max_steps
        self.max_hold = max_hold         # 1回の長押しで進む最大マス数
        self.mon = MonRecognizer()
        self.wild_log = []               # 出会った野生ポケモン（倒した数は努力値の計算に使う）
        self.run_hp = 0.3                # 野生戦でHPがこれを下回ったら逃げる
        self.heal_hp = 0.5               # 戦闘のあとHPがこれを下回っていたら、先へ進む前に回復する
        self.trainer_hp = 0.8            # トレーナー戦（逃げられない）の前に必要なHP
        self.catch_hp = 0.6              # 捕まえる（ボールを投げる間に攻撃を受ける）のに必要なHP
        self.auto_catch = True           # 捕まえる対象にはボールを投げる（False なら止まる）
        self.max_throws = 8
        self.last_hp = None              # 最後に読んだHPの割合（戦闘中にだけ読める）
        self.healing = False
        self.evolve_ok = False           # 戦闘後の進化を許すか（既定はキャンセル: ヒトカゲの方針）
        self.wild_policy = None          # (種類, 相手の情報) -> "fight"/"run"/"catch"（努力値回収のとき）
        self.balls = None                # モンスターボールの残り（分かっているとき。投げるたびに1減らす）
        self.on_throw = None             # ボールを投げたときに呼ぶ（残りの記録用）
        self.ball_floor = 0              # これ以下になったら、捕獲の途中でも投げない（色違い用の予備。ev_train の --ball-reserve）
        self.allow_switch = True         # 弱らせるために手持ちを入れ替えてよい
        self.max_weaken = 3              # 捕まえる前に弱らせる最大の回数
        self.member_hp_exact = {}        # 種類 -> (いまのHP, 最大HP)。戦闘画面の数字で読めたもの
        self.status_bad = False          # 自分のポケモンが状態異常（まひ・どく など）。回復するまで True
        self.pp_low = 2                  # 主力の攻撃技のPPがこれ以下になったら、倒せなくなる前に回復しに行く
        self.on_wild_result = None       # (種類, "defeated"/"fled") を受け取る
        self.on_battle_end = None        # (野生/トレーナー, 場に出た自分のポケモン, 相手の種類) を受け取る
        self.level_hook = None           # (ジムリーダー・ライバルの識別子, 状態) を受け取り、レベルが足りなければ上げる
        self.leveling = False            # レベル上げの最中（野生とは戦う）
        self.item_hook = None            # フィールドで回復の道具を使う（scripts/autoplay.py。bag_tool）。全部直せたら True
        self.shop_hook = None            # ポケモンセンターで回復したあと、同じ町のショップで回復の道具を買い足す
        self.battle_item_hook = None     # 戦闘中に回復の道具を使う (道具, 戦闘中の手持ち画面の位置) → 使えたら True
        self.item_walk_min = 40          # ポケモンセンターまでこれより遠ければ、先に道具で回復する（近ければ歩いて無料で）
        self.teach_hook = None           # 実機でひでんマシン・わざマシンを覚えさせる（scripts/teach_tool.py）
        self.after_op_hook = None        # 手順を1つ終えたあと（自転車をもらったら登録する など）
        self.mart_hook = None            # 実機: ショップで買う（scripts/mart_tool.py）。op と立っている位置を渡す
        self.force_fight = False         # この手順の野生は捕まえず・逃げずに戦う（ポケモンタワーのガラガラの幽霊）
        self.static_catch = None         # この手順の固定シンボルを捕まえる {species, level}（逃げる・倒すと二度と会えない。カビゴン）
        self.static_max_throws = 40      # 固定シンボルにはボールの数の許す限り投げる
        self.dynamic_warp = None         # エレベーターで選んだ階（MAP_DYNAMIC のワープの行き先）
        self.flash_active = False        # フラッシュを使った（洞窟の外に出ると消える）
        self.field_move_hook = None      # 実機: 手持ちの画面からフィールドの技（フラッシュ）を使う（party_tool）
        self.fly_hook = None             # 実機: そらをとぶ（手持ち → そらをとぶ → 地図で十字キーの列 → A）。(十字キーの列, 行き先) を渡す
        self.defer_rng = False           # もらう・固定シンボルのポケモンを、止まらずに後回しの一覧へ書いて飛ばす
        self.fly_ok = True               # そらをとぶ を移動に使う（2026-12-08 ユーザー「そらをとぶを入手後は移動に活用して」）
        self.dex_hook = None             # 実機: 図鑑の捕まえた数が足りなければ近くで捕まえる（dex_gate の手順）
        self.nurses = _nurse_tiles(world)
        self.event_settle = 0.0 if dry_run else 2.0   # 話しかけ・イベントのあと、フィールドが続くのを待つ秒数
        self.last_gba = None
        self.costs = Costs(encounter=encounter_cost)
        self.caps = Caps()
        self.surfing = False             # なみのり中（経路探索の出発の状態。水に入る・上がる・ワープで切り替える）
        self.run_ok = True               # シューズがあれば走る（False で常に歩く）
        self.temp_hidden = set()         # (マップ, 人の番号) その場で消した木・岩（マップを出ると戻る）
        self.boulder_pos = {}            # (マップ, 人の番号) -> (x, y) かいりきで動かした岩（マップを出ると戻る）
        self.assume_moves = set()        # 仮想ゲーム用: 覚えたとみなす技（ひでんマシンを覚えさせた手順のあと）
        self.can_run = False
        self.dry_run = dry_run
        self.pos = None              # 最後に確かめた位置 (map, x, y)
        self.visited_maps = []       # 画面で確かめたマップ（入った順。段階のあとの道具集めで、通っただけのマップも回る）
        # 自転車（SELECT に登録済みなら bike_ok）。on_bike は乗っているとみなしているか。乗れないマップへ移ると
        # ゲームが降ろす（overworld.c GetAdjustedInitialTransitionFlags）ので、マップが変わったときに直す
        self.bike_ok = False
        self.on_bike = False
        self.bike_short = 0
        self.no_bike_maps = set()
        self.facing = None           # 分かっているときだけ
        self.trace = []
        self.graph = map_graph(world)   # 位置推定で先に調べる隣のマップ
        self.blocked = set()            # 実際に進めなかったマス（同じマップにいる間だけ有効）
        self.chain_ok = True
        self.op_items = set()          # 手順で拾った道具の flag（仮想ゲームでは記録のファイルに書かないので、ここで覚える）
        self.spin_grind = True          # 稼ぎはその場で向きを変えて野生を待つ（歩かない）
        self.spin_ms = 40               # 向きだけ変える短い押下（ms）
        self.spin_dir = None            # 旋回で最後に押した向き
        self.spin_hist = deque(maxlen=3)   # 旋回で最近押した向き（戦闘のあとの向きの候補）
        self.spin_release_ms = 160      # 向き変更（8フレーム=134ms）より十分長く空ける（実機の入力の揺れを見込む）
        # 画面の文字の見張り。実機は logs/ocr_stream.jsonl、DRY_RUN は logs/ocr_stream_dry.jsonl に書く
        self.text = TextWatcher(path=STREAM if not dry_run else STREAM.with_name("ocr_stream_dry.jsonl"),
                                ledger=LOGS_DIR / ("event_ledger.jsonl" if not dry_run else "event_ledger_dry.jsonl"),
                                state_path=LOGS_DIR / ("text_state.json" if not dry_run else "text_state_dry.json"),
                                sample_dir=None if dry_run else LOGS_DIR / "ocr_samples",
                                seq_dir=None if dry_run else LOGS_DIR / "ocr_seq")
        self.text.on_state = self._ocr_state
        self.expect_moves = {}            # レベルで覚えるはずの技（覚える技の表からの予定。文で確かめるまで記録しない）
        # 進化は既定で許す（ユーザーの方針 2026-12-06。ヒトカゲのキャンセルも解禁した）
        self.cancel_evolution = set()   # 進化は既定で許す。ここにある種類だけ B でキャンセル（2026-12-06 ヒトカゲの進化も解禁）
        # 主に戦うポケモン（努力値を入れる。PP・回復の判断の基準）。None なら手持ちの先頭
        self.main_species = None
        self.on_evolve = None            # 進化したときに呼ぶ (前, 後)。ev_train が努力値の記録の種類を直す
        # 育てる途中のポケモン（先頭に置き、努力値の相手ではヒトカゲに入れ替えて経験値を分ける。無害な相手とは自分で戦う）
        self.trainees = {"SPECIES_CATERPIE", "SPECIES_METAPOD", "SPECIES_BUTTERFREE"}
        self.balancing = None            # 均等なレベル上げの最中に育てている種類（autoplay の balance）
        self.progress_hook = None        # 手順を始めるたびに (段階, 手順の番号) で呼ぶ（ブラウザーの再開ボタン用の記録）
        self.home_map = None             # 位置がまだ分からないときに使うマップ（--where）
        # 最後に確かめた位置（前の実行のものも）。そのまま信用はせず、見た目が同じ場所を区別する手がかりにだけ使う
        self.last_pos_path = LOGS_DIR / ("last_pos.json" if not dry_run else "last_pos_dry.json")
        # 技の記録（当たったか・急所・相手の HP の減り・倒したか）。2026-12-09 ユーザー「技が有用だったかどうかを記録しよう」
        from battle.move_log import MoveLog
        self.movelog = MoveLog(LOGS_DIR / "move_log.jsonl", enabled=not dry_run)
        self._pp_pending = None
        self.last_saved_map = None
        try:
            self.last_saved_map = json.loads(self.last_pos_path.read_text(encoding="utf-8"))["map"]
        except Exception:
            pass
        self.pp = self._load_pp()        # {種類: [技ごとの残りPP]}（分かっているポケモンだけ）
        self.move_use = {}               # {(種類, 技の番号): 回復してから使った回数}（主力の技を決める）
        self.conds = {}                  # {uid: [状態異常・混乱・メロメロ]}（文で読んだもの。UI に出す）
        self.opp_conds = []              # 相手の状態異常など（戦闘ごと）
        self.stages = {"me": {}, "opp": {}}   # 能力の段階（文で読んだもの。戦闘の終わり・入れ替えで戻す。ダメージ計算に使う）
        self.max_status_tries = 3        # 捕まえる前に状態異常の技（ねむりごな など）を試す回数の上限
        self.trainer_hint = None         # いま戦うトレーナー（TRAINER_X かスクリプトのラベル）が分かっていれば入れる
        self.member_hp = {}              # {種類: HPの割合}（回復してから分かっているポケモンだけ。分からなければ入れ替え先にしない）
        self._load_hp()
        # 安全監視（通常の判断とは別に、危ない行動を拒否する）。DRY_RUN の仮想ゲームは画像が変わらないことがあるので映像の監視は実機だけ
        self.safety = SafetyMonitor(clock=getattr(source, "clock", time.monotonic))
        self.safety_frames = not dry_run
        self.lead_ko_risk = 0.01         # 先頭（ヒトカゲ）が急所で倒される確率の上限
        self.max_train_turns = 8         # 育てる戦いのターンの上限（トランセル・コクーンの かたくなる の連発で長引くのを防ぐ）
        self.sub_ko_risk = 0.07          # 入れ替えたポケモン（キャタピーなど）の上限。急所1回分（1/16）は許す
        self._ctx = None                 # wait_field で処理中の Ctx（文の見張りが戦闘中かを知るため）
        self.cur_op = None               # いま実行している手順の要約（停止時の保存 telemetry/dump.py）
        self.last_plan = None            # 最後の経路探索の要約（同上）

    def _log(self, text):
        self._log_fn(text)
        try:
            self.tm.log(text)
        except Exception:
            pass

    # ---------- 観測 ----------
    def _prior(self, extra=()):
        maps = [m for m in extra if m]
        if self.pos:
            maps.append(self.pos[0])
            maps += sorted(self.graph.get(self.pos[0], ()))
        for m in [m for m in extra if m]:
            # 行き先のマップのとなり（続けて歩いて行き過ぎ、行き先の道路にあるゲートの建物へ入ったとき。2026-12-08 15ばんどうろ）
            maps += sorted(self.graph.get(m, ()))
        return list(dict.fromkeys(maps))

    def observe(self, prior=(), expect=None, strict=False):
        """expect=(map,x,y): 予想位置。似た模様が続く場所（洞窟など）では、予想位置の近くの一致を優先する"""
        t_obs = time.perf_counter()
        try:
            frame = self.src.frame()
        except Stop:
            raise
        except Exception as e:
            # OBS の終了・仮想カメラの停止などで映像が取れない → 安全に止まる（予約入力を取り消してボタンを離す）
            from controller.safety import Verdict
            self._safety_stop(Verdict(False, f"映像を取得できない（{e}）", alt="stop"))
        t_cap = time.perf_counter()
        # デバッグ表示の M5Stack（ESP32）の欄: 60 秒ごと、入力を送っていないときだけ接続状態を問い合わせる
        if not self.dry_run and hasattr(self.pad, "status") and time.monotonic() - getattr(self, "_pad_status_t", -1e9) > 60:
            try:
                if not self.pad.busy():
                    self._pad_status_t = time.monotonic()
                    self.tm.set(pad=self.pad.status(query=True))
            except Exception:
                pass
        if self.safety_frames:
            v = self.safety.on_frame(frame, len(self.trace))
            if not v.ok:
                self._safety_stop(v)
        gba = to_gba(frame)
        self.last_gba = gba
        st = self.cls.classify(gba)
        try:
            self.text.update(frame, st.kind, gba=gba, in_battle=getattr(self._ctx, "in_battle", None))
        except Exception as e:      # 文字が読めなくても進行は止めない（判断は画面の種類で行う）
            self.log(f"  文字の読み取りで例外: {e!r}")
        t_cls = time.perf_counter()
        if st.kind in ("black", "field_or_other") and not strict:
            dk = self._dark_guess(gba, expect)
            if dk is not None:
                self._publish(frame, gba, st, "field", dk, [], t_obs, t_cap, t_cls, note="暗い洞窟（予想位置）")
                return "field", dk
        if st.kind != "field_or_other":
            self._publish(frame, gba, st, st.kind, None, [], t_obs, t_cap, t_cls)
            return st.kind, st
        if text_waiting(gba) or sign_box(gba):
            # 普段の会話と違う見た目の文の枠（看板の灰色の枠など）。送りの赤い▼が出ているので会話として送る
            self._publish(frame, gba, st, "dialog", None, [], t_obs, t_cap, t_cls, note="送りの矢印・看板の枠")
            return "dialog", st
        hits = self.loc.locate(gba, prior=self._prior(prior) or None, accept=FIELD_ACCEPT)
        all_hits = list(hits)
        # マップの外（地形画像の縁に貼った隣のマップの部分）に当たった結果は使わない
        hits = [h_ for h_ in hits if 0 <= h_.x < self.w.maps[h_.map_id].width and 0 <= h_.y < self.w.maps[h_.map_id].height]
        h = hits[0] if hits else None
        if h is not None:
            h = self._disambiguate_same_look(gba, h, hits, prior)
        if h is not None and not strict and expect and expect[0] != h.map_id and expect[0] in self.loc.full:
            # 見た目が同じ別のマップ（サントアンヌ号の地下の 1 号室と 2 号室など）と同点: ドアの行き先として予想したマップを採る
            # （2026-12-09 実機: 2 号室に入ると 1 号室と読み、出て入り直すのを繰り返して止まった）
            sc_ = self.loc.score_at(gba, expect[0], expect[1], expect[2])
            if sc_ >= h.score - 0.01:
                if (h.x, h.y) == tuple(expect[1:3]):
                    self.log(f"  見た目が同じ {h.map_id} と {expect[0]} を区別: 予想した {expect[0]} とする")
                h = type(h)(expect[0], expect[1], expect[2], sc_, h.offset if (h.x, h.y) == tuple(expect[1:3]) else (0, -1))
        for e in ([] if strict else [expect, self.pos]):
            if h is None or not e or e[0] != h.map_id:
                continue
            if (h.x, h.y) == tuple(e[1:3]) and abs(h.offset[0]) <= STILL_OFFSET and abs(h.offset[1] + 1) <= STILL_OFFSET:
                break
            sc = self.loc.score_at(gba, e[0], e[1], e[2])
            if sc >= h.score - NEAR_MARGIN:
                # 予想位置でもほぼ同じくらい一致する（同じ見た目が続く通路など。最良の一致がマス揃いからずれることもある）
                # → 歩いた結果として予想位置を採る
                h = type(h)(e[0], e[1], e[2], sc, (0, -1))
                break
        if h and not strict and h.score < FIELD_ACCEPT:
            # 最良の候補が低く、しかも直前の位置から遠い（森の中の似た場所。2026-12-06 トキワの森 (4,13) が (40,33) に負けて止まった）
            # → 直前の位置・行き先の近くの候補を調べ、大きく負けていなければそちらを採る（1回の観測で遠くへは動けない）
            for e in (expect, self.pos):
                if not e or (e[0] == h.map_id and abs(e[1] - h.x) + abs(e[2] - h.y) <= LOW_NEAR):
                    continue
                n = self.loc.locate_near(gba, e[0], e[1], e[2], radius=LOW_NEAR)
                if n and n.score >= LOW_ACCEPT and h.score - n.score <= LOW_FAR_MARGIN:
                    h = n
                    break
        low_ = FOG_LOW_ACCEPT if h is not None and h.map_id in FOG_MAPS else LOW_ACCEPT
        if h and not strict and low_ <= h.score < FIELD_ACCEPT and self._low_accept_ok(h, hits, expect, prior):
            self.log(f"  位置の一致が低い（{h.score:.2f}）が、続きの位置で別のマップより十分高いのでフィールドとみなす: "
                     f"{h.map_id} ({h.x}, {h.y})")
            h = type(h)(h.map_id, h.x, h.y, FIELD_ACCEPT, h.offset)
        if h and h.score >= FIELD_ACCEPT and abs(h.offset[0]) <= STILL_OFFSET and abs(h.offset[1] + 1) <= STILL_OFFSET:
            if self.flash_active and self.w.maps[h.map_id].header.get("is_outdoor"):
                self.flash_active = False        # 外に出るとフラッシュは消える（overworld.c）
            if h.map_id != self.last_saved_map:
                self.last_saved_map = h.map_id
                try:
                    self.last_pos_path.parent.mkdir(exist_ok=True)
                    self.last_pos_path.write_text(json.dumps({"map": h.map_id, "x": h.x, "y": h.y,
                                                              "t": time.strftime("%Y-%m-%d %H:%M:%S")}), encoding="utf-8")
                except Exception:
                    pass
            self._publish(frame, gba, st, "field", h, all_hits, t_obs, t_cap, t_cls)
            return "field", h
        self._publish(frame, gba, st, "unknown", h, all_hits, t_obs, t_cap, t_cls)
        if self.dry_run and __import__("os").environ.get("ROUTE_DEBUG"):
            self.log(f"  （調べる用）判定できない: 種類 {st.kind} 最良 {h} 候補 {[(a.map_id, a.x, a.y, round(a.score, 3)) for a in all_hits[:4]]} "
                     f"いま {self.pos} 予想 {expect} prior {prior}")
        return "unknown", h

    def _auto_flash(self):
        """暗い洞窟に入ったら（回復で外に出て戻ったときも）フラッシュを使ってから歩く"""
        if self.flash_active or not self.pos:
            return
        m = self.w.maps.get(self.pos[0])
        if m is None or not m.header.get("requires_flash") or not self.knows("MOVE_FLASH"):
            return
        if self.dry_run:
            self.log("  （仮想ゲーム）暗い洞窟なので フラッシュ を使ったとみなす")
        elif self.field_move_hook:
            self.log("  暗い洞窟なので フラッシュ を使う")
            self.field_move_hook({"move": "MOVE_FLASH", "name": "フラッシュ"})
        else:
            return
        self.flash_active = True

    def _dark_guess(self, gba, expect):
        """フラッシュを使う前の暗い洞窟（イワヤマトンネル。主人公のまわりの小さな円しか見えない）では
        地形の照合ができないので、真ん中だけ明るく四隅が真っ暗なら、予想位置にいるとみなす。
        フラッシュの手順（field_move）の位置まで、着いてすぐの1マスだけで使う想定"""
        e = expect or self.pos
        if not e or self.flash_active:
            return None
        m = self.w.maps.get(e[0])
        if m is None or not m.header.get("requires_flash"):
            return None
        center = float(gba[64:96, 104:136].mean())
        corners = max(float(gba[:24, :32].mean()), float(gba[:24, -32:].mean()),
                      float(gba[-24:, :32].mean()), float(gba[-24:, -32:].mean()))
        if center < 30 or corners > 12:
            return None
        from recognition.localize import Hit
        return Hit(e[0], e[1], e[2], FIELD_ACCEPT, (0, -1))

    def _publish(self, frame, gba, st, kind, h, hits, t_obs, t_cap, t_cls, note=""):
        """認識1回分をデバッグ表示へ送り、未知・低一致の画面をデータセットに渡す。
        ここでは新しく認識しない（observe で求めた値・実際に使った範囲だけを送る）。失敗しても進行は止めない"""
        try:
            t_end = time.perf_counter()
            scores = dict(getattr(st, "scores", {}) or {})
            th = dict(getattr(self.cls, "THRESH", {}))
            dets = []
            for name, parts in getattr(self.cls, "t", {}).items():
                sc = scores.get(name)
                thr = th.get(name)
                stt = "ok" if (sc is not None and thr is not None and sc >= thr) else "fail"
                for i, (rect, _img, _m) in enumerate(parts):
                    dets.append(det(f"screen:{name}", rect, "gba", sc, thr, "TM_CCOEFF_NORMED(mask)", stt,
                                    part=i, group="screen"))
            loc = None
            if hits or h is not None:
                ranked = [{"map": x.map_id, "x": x.x, "y": x.y, "score": round(float(x.score), 4),
                           "offset": list(x.offset)} for x in hits[:5]]
                best = float(h.score) if h is not None else None
                second = next((float(x.score) for x in hits[1:2]), None)
                loc = {"chosen": ({"map": h.map_id, "x": h.x, "y": h.y, "score": round(float(h.score), 4)} if h else None),
                       "candidates": ranked, "threshold": FIELD_ACCEPT, "low_accept": LOW_ACCEPT,
                       "margin": (round(ranked[0]["score"] - second, 4) if ranked and second is not None else None),
                       "algorithm": "TM_CCOEFF_NORMED", "ok": kind == "field"}
                dets.append(det("player_tile", (112, 72, 128, 88), "gba", best, FIELD_ACCEPT, "localize.PLAYER_PX",
                                "ok" if kind == "field" else "fail", group="field"))
            from recognition.ocr import BOXES
            box = {"dialog": "dialog", "yesno": "dialog", "battle": "battle", "battle_menu": "battle_menu"}.get(kind)
            if box:
                xa, xb = BOXES[box]["x"]
                for ya, yb in BOXES[box]["lines"]:
                    dets.append(det("ocr_line", (xa, ya, xb, yb), "gba", None, self.text.min_score, "ocr.read_box",
                                    "info", group="ocr"))
            if kind in ("battle_menu", "battle"):
                from recognition.battle import HP_BAR, OPP_HP_BAR, NAME_BOX, REGION
                dets.append(det("my_hp_bar", HP_BAR, "gba", self.last_hp, None, "battle.hp_fraction", "info",
                                group="battle", value=self.last_hp))
                dets.append(det("opp_hp_bar", OPP_HP_BAR, "gba", None, None, "battle.opp_hp_fraction", "info", group="battle"))
                dets.append(det("opp_name_gender", NAME_BOX, "gba", None, None, "battle.wild_gender", "info", group="battle"))
                dets.append(det("opp_sprite", REGION, "gba", None, None, "battle.MonRecognizer", "info", group="battle"))
            ctx = self._ctx
            # 表示用に、主人公の向きを絵でも読む（入力から決めた self.facing の確かめ。進行には使わない）。5 回/秒まで
            now_ = time.monotonic()
            if kind == "field" and not self.dry_run and now_ - getattr(self, "_facing_t", 0.0) >= 0.2:
                self._facing_t = now_
                try:
                    from recognition.facing import read_facing
                    self._facing_img = read_facing(gba)
                except Exception:
                    self._facing_img = None
            elif kind != "field":
                self._facing_img = None
            self.tm.frame(frame, gba, screen=kind, screen_scores=scores, screen_thresholds=th, detections=dets,
                          localization=loc, pos=self.pos, facing=self.facing, note=note,
                          facing_img=getattr(self, "_facing_img", None),
                          frame_age_ms=getattr(self.src, "last_age_ms", None),
                          in_battle=getattr(ctx, "in_battle", None), active=getattr(ctx, "active", None),
                          wild=getattr(ctx, "mon", None),
                          party_live={"member_hp": self.member_hp, "member_hp_exact": self.member_hp_exact,
                                      "last_hp": self.last_hp, "pp": self.pp,
                                      "healing": self.healing, "status_bad": self.status_bad,
                                      "conds": getattr(self, "conds", {}), "opp_conds": getattr(self, "opp_conds", []),
                                      "stages": self._stages()},
                          text=(self.text.recent(3) if self.text.history else []),
                          timing_ms={"capture": round((t_cap - t_obs) * 1000, 1), "classify": round((t_cls - t_cap) * 1000, 1),
                                     "localize": round((t_end - t_cls) * 1000, 1), "total": round((t_end - t_obs) * 1000, 1)})
            if self.dataset is not None:
                reason = None
                in_b = getattr(ctx, "in_battle", None)
                if kind == "unknown":
                    reason = "unknown_in_battle" if in_b else "unknown"
                elif kind == "field" and h is not None and h.score < FIELD_ACCEPT + 0.05:
                    reason = "low_localize"
                elif scores and any(thr - 0.1 <= scores.get(n, 0) < thr for n, thr in th.items()):
                    reason = "near_threshold"
                if reason:
                    saved = self.dataset.offer(gba, reason, frame=frame,
                                               meta={"screen": kind, "scores": scores, "loc": loc, "in_battle": in_b,
                                                     "text": self.text.recent(2) if self.text.history else []})
                    if saved is not None and h is not None and reason in ("low_localize", "unknown", "unknown_in_battle"):
                        self._record_mismatch(gba, h, saved, reason)
        except Exception as e:
            if not getattr(self, "_pub_err", False):
                self._pub_err = True
                self._log_fn(f"  デバッグ表示への送信で例外（以後は表示しない）: {e!r}")

    def _record_hp_seen(self, species, cur, mx):
        """戦闘画面の数字で読めた HP を手持ちの記録に残す（最大HP はそのレベルの実数値。個体値を絞るのに使う）"""
        if self.dry_run:
            return
        party = load_party()
        for p_ in self._members(party, species):
            new = {"cur": cur, "max": mx, "level": p_.get("level"), "t": time.strftime("%Y-%m-%d %H:%M:%S")}
            old = p_.get("hp_seen") or {}
            if (old.get("cur"), old.get("max"), old.get("level")) != (cur, mx, new["level"]):
                p_["hp_seen"] = new
                save_party(party)
            return

    def _record_mismatch(self, gba, h, saved, reason):
        """位置の不一致を記録する: 画面・地形画像・差の画像（data/dataset/... _diff.png）と、
        マスごとの相関から推した原因を logs/mismatch.jsonl に1行で残し、ログにも出す（2026-12-06 ユーザーの指示）"""
        try:
            m = self.w.maps.get(h.map_id)
            ex = self.loc.explain(gba, h.map_id, h.x, h.y, map_size=(m.width, m.height) if m is not None else None)
            if ex is None:
                return
            crop = self.loc.crop_at(h.map_id, h.x, h.y, gba=gba)
            cv2.imwrite(str(saved) + "_diff.png", self.loc.diff_image(gba, crop))
            ex.pop("_tiles", None)
            rec = {"t": time.strftime("%Y-%m-%d %H:%M:%S"), "reason": reason, "file": str(saved), "pos": self.pos, **ex}
            LOGS_DIR.mkdir(exist_ok=True)
            with open(LOGS_DIR / "mismatch.jsonl", "a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")
            self._log_fn(f"  位置の不一致を記録: {h.map_id} ({h.x},{h.y}) 一致 {ex['score']} 合わないマス {ex['bad_tiles']} → "
                         + " / ".join(ex["causes"]))
        except Exception as e:
            self._log_fn(f"  位置の不一致の記録で例外: {e!r}")

    def _low_accept_ok(self, h, hits, expect, prior=()):
        """一致度の低い最良の候補 h を採ってよいか: 直前の位置か行き先と同じマップで LOW_NEAR マス以内、
        かつ別のマップの最良の候補より LOW_MARGIN 以上高い。
        マップの名前だけ（--where）では採らない（森の中など、似た別のマスを採ってしまう）。始めは --start で座標を与える"""
        near = False
        for e in (expect, self.pos):
            if e and e[0] == h.map_id and abs(e[1] - h.x) + abs(e[2] - h.y) <= LOW_NEAR:
                near = True
            elif e and e[0] == h.map_id and h.map_id in FOG_MAPS:
                # 霧のマップは一致度がいつも低く（0.55〜0.7）、低い一致度で採った位置がずれていることがある。同じマップなら距離は問わない
                # （2026-12-09 実機 タワー 4F: 記録は (17,9)、戦闘のあと画面では (10,13) 0.58 で、近くないとして止まった）
                near = True
        if not near:
            return False
        # つながったマップ（歩いて入れる）は LOW_MARGIN、つながっていないマップ（ワープしないと行けない。
        # 例: トキワの森に対する 3のしま きのみのもり 0.45）は LOW_MARGIN_FAR の差があればよい
        near_maps = set(self._prior(prior))
        # 同じ形の別の階（ポケモンタワーの各階・サントアンヌ号の部屋）は、同じ座標でほぼ同じ一致度になる。
        # 直前の位置か行き先のマップなら、そうした候補は比べない（2026-12-09 実機: 霧のタワー 3F 0.68 に 4F 0.59 が並び止まった）
        same_look = lambda x: (x.x, x.y) == (h.x, h.y)
        if any(x.map_id != h.map_id and same_look(x) and x.score > h.score for x in hits):
            return False        # 同じ形の別の階の方がよく合う（階段の近く）。予想した階を採ると、違う階にいると思い込む
        adj = max((x.score for x in hits if x.map_id != h.map_id and x.map_id in near_maps and not same_look(x)), default=0.0)
        far = max((x.score for x in hits if x.map_id != h.map_id and x.map_id not in near_maps and not same_look(x)), default=0.0)
        return h.score - adj >= LOW_MARGIN and h.score - far >= LOW_MARGIN_FAR

    def _blind_move_index(self):
        """相手が分からないときの技: 場のポケモンの技のうち PP が残っていて威力の高いもの（ノーマルより他のタイプを優先）"""
        try:
            from battle import data as _bd
            party = load_party()
            me = next((p_ for p_ in party if self._field_lead() and uid_of(p_) == self._field_lead()), party[0] if party else None)
            if not me:
                return 0
            pp = self.pp.get(uid_of(me)) or []
            moves_ = _bd.moves()
            best, bi = None, 0
            for i, mv in enumerate(me.get("moves") or []):
                if i < len(pp) and pp[i] is not None and pp[i] <= 0:
                    continue
                d_ = moves_.get(mv) or {}
                pw = int(d_.get("power") or 0)
                key = (pw > 0, d_.get("type") != "TYPE_NORMAL", pw)
                if best is None or key > best:
                    best, bi = key, i
            return bi
        except Exception:
            return 0

    def _safety_stop(self, v):
        """安全監視が止めた: 予約入力を取り消し、ボタンを離してから止まる"""
        self.log(f"  安全監視が止めた: {v.reason}")
        cancel = getattr(self.pad, "cancel", None)
        if cancel:
            try:
                cancel()
            except Exception as e:
                self.log(f"  入力の取り消しで例外: {e!r}")
        raise Stop(f"安全監視: {v.reason}")

    # 道路のゲートの建物（15ばんどうろ西・11ばんどうろ東・18ばんどうろ東は中が同じ）も同点になる（2026-12-08 仮想ゲーム）
    SAME_LOOK = ("_POKEMON_CENTER_1F", "_POKEMON_CENTER_2F", "_MART", "_ENTRANCE_1F", "_ENTRANCE_2F")

    def _disambiguate_same_look(self, gba, h, hits, prior=()):
        """ポケモンセンター・ショップの中はどの町も見た目が同じで、位置推定が同点になる。
        同点の候補のうち、いまの位置（分からなければ --where や先に調べるマップ）からマップのつながりで最も近いものを選ぶ。
        （実機で、トキワのポケモンセンターをタマムシのものと取り違え、トキワの森へ行く道が見つからずに止まった）"""
        suf = next((x for x in self.SAME_LOOK if h.map_id.endswith(x)), None)
        if suf is None:
            return h
        # 2026-12-08 仮想ゲーム: 同点を名前の順で決めていて、セキチクのセンターにいるのに行き先のグレン島のセンターと取り違えた。
        # また、いまの位置だけで決めると、15ばんどうろのゲートを（同じ近さの）18ばんどうろのゲートと取り違えた
        # いまの位置 → 先に調べるマップ（経路の次のマップ・--where）の順。同点はこの順で決める。
        # 最後に見た位置・ホームは、いまの位置が分からないときだけ使う
        refs = list(dict.fromkeys(m for m in ([self.pos[0]] if self.pos else []) + list(prior)
                                  + ([] if self.pos else [self.last_saved_map, self.home_map]) if m))
        if not refs:
            return h
        # マップのつながりで近い順に調べる（幅優先、6つ先まで）
        dist, frontier = {m: 0 for m in refs}, list(refs)
        for d in range(1, 7):
            nxt = []
            for m in frontier:
                for n in sorted(self.graph.get(m, ())):       # 毎回同じ順にする（集合の順は実行ごとに変わる）
                    if n not in dist:
                        dist[n] = d
                        nxt.append(n)
            frontier = nxt
        order = {m: i for i, m in enumerate(dist)}         # 幅優先で見つけた順（refs の順を引き継ぐ）
        cands = sorted((d, order[m], m) for m, d in dist.items() if m.endswith(suf) and m in self.loc.full)
        cands = [(d, m) for d, _, m in cands]
        for d, m in cands:
            sc = self.loc.score_at(gba, m, h.x, h.y)
            if sc >= h.score - 0.01:
                if m != h.map_id:
                    self.log(f"  見た目が同じ {h.map_id} と {m} を区別: 近い方の {m} とする（つながりで {d} 先）")
                return type(h)(m, h.x, h.y, sc, h.offset)
        return h

    def press(self, button, ms=80, release_ms=120):
        try:
            self.pad.press(button, ms=ms, release_ms=release_ms)
        except Stop:
            raise
        except Exception as e:
            if self.dry_run:
                import traceback
                self.log(traceback.format_exc())
            self._safety_stop(self.safety.on_pad_error(e))
        self.trace.append(button if ms == 80 else f"{button}:{ms}")
        try:
            self.tm.input(button, ms)
        except Exception:
            pass
        self.sleep(self.settle)

    def handle_ui(self, kind, st, ctx: Ctx):
        """会話・はい/いいえ・戦闘を1回分すすめる"""
        if kind != "yesno":
            ctx.yn_last = None          # はい/いいえ の枠が閉じた（次の枠は新しい問い）
        if kind != "black":
            # 暗転（ドアを出入りしたときの画面の切り替え）は会話・イベントに数えない。数えると、踏むと起きる
            # イベントへ向かう途中でドアを出ただけで「イベントが起きた」とみなし、手前で手順を終えていた（2026-12-08）
            ctx.ui += 1
        if ctx.in_battle and kind in ("dialog", "battle", "yesno"):
            self._read_stable(kind, ctx)      # 文を読み終えてから送る（送るのが早いと文を読めない）
        if kind == "dialog":
            if not ctx.in_battle and not self._text_ready():
                return          # 画面が変わった（はい/いいえ など）。次の観測で、その画面として扱う
            if ctx.in_battle and self._hold_for_question(ctx, kind):
                return
            self.press(self._battle_key(ctx) if ctx.in_battle else "B")
        elif kind == "yesno":
            ctx.q_wait = 0
            ctx.moves_full = False
            q_last, ctx.last_q = ctx.last_q, None
            q_now = self._question_now(ctx)
            yl = getattr(ctx, "yn_last", None)
            cur0 = getattr(st, "cursor", None)
            if yl and yl[0] == "forget_q" and yl[2] and cur0 == "yes":
                # 「わすれさせますか」に はい と答えたあとは忘れる技の一覧が開く。ここで A を押し直すと一覧の先頭の技を
                # 忘れてしまうので、押さずに一覧が開くのを待つ
                ctx.last_q = q_last
                time.sleep(0.3)
                return
            if yl and cur0 == ("yes" if yl[2] else "no"):
                # 答えを押したのに、同じ問いの枠が同じ文・答えたカーソルのまま残っている（A が効かなかった）。
                # 問いを考え直さず、同じ答えをもう一度押す（2026-12-10 実機: バリヤードの ひかりのかべ で、
                # 「あきらめますか」に はい が効かず、次の観測で いいえ を押して最初からの繰り返しになった）
                # 戦闘では次の問いの枠が文より先に出て、文を出している間の A は文を送るだけになる（2026-12-10 実機 リフレクター）。
                # 枠が閉じないまま答えたカーソルの位置なら、同じ枠とみなす
                self.log(f"  はい/いいえ の枠が答えたあとも閉じず、カーソルは答えた位置のまま（文 {q_now}）。同じ答え（{'はい' if yl[2] else 'いいえ'}）をもう一度押す")
                ctx.last_q = q_last
                time.sleep(0.3)
                self.press("A")
                return
            if q_now is None and ctx.learning and ctx.in_battle and getattr(ctx, "yn_unread", 0) < 10:
                # 技の問いの文を出している途中で読めない。文が出そろうまで待つ（答えを押さない）
                ctx.yn_unread = getattr(ctx, "yn_unread", 0) + 1
                ctx.last_q = q_last
                time.sleep(0.3)
                return
            ctx.yn_unread = 0
            q = q_now or q_last
            if q_now and q_last and q_now != q_last:
                # 2026-12-06: 「あきらめますか」の文が確定する前に はい/いいえ が出て、1つ前の「わすれさせますか」の答え（いいえ）を
                # 押し、問いが最初からやり直しになり続けた。いま画面に出ている問いの文に従う
                self.log(f"  はい/いいえ の問いは、画面の文では {q_now}（直前に確定した文では {q_last}）。画面の文に従う")
            if q is None and q_last is None and ctx.learning:
                raise Stop("技を覚える・忘れるかの はい/いいえ だが、問いの文が読めない。答えを間違えないよう止まる")
            if q == "nickname_q":
                # 文で「ニックネームを つけますか?」と確かめた → いいえ（ニックネームは付けない方針）
                if ctx.answers and ctx.answers[0] is False:
                    ctx.answers.pop(0)
                ctx.answers.insert(0, False)
            elif q in ("forget_q", "giveup_q", "want_learn"):
                mv = ctx.learning
                if mv is None:
                    # 「あたらしく」までの表示途中の文で want_learn を受け取り、技の名前が入らないことがある
                    # （2026-12-09 実機: バタフリーの かぜおこし で止まった）。最近の文から読み直す
                    from recognition.text_events import parse as _te_parse
                    for t_ in reversed(self.text.recent(8)):
                        hit = next((e_ for e_ in _te_parse(t_) if e_.get("type") == "want_learn" and e_.get("move")), None)
                        if hit:
                            mv = ctx.learning = hit["move"]
                            if hit.get("species") and not getattr(self, "_last_leveled", None):
                                self._last_leveled = self._resolve(hit["species"], ctx)
                            self.log(f"  覚えようとしている技を最近の文から読み直した: {mv}")
                            break
                if mv is None:
                    # 起動し直した直後で最近の文が無い。問いの文「きりさくの かわりに ほかの わざを わすれさせますか?」
                    # 「きりさくを おぼえるのを あきらめますか?」から技の名前を読む（2026-12-09 実機 アジト）
                    import re as _re
                    from recognition import names as _names
                    qt = (getattr(self, "_q_text", "") or "").replace("\n", " ")
                    mm = _re.search(r"(\S+?)の\s*かわりに", qt) or _re.search(r"(\S+?)を\s*おぼえるのを", qt)
                    if mm:
                        mv = _names.move_id(mm.group(1))
                        if mv:
                            ctx.learning = mv
                            self.log(f"  覚えようとしている技を問いの文から読んだ: {mv}")
                if q != "want_learn" and mv and mv in getattr(self, "decline_moves", set()):
                    # 覚えないと決めた技（--decline-move）: 「わすれさせますか?」→ いいえ、「あきらめますか?」→ はい
                    ans = (q == "giveup_q")
                    self.log(f"  {mv} は覚えない（--decline-move）: 「{'あきらめますか' if ans else 'わすれさせますか'}」に"
                             f" {'はい' if ans else 'いいえ'}")
                    ctx.answers.insert(0, ans)
                elif q != "want_learn" and mv:
                    # どの技を忘れるか（覚えないか）を、この先の強い相手への効き目で決める（battle/moveplan.py。
                    # 2026-12-09 ユーザー「どの技を覚えさせておくのが1番ストーリー攻略に使えるかを考慮して育成して」。ひでん技は忘れない）
                    from battle.moveplan import choose_forget_plan, upcoming, score
                    lu = getattr(self, "_last_leveled", None)
                    if lu is None:
                        # 起動し直した直後などで、レベルが上がったポケモンを見ていない。「〜は あたらしく 〜を おぼえたい」から読む。
                        # 文が無ければ、手持ちでその技をいまのレベルで覚えるポケモンが 1 匹だけならそれにする
                        from recognition.text_events import parse as _te_parse
                        for t_ in reversed(self.text.recent(8)):
                            hit = next((e_ for e_ in _te_parse(t_) if e_.get("type") == "want_learn" and e_.get("species")), None)
                            if hit:
                                lu = self._last_leveled = self._resolve(hit["species"], ctx)
                                self.log(f"  技を覚えようとしているポケモンを最近の文から読んだ: {lu}")
                                break
                        if lu is None:
                            try:
                                from battle import data as _bd
                                ls_ = _bd.learnsets()
                                c_ = [p_ for p_ in load_party() if any(m_ == mv and abs(l_ - p_["level"]) <= 6
                                                                        for l_, m_ in ls_.get(p_["species"], []))]
                            except Exception:
                                c_ = []
                            if len(c_) == 1:
                                lu = self._last_leveled = uid_of(c_[0])
                                self.log(f"  技を覚えようとしているポケモンを手持ちから決めた: {lu}（{mv} をいまのレベルで覚えるのはこの 1 匹）")
                    mon = next((p_ for p_ in load_party() if uid_of(p_) == lu), None) if lu else None
                    if mon is None or len(mon.get("moves") or []) < 4:
                        raise Stop(f"技を覚える・忘れるかの問い（{mv}）。覚えるポケモンか、その技が記録から分からないので止まる（最近の文: "
                                   + " / ".join(self.text.recent(4)) + "）")
                    beaten = set(getattr(getattr(self, "_gs", None), "defeated_trainers", ()) or ()) | load_defeated_extra()
                    k = choose_forget_plan(mon, mv, defeated=beaten)
                    try:
                        tr_ = upcoming(beaten)
                        s0, _ = score(mon, mon["moves"], tr_)
                        s1 = None
                        if k is not None:
                            s1, _ = score(mon, mon["moves"][:k] + [mv] + mon["moves"][k + 1:], tr_)
                        self.log(f"  技の見積もり（この先の相手 {[t_.replace('TRAINER_', '') for t_ in tr_]}）: 今の技 {round(s0, 3)}"
                                 + (f" → {mon['moves'][k]} を {mv} に替えると {round(s1, 3)}" if s1 is not None else f"、{mv} を覚えても上がらない"))
                    except Exception as e_:
                        self.log(f"  技の見積もりの表示に失敗: {e_!r}")
                    if k is None:
                        ans = (q == "giveup_q")
                        # 覚えない技の問いは「わすれさせますか?」→ いいえ、「あきらめますか?」→ はい の順に必ず続く。
                        # 2 つ目の問いの画面の文が前の問いのまま読めて いいえ を押し、最初からの繰り返しになった
                        # （2026-12-09 実機 アジト: リザードンの きりさく で 5 回以上回った）。同じ技の 2 つ目の問いは はい にする
                        dq = getattr(ctx, "decline_q", None)
                        if dq and dq[0] == mv and dq[1] == "forget_q" and q == "forget_q":
                            ya = getattr(ctx, "yn_answered", None)
                            if ya and ya[0] == getattr(self, "_q_text", None) and time.monotonic() - ya[1] < 4.0:
                                # いいえ と答えた「わすれさせますか」の文がまだ出ている。次の「あきらめますか」の文が出るまで待つ
                                # （2026-12-10 実機: 文が替わる前に はい を押して文を送るだけになり、出てきた「あきらめますか」に
                                # 次の観測で いいえ を押して、アンコールの問いを繰り返した）
                                ctx.last_q = q_last
                                time.sleep(0.3)
                                return
                            self.log("  同じ技の 2 つ目の問い（あきらめますか）とみなす（画面の文は前の問いのまま）")
                            ans = True
                        ctx.decline_q = (mv, "giveup_q" if ans else "forget_q")
                        self.log(f"  {mon['species']} は {mv} を覚えない（今の技 {mon['moves']} の方がよい）: "
                                 f"{'あきらめますか' if ans else 'わすれさせますか'} に {'はい' if ans else 'いいえ'}")
                        ctx.answers.insert(0, ans)
                    elif q == "forget_q":
                        self.log(f"  {mon['species']} は {mon['moves'][k]}（{k + 1} 番目）を忘れて {mv} を覚える")
                        ctx.answers.insert(0, True)
                        ctx.forget_slot, ctx.forget_wait = k, 0
                    else:
                        ctx.answers.insert(0, False)       # あきらめない → もう一度「わすれさせますか?」
                else:
                    raise Stop(f"技を覚える・忘れるかの問い（{mv or '技が読めない'}）。どの技を忘れるかは判断が要るので止まる（最近の文: "
                               + " / ".join(self.text.recent(4)) + "）")
            if ctx.in_battle and not ctx.answers and q is None and any(
                    "てんそう" in t_ or "パソコンの ボックス" in t_ for t_ in self.text.recent(2)):
                # 手持ちが 6 匹のときの捕獲: ニックネームの はい/いいえ の枠が残ったまま「ボックス“ボックス1”に てんそう された!」
                # の文が出る（2026-12-08 おつきみやま）。B（いいえ・文を送る）で進める。A だと はい（名前の入力）になりうる
                self.log("  ボックスへ送った文の上に はい/いいえ の枠が残っている。B で送る")
                self.press("B")
                return
            if ctx.in_battle == "wild" and not self.static_catch and any(
                    "つかいますか" in t_ for t_ in self.text.recent(3)):
                # 場のポケモンが倒れた:「つぎの ポケモンを つかいますか?」に はい（いいえ は逃げる。まきつく などで
                # 逃げられないと手持ち画面が開く）。次のポケモンを選んで出す
                cur = getattr(st, "cursor", None)
                if cur != "yes":
                    self.press("UP")
                self.press("A")
                self._send_out(ctx)
                return
            if ctx.in_battle and not ctx.answers:
                raise Stop("戦闘中に手順に無い はい/いいえ。判断が要るので止まる（最近の文: "
                           + " / ".join(self.text.recent(4)) + "）")
            want = ctx.answers.pop(0) if ctx.answers else True
            if not ctx.answers and want is True:
                ctx.log.append({"note": "手順に無い はい/いいえ。はい と答えた"})
            cur = getattr(st, "cursor", None)
            if want and cur != "yes":
                self.press("UP")
            if not want and cur != "no":
                self.press("DOWN")
            self.press("A")
            ctx.yn_last = (q_now, getattr(self, "_q_text", None), want) if q_now else None
            ctx.yn_answered = (getattr(self, "_q_text", None), time.monotonic())
            ctx.log.append({"answer": "はい" if want else "いいえ"})
            if q in ("forget_q", "giveup_q", "want_learn") or ctx.learning:
                # 技の問いの答えは必ずログに残す（2026-12-09 実機: おいうち の問いで いいえ を繰り返し、どこで答えたか追えなかった）
                self.log(f"  はい/いいえ（問い {q}・画面の文 {q_now}・直前の文 {q_last}・技 {ctx.learning}・戦闘 {ctx.in_battle}）"
                         f"→ {'はい' if want else 'いいえ'}（カーソル {cur}）")
        elif kind == "battle_menu":
            fld = double_field(self.last_gba) if ctx.in_battle else None
            if fld or ctx.double:
                # ダブルバトル（2 対 2）。野生のダブルは無いので、野生とみなしていたらトレーナー戦に直す
                if ctx.in_battle == "wild":
                    self.log("  ダブルバトルの画面。野生ではなくトレーナー戦として戦う")
                    ctx.in_battle = "trainer"
                    ctx.mon, ctx.catching, ctx.avoid, ctx.fled, ctx.training = None, False, False, False, False
                    self.text.encounter_id = None
                if fld is None:
                    ctx.d_wait += 1
                    if ctx.d_wait > 25:
                        raise Stop("ダブルバトルの場（HP の枠）を読めない。止まる")
                    self.sleep(0.2)
                    return
                dbl.menu(self, ctx, fld)
                return
            self._move_turn_end(ctx)
            hp = hp_fraction(self.last_gba)
            party_ = load_party()
            act = ctx.active or (uid_of(party_[0]) if party_ else None)
            hd = battle_hp(self.last_gba)
            # HP の数字（日本語版だけ出る「38/ 40」）。バーと大きく食い違うときは読み違いとみなして使わない
            mx_known = (self.member_hp_exact.get(act) or (None, None))[1] if act else None
            if hd and (hp is None or abs(hd[0] / hd[1] - hp) <= 0.2 or (mx_known and abs(hd[1] - mx_known) <= 3 and 0 <= hd[0] <= hd[1])):
                # 最大 HP が前に読んだ値とほぼ同じなら、数字の方を信じる（地面の色でバーを 0% と読み違えた。2026-12-09 実機
                # ディグダのあな: 96/96 なのに HP 0% とみなし、逃げられない相手から逃げようとし続けた）
                hp = hd[0] / hd[1]
                if act:
                    self.member_hp_exact[act] = (hd[0], hd[1])
                    self._record_hp_seen(act, hd[0], hd[1])
            if hp is not None:
                self.last_hp = hp
                if act:
                    self.member_hp[act] = hp
            if ctx.in_battle:
                ctx.seen.add(ctx.active or self._field_lead())
            if ctx.in_battle == "trainer":
                self._check_trainer_mon(ctx)
            if ctx.in_battle == "wild" and ctx.mon is None:
                ctx.mon = self.check_wild(ctx)
                ctx.wild_decided = False          # 新しい相手: 下で方針を決める
                if ctx.mon.get("level_mismatch") and not self.dry_run:
                    # 野生の出現表と大きく違うレベルがはっきり読めた: 手順の途中で視線に入ったトレーナー戦を野生と決めた
                    # （2026-12-08 実機 3ばんどうろ: オニスズメ Lv14、野生は Lv6〜8。戦闘の途中から始めたときも同じ）
                    self.log(f"  {ctx.mon['species']} Lv{ctx.mon['level_mismatch']} は、このマップの野生のレベルと大きく違う。"
                             "トレーナー戦として戦う（捕まえない・逃げない）")
                    ctx.in_battle = "trainer"
                    ctx.trainer_mon = {"species": ctx.mon["species"], "name": None}
                    if ctx.mon["species"] not in ctx.trainer_seen:
                        ctx.trainer_seen.append(ctx.mon["species"])
                    ctx.mon, ctx.catching, ctx.avoid, ctx.fled, ctx.training = None, False, False, False, False
                    self.text.encounter_id = None
            if ctx.in_battle == "wild" and ctx.mon is not None and ctx.wild_decided is False:
                ctx.wild_decided = True
                pol = self.wild_policy(ctx.mon["species"], ctx.mon) if self.wild_policy else "fight"
                if (self.pos or ("",))[0].startswith("MAP_SAFARI_ZONE"):
                    pol = "run"        # サファリの戦闘はコマンドが違う（ボール・エサ・いし・にげる）。にげる は同じ右下で、必ず逃げられる
                    self.log(f"  サファリゾーンの {ctx.mon['species']}。サファリの戦闘は扱わないので逃げる")
                if (self.pos or ("",))[0] == "MAP_POKEMON_TOWER_6F" and ctx.mon["species"] == "SPECIES_MAROWAK":
                    # ゆうれいの ガラガラ（シルフスコープで正体が見える）。ボールは よけられて捕まえられず、逃げられない。
                    # 倒すとフジろうじんの所へ進める（PokemonTower_6F_EventScript_MarowakGhost）
                    pol = "fight"
                    ctx.catch_target = False
                    self.log("  ゆうれいの ガラガラ。捕まえられない（ボールをよける）ので倒す")
                if self.static_catch:
                    pol = "catch"
                    self.log(f"  固定シンボルの {ctx.mon['species']}。逃げる・倒すと二度と会えないので捕まえる（逃げない）")
                if pol == "catch" and hp is not None and hp < self.catch_hp:
                    pol = "run"
                    self.log(f"  捕まえる対象だが HP {hp:.0%}。失敗したら倒れるおそれがあるので逃げる")
                if pol == "catch":
                    if not self.auto_catch:
                        raise Stop(f"捕まえる対象の {ctx.mon['species']} が出た。戦闘コマンドの画面で止まる")
                    ctx.catching = True
                    ctx.catch_target = True
                    if ((getattr(self, "ace_want", None) or {}).get(ctx.mon["species"]) or {}).get("now"):
                        # 1 ターン目に逃げる相手（ケーシィのテレポート）。弱らせずにすぐボール
                        ctx.ball_only = True
                        self.log(f"  {ctx.mon['species']} はすぐ逃げるので、弱らせずにボールを投げる")
                if pol == "run":
                    ctx.avoid = True
                    self.log(f"  {ctx.mon['species']} は目的と違う相手なので逃げる")
                act = ctx.active or self._field_lead()
                main = self._main()
                if pol == "fight" and main and act != main:
                    # 先頭の育てる途中のポケモン（キャタピー）から、主に戦うポケモンへ入れ替える。
                    # 入れ替えは相手の行動より先なので、キャタピーは攻撃を受けない。両方が場に出たので経験値は分け合う
                    why_ = ("均等なレベル上げ。先頭の育てるポケモンと経験値を分けるため入れ替える" if self.balancing
                            else "努力値の相手。経験値を分けるため先頭から入れ替える")
                    if self._switch_to(ctx, main, why=why_):
                        return
                    pol = "run"
                    ctx.avoid = True
                    self.log(f"  {main} に入れ替えられない（HPが分からない・入れ替えた先で倒されうる）。逃げる")
                if pol == "train":
                    if act == main or species_of(act) not in self.trainees:
                        pol, ctx.avoid = "run", True
                        self.log(f"  育てるポケモンが場にいない（{act}）。逃げる")
                    else:
                        ctx.training = True
                        self.log(f"  {act} で {ctx.mon['species']} と戦って育てる")
            if ctx.in_battle == "wild" and ctx.catching and hp is not None and hp < self.catch_hp:
                # 捕まえる途中でHPが減った（入れ替えたキャタピーなど）。技で攻撃すると目的の相手を倒しうる。
                # 主力（HP が半分以上）が控えにいれば入れ替えて、弱らせずにボールだけ投げる（2026-12-09 実機 タワー:
                # ゴーストを弱らせるズバットが削られて逃げ、逃げられずにズバットが倒れた）。いなければ逃げる
                main = self._main()
                if (not ctx.ball_only and main and main != ctx.active and (self.member_hp.get(main) or 0) >= 0.5
                        and self._switch_to(ctx, main, why=f"捕まえる途中で HP {hp:.0%}。ボールだけ投げる")):
                    ctx.ball_only = True
                    return
                if not ctx.ball_only:
                    self.log(f"  捕まえる途中で HP {hp:.0%}。逃げる")
                    ctx.catching, ctx.avoid = False, True
            if ctx.in_battle == "wild" and ctx.catching:
                v = self._stay_ok(ctx, hp)
                if not v.ok:
                    self.log(f"  安全監視: {v.reason}。捕獲をやめて逃げる")
                    ctx.catching, ctx.avoid = False, True
            if ctx.in_battle == "wild" and ctx.catching and self.balls is not None and self.balls <= (1 if self.static_catch else self.ball_floor):
                # 捕まえる途中でボールが予備の数まで減った（色違い用に残す）。投げずに逃げる
                self.log(f"  ボールの残り {self.balls}（予備 {self.ball_floor} 個は残す）。捕獲をやめて逃げる")
                ctx.catching, ctx.avoid = False, True
            if ctx.in_battle == "wild" and ctx.catching:
                if not ctx.ball_only and self._weaken(ctx):
                    return
                if ctx.ball_only and ctx.mon and self._sleep_first(ctx, ctx.mon.get("level") or 1):
                    return             # すぐ逃げる相手: 投げる前に 1 度だけ眠らせる
                self.throw_ball(ctx)
                return
            if ctx.in_battle == "wild" and ctx.training and not ctx.avoid and ctx.train_turns >= self.max_train_turns:
                self.log(f"  育てる戦いが {ctx.train_turns} ターン続いた（上限 {self.max_train_turns}）。逃げる")
                ctx.training, ctx.avoid = False, True
            if ctx.in_battle == "wild" and ctx.training and not ctx.avoid:
                ctx.train_turns += 1
                v = self._stay_ok(ctx, hp)
                if not v.ok:
                    self.log(f"  安全監視: {v.reason}。育てるのをやめて逃げる")
                    ctx.training, ctx.avoid = False, True
            if ctx.in_battle == "wild" and not ctx.avoid and not ctx.catching and not getattr(self, "static_catch", None):
                bad = self._hindered(ctx)
                if bad:
                    # 混乱・命中が大きく下がった: 野生戦は続けても得が無いので逃げる（2026-12-09 ユーザー「混乱までしてるのに交換しない」）
                    self.log(f"  {bad}。野生戦から逃げる")
                    ctx.training, ctx.avoid = False, True
            low = hp is not None and hp < self.run_hp
            if ctx.in_battle == "wild" and (low or ctx.avoid) and self.static_catch:
                raise Stop(f"固定シンボル（{ctx.mon['species'] if ctx.mon else '?'}）の戦闘で逃げる場面になった"
                           f"（HP {hp if hp is None else f'{hp:.0%}'}、ボール残り {self.balls}）。逃げると二度と会えないので、"
                           "戦闘コマンドの画面で止まる")
            trapped = ctx.in_battle == "wild" and (low or ctx.avoid) and any(
                "にげることが できない" in t_ or "にげられない" in t_.replace("  ", " ") for t_ in self.text.recent(2))
            # 「やせいの ディグダの ありじごくで にげられない!」（特性 ありじごく・かげふみ）も同じ（2026-12-09 実機 ディグダのあな）
            if trapped and ctx.catch_target and ctx.mon and self.balls is not None and self.balls > self.ball_floor:
                # 捕まえたい相手（まだ図鑑に無いイワーク）に しめつける で逃げられなくなった。強い技で倒すと二度と会えない
                # （2026-12-09 実機 イワヤマトンネル: かえんほうしゃでイワークを倒した）。このターン受けても倒れないなら
                # ボールを投げる。倒れうるなら、倒さない弱い技で削る
                v = self._stay_ok(ctx, hp)
                if v.ok:
                    self.log(f"  逃げられない状態（HP {hp if hp is None else format(hp, '.0%')}）。捕まえたい相手なのでボールを投げる")
                    ctx.catching, ctx.avoid = True, False
                    self.throw_ball(ctx)
                    return
                if self._weaken(ctx):
                    self.log("  逃げられない状態。捕まえたい相手なので、倒さない技で戦う")
                    return
            if trapped:
                # まきつく・しめつける などで逃げられない（入れ替えもできない）。にげる を押してもターンが進まず
                # 同じ画面に戻るだけなので、このターンは技で戦う（2026-12-09 実機 4ばんどうろ: アーボで止まった）
                self.log(f"  逃げられない状態（{'HP ' + format(hp, '.0%') if hp is not None else 'HP 不明'}）。このターンは技で戦う")
            if ctx.in_battle == "wild" and (low or ctx.avoid) and not trapped:
                if low:
                    self.log(f"  HP {hp:.0%}。野生戦から逃げる")
                ctx.fled = True
                self.press("UP")
                self.press("LEFT")
                self.press("RIGHT")
                self.press("DOWN")
                self.press("A")     # にげる（2x2 の右下）
                self.press("UP")
                self.press("LEFT")  # 次のターンのためにカーソルを「たたかう」へ戻す（逃げられなかったとき）
                return
            if ctx.in_battle == "wild":
                v = self.safety.approve_attack(ctx.mon)
                if not v.ok:
                    self._safety_stop(v)
            if ctx.in_battle == "trainer" and getattr(self, "allow_switch", True) and self._tactical_switch(ctx, hp):
                return
            self.press("UP")
            self.press("LEFT")  # カーソルを「たたかう」（2x2 の左上）に戻す（歩く予約入力の残りで動いていても安全に）
            self.press("A")     # たたかう
            idx, mv, est = 0, None, {}
            opp = self._opp_info(ctx)
            if not opp:
                # 相手が分からない: 1 番目の技（ひっかく）に決め打ちせず、威力の高い技を出す（ゴーストに ノーマル技は効かない。
                # 2026-12-09 実機 タワー 6F でリザードンが倒れた）
                idx = self._blind_move_index()
                self.log(f"  相手が分からないので、威力の高い技（{idx + 1} 番目）を出す")
            if opp:
                party = load_party()
                lead = next((i for i, p_ in enumerate(party) if ctx.active and uid_of(p_) == ctx.active), 0)
                table = []
                mid = self.pos[0] if self.pos else self.home_map
                me_u = uid_of(party[lead]) if party else None
                my_st, op_st = dict(self._stages().get("me", {})), dict(self._stages().get("opp", {}))
                my_status = _status_code(getattr(self, "conds", {}).get(me_u, []))
                op_status = _status_code(getattr(self, "opp_conds", []))
                idx, mv, est = pick_move(party, opp["species"], mid, lead=lead, opp_hp_frac=opp_hp_fraction(self.last_gba) or 1.0,
                                         pp=self.pp.get(me_u) if party else None, table=table,
                                         opp_level=opp.get("level"), opp_moves=opp.get("moves"), opp_ivs=opp.get("ivs"),
                                         my_stages=my_st, opp_stages=op_st, my_status=my_status, opp_status=op_status)
                first = first_strike(party, opp["species"], mid, lead=lead, opp_level=opp.get("level"), my_stages=my_st,
                                     opp_stages=op_st, my_status=my_status, opp_status=op_status) if party else None
                m_ = None
                if party and mv:
                    try:
                        m_ = matchup(party[lead], opp["species"], mid, my_hp_frac=hp if hp is not None else 1.0,
                                     opp_hp_frac=opp_hp_fraction(self.last_gba) or 1.0, pp=self.pp.get(me_u),
                                     opp_level=opp.get("level"), opp_moves=opp.get("moves"), opp_ivs=opp.get("ivs"),
                                     my_stages=my_st, opp_stages=op_st, my_status=my_status, opp_status=op_status,
                                     confused=self._confused(me_u))
                    except Exception as e_:
                        self.log(f"  撃ち合いの見積もりに失敗: {e_!r}")
                    if m_ and m_["move"] and m_["acts"] and m_["move"] != mv:
                        # 相手に倒されるまでに出せる回数のうちに倒す確率が高い技（命中の低い技で外して先に倒されないように）
                        self.log(f"  技を選び直す: {mv} → {m_['move']}（倒される前に出せる {m_['acts']} 回のうちに倒す確率 "
                                 f"{m_['est'].get('ko_deadline')}、命中 {m_['est'].get('acc')}）")
                        idx, mv, est = m_["idx"], m_["move"], m_["est"]
                try:
                    self.tm.battle(phase="move", opp=ctx.mon or opp, active=me_u,
                                   my_hp=hp, table=table, chosen=mv, chosen_est=est,
                                   policy=("train" if ctx.training else "catch" if ctx.catching else
                                           "trainer" if ctx.in_battle == "trainer" else "fight"),
                                   reason=("倒すまでの期待ターン数（命中・急所・乱数込み）が最小の技。差が"
                                           f"{TURN_TIE}ターン以内なら PP の残りが多い技"),
                                   flee="不要", catch=("捕獲中" if ctx.catching else "対象外"),
                                   turn=ctx.train_turns, first=first, stages=self._stages(),
                                   opp_level_src=opp.get("level_src"), opp_trainer=opp.get("trainer"),
                                   catch_prob=self._catch_prob(ctx, opp))
                except Exception:
                    pass
                if mv and ctx.in_battle == "wild" and not ctx.catching and m_ and (m_.get("opp_n") or 0) >= 4:
                    alt = self._spare_move(table, mv, est)
                    if alt:
                        self.log(f"  野生戦で危なくないので、命中の低い・PP の少ない {mv} は温存して {alt['move']} を使う"
                                 f"（倒すまで {est.get('turns')} → {alt['turns']} ターン、命中 {est.get('acc')} → {alt['acc']}）")
                        idx, mv = alt["idx"], alt["move"]
                        est = {k_: alt.get(k_) for k_ in ("min", "max", "acc", "ko", "ko2", "turns", "pp_left")}
                if mv:
                    left = self._use_pp(me_u, idx)
                    try:
                        conds_ = getattr(self, "conds", {}).get(me_u, [])
                        self._pp_pending = (me_u, idx, any(c in ("ねむり", "こおり") for c in conds_))
                        self.movelog.start(party[lead]["species"] if party else None, mv, battle=ctx.in_battle,
                                           level=party[lead].get("level") if party else None, opp=opp.get("species"),
                                           opp_level=opp.get("level"), opp_hp_before=opp_hp_fraction(self.last_gba),
                                           est={k_: est.get(k_) for k_ in ("min", "max", "acc", "ko", "turns")},
                                           asleep=self._pp_pending[2], map=mid)
                    except Exception as e_:
                        self.log(f"  技の記録に失敗: {e_!r}")
                    self.log(f"  技: {mv}（見積もり {est.get('min')}〜{est.get('max')}、倒すまで {est.get('turns')} ターン、"
                             f"1発で倒す確率 {est.get('ko')}、命中 {est.get('acc')}、"
                             + (f"倒されるまで {m_['opp_n']} ターン・勝つ確率 {m_['p_win']}、" if m_ else "")
                             + f"残りPP {left if left is not None else '?'}、"
                             f"相手 Lv{opp.get('level') or '?'}（{opp.get('level_src')}）、先手 {first or '?'}"
                             + (f"、段階 自分{my_st} 相手{op_st}" if my_st or op_st else "") + "）")
                elif ctx.in_battle == "trainer":
                    self.log(f"  {opp['species']} に効く技が無い（見積もり）。1番目の技を使う")
            for b in move_cursor_presses(idx):
                self.press(b)
            self.press("A")     # 技を出す
        elif kind == "battle":
            if self._hold_for_question(ctx, kind):
                return
            self.press(self._battle_key(ctx))
        elif kind == "black":
            self.sleep(0.2)
        elif ctx.forget_slot is not None:
            # 技の画面（つよさをみる の技のページ。カーソルは 1 番目）: 画面が落ち着くのを待ってから、忘れる技へ下げて A。
            # 相手を倒したあとのレベルアップでは戦闘が終わったとみなしている（in_battle が None）ので、戦闘中かどうかは見ない
            # （2026-12-09 ニドリーノの どくばり: 技の画面を判定できずに止まった）
            ctx.forget_wait += 1
            if ctx.forget_wait < 4:
                self.sleep(0.4)
                return
            k, ctx.forget_slot = ctx.forget_slot, None
            for _ in range(k):
                self.press("DOWN")
                self.sleep(0.25)
            self.press("A")
            self.sleep(1.0)
        elif ctx.in_battle:
            # 戦闘中・戦闘直後の判定できない画面（能力の上がり幅の表示、進化の画面など）を送る。
            # 進化の画面で B を押すと進化がキャンセルされる。evolve_ok なら A（キャタピーの進化など）
            if self._hold_for_question(ctx, kind):
                return
            self.press(self._battle_key(ctx))
        else:
            self.sleep(0.15)

    WILD_SPARE = 1.0     # 野生戦で温存のために許す、倒すまでの期待ターン数の増え

    def _spare_move(self, table, mv, est):
        """野生戦で、命中の低い技・PP の少ない技（メガトンキック: 命中 75・PP 5）の代わりに使う、確かな技。
        2026-12-09 ユーザー「メガトンキックとかは、威力が高いから決まれば相手を倒しやすいけど、命中が低くて決まらない
        パターンが多い気がする」。記録（ocr_stream）でも 30 回中 9 回外れていた。
        命中 0.9 以上・残り PP 8 以上で、倒すまでの期待ターン数の増えが WILD_SPARE 以内の技。無ければ None"""
        acc, left, t0 = est.get("acc") or 1.0, est.get("pp_left"), est.get("turns")
        if t0 is None or (acc >= 0.9 and (left is None or left >= 8)):
            return None
        alts = [r for r in (table or []) if r.get("move") and r.get("move") != mv and not r.get("skipped")
                and r.get("turns") is not None and (r.get("acc") or 0) >= 0.9 and (r.get("pp_left") or 0) >= 8
                and r["turns"] - t0 <= self.WILD_SPARE]
        return min(alts, key=lambda r: (r["turns"], -(r.get("pp_left") or 0))) if alts else None

    def _move_turn_end(self, ctx):
        """次のターンの技選び（または戦闘の終わり）で、前のターンの技の結果を記録する。
        眠り・こおりで技が出なかったときは PP を戻す（第3世代では技が出なければ PP は減らない）"""
        if getattr(self, "movelog", None) is None:
            return
        cur = self.movelog.cur
        pend, self._pp_pending = getattr(self, "_pp_pending", None), None
        try:
            self.movelog.turn_end(opp_hp_fraction(self.last_gba) if self.last_gba is not None else None)
        except Exception:
            return
        if cur is not None and pend and pend[2] and not cur.d.get("used"):
            uid, idx, _ = pend
            pp = self.pp.get(uid)
            if pp and idx < len(pp) and pp[idx] is not None:
                pp[idx] += 1
                self.log(f"  眠っていて技が出なかったので、PP を戻す（{cur.d.get('move')} 残り {pp[idx]}）")

    def _confused(self, uid):
        return "こんらん" in (getattr(self, "conds", {}).get(uid) or [])

    def _hindered(self, ctx):
        """場のポケモンが戦いにくい理由（混乱・命中が2段以上下がった）。無ければ None"""
        act = ctx.active or self._field_lead()
        why = []
        if act and self._confused(act):
            why.append(f"{act} が混乱している")
        acc = self._stages().get("me", {}).get("Accuracy", 0) - self._stages().get("opp", {}).get("Evasion", 0)
        if acc <= -2:
            why.append(f"命中が {acc:+d} 段")
        return "・".join(why) or None

    TACTIC_MAX = 3          # 1戦で形勢を見て入れ替える回数の上限（入れ替えのたびに1回殴られるので、行ったり来たりしない）
    TACTIC_MIN_WIN = 0.6    # 入れ替える先の、倒される前に倒す確率の下限
    TACTIC_GAIN = 0.25      # 入れ替える先が、いまのポケモンよりこれだけ勝ちやすいときだけ入れ替える
    TACTIC_LOSING = 0.7     # いまのポケモンの勝つ確率がこれ未満なら「形勢が悪い」（入れ替える先は TACTIC_MIN_WIN・TACTIC_GAIN を満たすときだけ）。
                            # 2026-12-09 カスミのスターミーに リザード 0.59・バタフリー 1.0。0.4 では入れ替えなかった

    def _tactical_switch(self, ctx, hp):
        """トレーナー戦で、場のポケモンが不利（倒される前に倒せない見込み）・混乱・命中低下なら、勝てる手持ちへ入れ替える。
        入れ替えたら True（このターンは入れ替えで終わる）。
        2026-12-09 ユーザー「能力変化と状態異常に弱すぎる。命中を下げられてるのに命中不安定な技を出して外してる、
        混乱までしてるのにポケモンを交換しない」。実機: ライバルのゼニガメ（からにこもる・みずでっぽう）にリザードが倒された"""
        if ctx.tactic_switches >= self.TACTIC_MAX:
            return False
        opp = self._opp_info(ctx)
        if not opp:
            return False
        order = self._battle_order(ctx)
        party = load_party()
        by = {uid_of(p_): p_ for p_ in party}
        act = ctx.active or (order[0] if order else None)
        if not order or act not in by or order[0] != act:
            return False
        mid = self.pos[0] if self.pos else self.home_map
        opp_hp = opp_hp_fraction(self.last_gba) or 1.0
        my_st, op_st = dict(self._stages().get("me", {})), dict(self._stages().get("opp", {}))
        common = dict(opp_hp_frac=opp_hp, opp_level=opp.get("level"), opp_moves=opp.get("moves"), opp_ivs=opp.get("ivs"),
                      opp_stages=op_st, opp_status=_status_code(getattr(self, "opp_conds", [])))
        try:
            cur = matchup(by[act], opp["species"], mid, my_hp_frac=hp if hp is not None else 1.0, pp=self.pp.get(act),
                          my_stages=my_st, my_status=_status_code(getattr(self, "conds", {}).get(act, [])), confused=self._confused(act),
                          **common)
        except Exception as e_:
            self.log(f"  撃ち合いの見積もりに失敗: {e_!r}")
            return False
        if not cur:
            return False
        reasons = []
        hind = self._hindered(ctx)
        if hind:
            reasons.append(hind)
        if cur["p_win"] < self.TACTIC_LOSING and opp_hp > 0.15:
            reasons.append(f"形勢が悪い（倒されるまで {cur['opp_n']} ターン、それまでに倒す確率 {cur['p_win']}）")
        if not reasons:
            return False
        cands = []
        for k, u in enumerate(order):
            if k == 0 or u not in by or (u, opp["species"]) in ctx.benched:
                continue
            h = self.member_hp.get(u)
            if h is None or h < 0.5 or by[u].get("fainted"):
                continue
            try:
                hit = switch_in_damage(opp["species"], mid, by[u], opp.get("level"), opp.get("moves"), opp.get("ivs"), op_st)
                m = matchup(by[u], opp["species"], mid, my_hp_frac=h, pp=self.pp.get(u),
                            my_status=_status_code(getattr(self, "conds", {}).get(u, [])), hit_first=hit, **common)
            except Exception:
                m = None
            if m:
                cands.append({"species": u, "slot": k, "hp": h, "p_win": m["p_win"], "opp_n": m["opp_n"],
                              "turns": m["est"].get("turns"), "level": by[u].get("level") or 0, "hit": hit,
                              "ok": False, "reason": ""})
        need = max(self.TACTIC_MIN_WIN, cur["p_win"] + self.TACTIC_GAIN)
        for c in cands:
            c["ok"] = c["p_win"] >= need
            c["reason"] = f"勝つ確率 {c['p_win']}（要 {need:.2f}）、出るときに受ける {c['hit']}"
        good = [c for c in cands if c["ok"]]
        best = max(good, key=lambda c: (c["p_win"], -(c["turns"] or 99), c["level"])) if good else None
        self._tm_switch(ctx, "・".join(reasons), cands, best["species"] if best else None, opp_hp=opp_hp)
        if not best and self._battle_item(ctx, act, by[act], cur, hp, opp, mid, op_st, common):
            return True
        if not best:
            if not ctx.__dict__.get("_tactic_logged"):
                ctx.__dict__["_tactic_logged"] = True
                self.log(f"  {'・'.join(reasons)}。勝てる見込みの手持ちがいないので、このまま戦う")
            return False
        why = f"{'・'.join(reasons)}。{best['species']} は勝つ確率 {best['p_win']}"
        if not self._switch_to(ctx, best["species"], why=why, check_stay=False):
            return False
        ctx.tactic_switches += 1
        ctx.benched.add((act, opp["species"]))
        ctx.training = False
        return True

    BATTLE_ITEM_MAX = 2     # 1戦で道具を使う回数の上限

    def _battle_item(self, ctx, act, me_p, cur, hp, opp, mid, op_st, common):
        """トレーナー戦で不利・入れ替え先も無いとき、回復の道具で勝てる見込みが大きく上がるなら使う。使ったら True。
        HP: 減った分を道具で戻し、相手の1回の攻撃を受けたあとの撃ち合いで、勝つ確率が TACTIC_GAIN 以上上がるときだけ
        （相手の1回の攻撃より回復が小さいと、道具を使っても損になる）。状態異常（ねむり・まひ）も同じ見方で治す。
        2026-12-09 ユーザー「傷薬とかの回復アイテムを適宜買ったり使ったりして」"""
        if (not getattr(self, "battle_item_hook", None) or getattr(self, "dry_run", False)
                or ctx.__dict__.get("items_used", 0) >= self.BATTLE_ITEM_MAX):
            return False
        from battle import items as I
        from battle.brain import my_mon
        bag = I.load_bag()
        if not bag:
            return False
        try:
            mx = my_mon(me_p).stats()["HP"]
            hit = switch_in_damage(opp["species"], mid, me_p, opp.get("level"), opp.get("moves"), opp.get("ivs"), op_st)
        except Exception:
            return False
        conds = getattr(self, "conds", {}).get(act, [])
        st = _status_code(conds)
        plans = []
        if hp is not None and hp < 0.6:
            it = I.best_hp_item(bag, round((1 - hp) * mx))
            if it:
                amt = mx if I.HEAL_HP[it] is None else I.HEAL_HP[it]
                new_frac = min(1.0, hp + amt / mx)
                plans.append((it, dict(my_hp_frac=new_frac, my_status=st), f"HP {hp:.0%} → {new_frac:.0%}"))
        if st in ("slp", "par"):
            it = I.cure_item(bag, st)
            if it:
                plans.append((it, dict(my_hp_frac=hp if hp is not None else 1.0, my_status=""), f"{st} を治す"))
        best = None
        for it, kw, why in plans:
            try:
                m = matchup(me_p, opp["species"], mid, pp=self.pp.get(act), my_stages=self._stages().get("me", {}),
                            confused=self._confused(act), hit_first=hit, **kw, **common)
            except Exception:
                continue
            if m and m["p_win"] >= cur["p_win"] + self.TACTIC_GAIN and (best is None or m["p_win"] > best[1]["p_win"]):
                best = (it, m, why)
        if best is None:
            return False
        it, m, why = best
        self.log(f"  {I.NAME_JA.get(it, it)} を使う（{why}。勝つ確率 {cur['p_win']} → {m['p_win']}、相手の1回 {hit}）")
        order = self._battle_order(ctx) or [act]
        ok = False
        try:
            ok = self.battle_item_hook(it, order.index(act) if act in order else 0)
        except Exception as e_:
            self.log(f"  道具を使えなかった: {e_}")
        if not ok:
            return False
        ctx.__dict__["items_used"] = ctx.__dict__.get("items_used", 0) + 1
        if it in I.HEAL_HP:
            amt = mx if I.HEAL_HP[it] is None else I.HEAL_HP[it]
            self.member_hp[act] = min(1.0, (hp or 0) + amt / mx)
        if it in I.CURE and act in getattr(self, "conds", {}):
            from recognition.text_events import MAJOR_CONDS
            self.conds[act] = [c for c in self.conds[act] if c not in MAJOR_CONDS]
        ctx.training = False
        return True

    def _opp_info(self, ctx):
        """技を選ぶための相手の情報 {species, level, level_src, moves, ivs, trainer}。分からなければ None。
        野生: 種類は check_wild、レベルは画面の数字（読めなければ出現表の中央。pick_move が決める）。
        トレーナー: 「〜は 〜を くりだした」の種類と、そのマップのトレーナーの手持ちのデータ（battle.trainers.guess_mon）"""
        if ctx.in_battle == "wild" and ctx.mon:
            lv = ctx.mon.get("level")
            return {"species": ctx.mon["species"], "level": lv, "level_src": "画面" if lv else "出現表の中央"}
        if ctx.in_battle == "trainer" and ctx.trainer_mon and ctx.trainer_mon.get("species") not in (None, "UNKNOWN"):
            from battle import trainers
            sp = ctx.trainer_mon["species"]
            mid = self.pos[0] if self.pos else self.home_map
            r = opp_level(self.last_gba) if self.last_gba is not None else None
            lv = r[0] if r and r[1] >= 0.9 else None
            g = None
            try:
                g = trainers.guess_mon(mid, sp, seen=tuple(ctx.trainer_seen), trainer=getattr(self, "trainer_hint", None),
                                       level=lv)
            except Exception as e_:
                self.log(f"  トレーナーのデータを読めない: {e_!r}")
            if g:
                # 同じデータのポケモンを持つトレーナーが何人もいると candidates は 1 でも人は決まらない（2026-12-09 タマムシジム:
                # マダツボミ Lv24 の別のトレーナーを メアリー とみなし、2 回記録した）。人が 1 人に決まるときだけ
                ctx.trainer_id = g["trainer"] if g.get("trainers", g.get("candidates")) == 1 else None      # 勝ったら勝った記録に足す（技の見積もりの「この先の相手」から外す）
                ivs = {k: g["iv"] for k in ("HP", "Attack", "Defense", "Speed", "SpAttack", "SpDefense")}
                src = f"トレーナーのデータ {g['trainer']}" + (f"（候補 {g['candidates']}）" if g["candidates"] > 1 else "")
                return {"species": sp, "level": lv or g["level"], "level_src": src, "moves": g["moves"], "ivs": ivs,
                        "trainer": g["trainer"]}
            return {"species": sp, "level": lv, "level_src": "画面" if lv else "不明（出現表の中央）"}
        return None

    def _weaken(self, ctx):
        """捕まえる前に、急所に当たっても倒さない技で相手を弱らせる（ダメージ計算 battle.brain.weaken_move）。
        使ったら True。安全な技が無い・相手のHPが読めない・上限回数なら False（そのままボールを投げる）"""
        if ctx.weaken >= self.max_weaken:
            return False
        try:
            from battle import data as bdata_
            lv_ = ctx.mon.get("level") or 1
            if "MOVE_TELEPORT" in bdata_.wild_moves(ctx.mon["species"], lv_):
                # テレポートを覚えている野生（ケーシィ）は最初のターンに逃げる。弱らせず・入れ替えずに、すぐ投げる
                # （2026-12-09 ケーシィ 2 匹とも、入れ替え・弱らせるあいだに逃げられた）
                if self._sleep_first(ctx, lv_):
                    return True
                if ctx.weaken == 0 and not ctx.switched:
                    self.log(f"  {ctx.mon['species']} はテレポートで逃げるので、弱らせずにすぐボールを投げる")
                return False
        except Exception:
            pass
        opp = opp_hp_fraction(self.last_gba)
        party = load_party()
        if not party or opp is None:
            return False
        lead = next((i for i, p_ in enumerate(party) if ctx.active and uid_of(p_) == ctx.active), 0)
        mid = self.pos[0] if self.pos else self.home_map
        if self._status_before_catch(ctx, party, lead):
            return True
        wm = weaken_move(party, ctx.mon["species"], mid, opp, lead=lead, pp=self.pp.get(uid_of(party[lead])),
                         my_stages=self._stages().get("me"), opp_stages=self._stages().get("opp"),
                         opp_level=ctx.mon.get("level"))
        if wm is None:
            if ctx.weaken == 0 and not ctx.switched and self.allow_switch and self._switch_for_weaken(ctx, party, lead, mid, opp):
                return True
            if ctx.weaken == 0:
                self.log(f"  相手のHP {opp:.0%}。倒さずに弱らせられる技が無い（急所で倒すおそれ）。そのまま投げる")
            return False
        idx, mv, est = wm
        ctx.weaken += 1
        left = self._use_pp(uid_of(party[lead]), idx)
        self.log(f"  弱らせる: {mv}（相手のHP {opp:.0%}、残り少なめに {est['hp']}、急所の最大 {est['max_crit']}、残りPP {left}）")
        self.press("UP")
        self.press("LEFT")
        self.press("A")     # たたかう
        for b in move_cursor_presses(idx):
            self.press(b)
        self.press("A")
        return True

    def _stay_ok(self, ctx, hp, species=None):
        """安全監視に、いまの（または species の）ポケモンで野生戦に居続けてよいかを問う"""
        party = load_party()
        u = species or ctx.active or (uid_of(party[0]) if party else None)      # uid（同じ種類が2匹でも区別する）
        me = next((p_ for p_ in party if uid_of(p_) == u), None) or next((p_ for p_ in party if p_["species"] == u), None)
        sp = me["species"] if me else species_of(u)
        mid = self.pos[0] if self.pos else (self.last_saved_map or self.home_map)
        if me is None or not ctx.mon:
            return self.safety.approve_stay(None, None, None)
        lv_seen = ctx.mon.get("level") if isinstance(ctx.mon.get("level"), int) else None
        inc = incoming_damage(ctx.mon["species"], mid, sp, me["level"], me.get("evs"), opp_level=lv_seen)
        risk = self.lead_ko_risk if uid_of(me) == self._main() else self.sub_ko_risk
        mx = my_max_hp_low(sp, me["level"], me.get("evs"))
        hs = me.get("hp_seen") or {}
        if hs.get("max") and hs.get("level") == me["level"]:
            mx = hs["max"]                  # 戦闘画面の数字で見た、このレベルの最大HP（見積もりでなく実数）
        v = self.safety.approve_stay(hp, mx, inc, ko_risk_max=risk)
        try:
            self.tm.battle(phase="stay", species=sp, my_hp=hp, my_max_hp_low=mx, incoming=inc, ko_risk_max=risk,
                           ok=v.ok, reason=v.reason, detail=v.detail, opp=ctx.mon)
        except Exception:
            pass
        return v

    def _field_lead(self):
        party = load_party()
        return uid_of(party[0]) if party else None

    def _main(self):
        """主に戦うポケモンの uid（--main の種類。同じ種類が2匹なら記録の並びで前の方）"""
        if self.main_species:
            m = next((uid_of(p_) for p_ in load_party() if p_["species"] == self.main_species), None)
            return m or self.main_species
        return self._field_lead()

    def _resolve(self, species, ctx=None, level=None):
        """文で読んだ種類 → 手持ちの uid。同じ種類が2匹いるときは、場に出ている方・レベルが1つ下の方（レベルが上がった文）・
        戦闘に出た方の順に選ぶ。手持ちに無ければ種類のまま"""
        party = load_party()
        c = [p_ for p_ in party if p_["species"] == species]
        if not c:
            return species
        if len(c) == 1:
            return uid_of(c[0])
        uids = [uid_of(p_) for p_ in c]
        act = getattr(ctx, "active", None) if ctx else None
        if level is not None:
            lv = [uid_of(p_) for p_ in c if p_.get("level") == level - 1]
            if act in lv:
                return act
            seen = getattr(ctx, "seen", None) or set()
            lv_seen = [u for u in lv if u in seen]
            if len(lv_seen) == 1:
                return lv_seen[0]
            if len(lv) == 1:
                return lv[0]
        if act in uids:
            return act
        seen = (getattr(ctx, "seen", None) or set()) if ctx else set()
        s_ = [u for u in uids if u in seen]
        return s_[0] if s_ else uids[0]

    def _battle_order(self, ctx):
        """戦闘中の手持ち画面の並び（場に出ているポケモンが先頭）。この戦闘でまだ入れ替えていなければ、記録の並びと同じ"""
        party = load_party()
        if ctx.order:
            return list(ctx.order)
        if ctx.switched:
            return None
        return [uid_of(p_) for p_ in party]

    def _note_switch(self, ctx, k):
        """戦闘中の手持ち画面の並びを、先頭と k 番目の交換で直す（pokefirered SwitchPartyOrder → SwitchPartyMonSlots）"""
        order = self._battle_order(ctx)
        if order and 0 < k < len(order):
            order[0], order[k] = order[k], order[0]
            ctx.order = order
        else:
            ctx.order = None

    def _switch_to(self, ctx, species, why="", check_stay=True):
        """戦闘中に species へ入れ替える。HPが分かっていて、入れ替えた先で居続けてよいと安全監視が認めるときだけ
        （check_stay=False: トレーナー戦の形勢の判断で選んだ相手。安全監視は野生の出現表で見るので使わない）。
        入れ替えたら True"""
        order = self._battle_order(ctx)
        if not order or species not in order:
            return False
        k = order.index(species)
        if k == 0:
            return False
        hp_k = self.member_hp.get(species)
        if check_stay:
            v = self._stay_ok(ctx, hp_k, species=species) if hp_k is not None else None
        else:
            from types import SimpleNamespace
            v = SimpleNamespace(ok=hp_k is not None and hp_k > 0, reason="形勢の判断で選んだ", detail=None) if hp_k is not None else None
        ok = v is not None and v.ok
        self._tm_switch(ctx, why, [{"species": species, "slot": k, "hp": hp_k, "ok": ok,
                                    "reason": ("HPが分からない" if hp_k is None else v.reason or "居続けてよい"),
                                    "detail": getattr(v, "detail", None)}], species if ok else None)
        if not ok:
            return False
        self.log(f"  {species} に入れ替える（{why}）")
        ctx.switch_mt = time.monotonic()
        if not self._press_switch(k):
            self.log("  入れ替えの画面が期待と違ったので、入れ替えをやめた（戦闘コマンドに戻した）")
            return False
        self._note_switch(ctx, k)
        ctx.switched = True
        if ctx.active and ctx.active != species:
            self._clear_volatile(ctx.active)
        ctx.active = species                 # 画面の手持ちの並びと小メニューを確かめて「いれかえる」を選んだ
        if ctx.seen is not None:
            ctx.seen.add(species)
        return True

    def _send_out(self, ctx):
        """場のポケモンが倒れたあと（野生戦の「つぎの ポケモンを つかいますか?」に はい・逃げられずに手持ち画面が開いた・
        トレーナー戦で手持ち画面が開いた）、
        次に出すポケモンを手持ち画面で選ぶ。主に戦うポケモン（HPが分かっていて半分以上）を優先し、
        いなければ HP が分かっていて半分以上のうちレベルがいちばん高いポケモン。出せたら True。
        選べなければ Stop（2026-12-09 実機 4ばんどうろ: まきつくで逃げられないオニスズメが倒れ、手持ち画面で止まった）"""
        if not self.dry_run:
            from recognition import menus as _m0, ocr as _o0
            ps_d = _m0.party_screen(_o0.sample_gba(self.src.frame(), off=(0, 0)))
            if ctx.double or (ps_d and ps_d.get("layout") == "double"):
                if not ps_d:
                    raise Stop("ダブル: 倒れたあとの手持ち画面を読めない。止まる")
                return dbl.send_out(self, ctx, ps_d)
        fainted = ctx.active or self._field_lead()
        if fainted:
            self.member_hp[fainted] = 0.0
        order = self._battle_order(ctx)
        if not order:
            raise Stop("場のポケモンが倒れた。この戦闘で入れ替えたあとなので手持ち画面の並びが分からない。止まる")
        party = {uid_of(p_): p_ for p_ in load_party()}
        main = self._main()
        if not self.dry_run and any(self.member_hp.get(u) is None for u in order):
            # HP が分からない手持ちがいる（起動し直したあと）: 開いている手持ち画面の HP バーを読む
            # （2026-12-09 実機: 起動し直した直後にリザードが倒れ、全員の HP が分からず止まった。画面には全員の HP が出ていた）
            try:
                from recognition import menus as _m, ocr as _o
                ps0 = _m.party_screen(_o.sample_gba(self.src.frame(), off=(0, 0)))
                for k_, sl in enumerate((ps0 or {}).get("slots") or []):
                    if k_ < len(order) and sl.get("present") and sl.get("hp_frac") is not None                             and self.member_hp.get(order[k_]) is None:
                        self.member_hp[order[k_]] = sl["hp_frac"]
                        self.log(f"  手持ち画面で {order[k_]} の HP {sl['hp_frac']:.0%} を読んだ")
            except Exception as e_:
                self.log(f"  手持ち画面の HP を読めない: {e_!r}")

        def ok(u):
            h = self.member_hp.get(u)
            return u != fainted and h is not None and h >= 0.5 and not party.get(u, {}).get("fainted")
        pick = main if main in order and ok(main) else None
        if pick is None:
            c = [u for u in order if ok(u)]
            pick = max(c, key=lambda u: party.get(u, {}).get("level") or 0) if c else None
        if pick is None:
            raise Stop("場のポケモンが倒れた。HP が分かっていて半分以上ある手持ちがいないので、次に出すポケモンを選べない。止まる")
        k = order.index(pick)
        self.log(f"  場の {fainted} が倒れた。次に {pick}（手持ちの {k} 番目）を出す")
        if self.dry_run:
            for _ in range(k):
                self.press("DOWN")
            self.press("A")
            self.press("A")
        else:
            from recognition import menus, ocr

            def party_ps():
                return menus.party_screen(ocr.sample_gba(self.src.frame(), off=(0, 0)))

            def wait(fn, timeout=3.0):
                t0 = time.monotonic()
                while time.monotonic() - t0 < timeout:
                    r = fn()
                    if r:
                        return r
                    time.sleep(0.15)
                return None
            ps = wait(party_ps, timeout=5.0)
            if not ps and any("にげきれた" in t_ for t_ in self.text.recent(3)):
                # はい を押したつもりが いいえ になって逃げられた（2026-12-09 実機 タワー: ズバットが倒れたあと
                # 「うまく にげきれた!」が出たのに手持ち画面を待って止まった）。戦闘は終わったので、そのまま続ける
                self.log("  手持ち画面は開かず「うまく にげきれた」。戦闘から逃げたので続ける")
                return False
            if not ps:
                raise Stop("場のポケモンが倒れたあと、手持ち画面が開かない。止まる")
            for _ in range(len(order) + 2):
                if ps and ps["selected"] == k:
                    break
                self.press("DOWN")
                self.sleep(0.3)
                ps = party_ps()
            if not ps or ps["selected"] != k:
                raise Stop(f"倒れたあとの手持ち画面で、カーソルを {k} 番目に合わせられない（{ps and ps['selected']}）。止まる")
            self.press("A")
            sub = wait(lambda: menus.party_submenu(to_gba(self.src.frame())), timeout=2.0)
            if not sub or sub["cursor_text"] not in ("たたかわせる", "いれかえる"):
                raise Stop(f"倒れたあとの手持ち画面の小メニューのカーソルが「たたかわせる」でない（{sub and sub['items']}）。止まる")
            self.press("A")
            self.sleep(1.0)
        self._note_switch(ctx, k)
        ctx.switched = True
        ctx.active = pick
        ctx.training = False
        if ctx.seen is not None:
            ctx.seen.add(pick)
        return True

    def _press_switch(self, k):
        """戦闘コマンド → ポケモン → 下を k 回 → 選ぶ → いれかえる。入れ替えを選べたら True。
        実機では画面を読んで確かめながら押す（手持ち画面が開いた・カーソルが k 番目・小メニューのカーソルが いれかえる）。
        期待と違えば B で戦闘コマンドまで戻して False（実機で、確かめずに押して入れ替わらなかったことがある）"""
        self.press("UP")
        self.press("LEFT")
        self.press("DOWN")                 # ポケモン（2x2 の左下）
        self.press("A")
        if self.dry_run:
            self.sleep(1.2)
            for _ in range(k):
                self.press("DOWN")
                self.sleep(0.15)
            self.press("A")
            self.sleep(0.5)
            self.press("A")
            self.sleep(1.0)
            return True
        from recognition import menus, ocr

        def party():
            return menus.party_screen(ocr.sample_gba(self.src.frame(), off=(0, 0)))

        def wait(fn, timeout=3.0):
            t0 = time.monotonic()
            while time.monotonic() - t0 < timeout:
                r = fn()
                if r:
                    return r
                time.sleep(0.15)
            return None

        def back_out(why):
            self.log(f"  入れ替え: {why}")
            for _ in range(3):
                self.press("B")
                self.sleep(0.5)
            return False

        ps = wait(party, timeout=4.0)
        if not ps:
            return back_out("手持ち画面が開かない")
        for _ in range(k + 2):
            if ps and ps["selected"] == k:
                break
            self.press("DOWN")
            self.sleep(0.3)
            ps = party()
        if not ps or ps["selected"] != k:
            return back_out(f"カーソルを {k} 番目に合わせられない（{ps and ps['selected']}）")
        self.press("A")                    # 選ぶ
        sub = wait(lambda: menus.party_submenu(to_gba(self.src.frame())), timeout=2.0)
        if not sub or sub["cursor_text"] != "いれかえる":
            return back_out(f"小メニューのカーソルが「いれかえる」でない（{sub and sub['items']}）")
        self.press("A")                    # いれかえる
        self.sleep(1.0)
        return True

    def _sleep_first(self, ctx, opp_level):
        """すぐ逃げる相手（テレポートのケーシィ）を、先に眠らせる。場のポケモンが眠らせる技を持ち、かならず先に動けるときだけ
        （遅ければ眠らせる前に逃げられる）。眠っていればテレポートできず、捕まえやすさも 2 倍。
        1 ターン目だけ試す（外れたら相手は逃げる）。使ったら True
        （2026-12-09 ユーザー「戦闘からすぐに逃げちゃうポケモンは眠らせたら？」）"""
        if ctx.status_tries > 0 or ctx.weaken > 0 or ctx.switched:
            return False
        from recognition.text_events import MAJOR_CONDS
        if any(c in MAJOR_CONDS for c in getattr(self, "opp_conds", [])):
            return False
        from battle.brain import status_move, surely_faster
        party = load_party()
        lead = next((i for i, p_ in enumerate(party) if ctx.active and uid_of(p_) == ctx.active), 0)
        if not party:
            return False
        me = party[lead]
        if not surely_faster(me["species"], me.get("level") or 1, ctx.mon["species"], opp_level):
            return False
        sm = status_move(party, ctx.mon["species"], lead=lead, pp=self.pp.get(uid_of(me)), effects=("EFFECT_SLEEP",))
        if sm is None:
            return False
        idx, mv, est = sm
        ctx.status_tries += 1
        left = self._use_pp(uid_of(me), idx)
        self.log(f"  {ctx.mon['species']} はすぐ逃げるので、先に眠らせる: {mv}（命中 {est['acc']:.0%}、"
                 f"{species_of(uid_of(me))} が先に動ける、残りPP {left}）")
        self.press("UP")
        self.press("LEFT")
        self.press("A")     # たたかう
        for b in move_cursor_presses(idx):
            self.press(b)
        self.press("A")
        return True

    def _status_before_catch(self, ctx, party, lead):
        """捕まえる前に、ねむり・まひ の技で相手を状態異常にする（捕まえやすさ 2倍・1.5倍）。使ったら True。
        相手がもう状態異常・技が無い・上限回数（外れたときに試す回数）なら False。どく・やけど の技は使わない（倒しうる）"""
        if ctx.status_tries >= getattr(self, "max_status_tries", 3):
            return False
        from recognition.text_events import MAJOR_CONDS
        opp_status = next((c for c in getattr(self, "opp_conds", []) if c in MAJOR_CONDS), None)
        sm = status_move(party, ctx.mon["species"], lead=lead, pp=self.pp.get(uid_of(party[lead])), opp_status=opp_status)
        if sm is None:
            return False
        idx, mv, est = sm
        ctx.status_tries += 1
        left = self._use_pp(uid_of(party[lead]), idx)
        self.log(f"  捕まえる前に状態異常にする: {mv}（命中 {est['acc']:.0%}、{ctx.status_tries}回目、残りPP {left}）")
        try:
            self.tm.battle(phase="move", opp=ctx.mon, active=uid_of(party[lead]), chosen=mv, chosen_est=est,
                           policy="catch", reason="捕まえる前に ねむり・まひ にする（捕まえやすくなる）", catch="捕獲中",
                           stages=self._stages(), table=[])
        except Exception:
            pass
        self.press("UP")
        self.press("LEFT")
        self.press("A")     # たたかう
        for b in move_cursor_presses(idx):
            self.press(b)
        self.press("A")
        return True

    def _switch_for_weaken(self, ctx, party, lead, mid, opp):
        """場のポケモンに安全な技が無いとき、安全な技を持つ手持ち（キャタピーのたいあたりなど）に入れ替える。
        戦闘中の手持ち画面は、カーソルが先頭（場に出ているポケモン）から始まり、下を押すと1つずつ下へ動く
        （party_menu.c: InitPartyMenu の keepCursorPos=FALSE、UpdatePartySelectionSingleLayout）。
        選ぶと「いれかえる／つよさをみる／やめる」（sPartyMenuAction_ShiftSummaryCancel）の先頭が いれかえる。
        戦闘のあと手持ちの並びは元に戻る（UpdatePartyToFieldOrder）。
        入れ替えた先が本当に場に出たかは「〜は どうする?」の文（ctx.active）で確かめる。読めなければ技は使わずに投げる"""
        best = None
        cands = []
        for k, p_ in enumerate(party):
            if k == lead or p_.get("fainted"):
                continue
            hp_k = self.member_hp.get(uid_of(p_))
            c = {"species": uid_of(p_), "slot": k, "hp": hp_k}
            cands.append(c)
            if hp_k is None:
                c.update(ok=False, reason="HPが分からない")
                continue
            v = self._stay_ok(ctx, hp_k, species=uid_of(p_))
            c["detail"] = v.detail
            if not v.ok:
                c.update(ok=False, reason=v.reason)
                continue          # HPが分からない・入れ替えた先で倒されうる → 入れ替え先にしない
            wm = weaken_move(party, ctx.mon["species"], mid, opp, lead=k, pp=self.pp.get(uid_of(p_)),
                             opp_stages=self._stages().get("opp"), opp_level=ctx.mon.get("level"))
            if not wm:
                c.update(ok=False, reason="急所でも倒さない技が無い（倒してしまうリスク）")
                continue
            c.update(ok=True, reason="居続けてよい・倒さずに弱らせる技がある", move=wm[1], est=wm[2])
            if best is None or wm[2]["max_crit"] > best[1][2]["max_crit"]:
                best = (k, wm)
        self._tm_switch(ctx, "捕まえる前に弱らせる（先頭に倒さない技が無い）", cands,
                        uid_of(party[best[0]]) if best else None, opp_hp=opp)
        if best is None:
            return False
        k, (idx, mv, est) = best
        # 戦闘中の手持ち画面の並びは、場に出ているポケモンが先頭。まだ入れ替えていないので記録の並びと同じ
        self.log(f"  {party[lead]['species']} には倒さずに弱らせる技が無い。{party[k]['species']}（{mv}、急所の最大 {est['max_crit']}"
                 f"、相手の残り少なめに {est['hp']}）に入れ替える")
        ctx.switch_mt = time.monotonic()
        if not self._press_switch(k):
            self.log("  入れ替えの画面が期待と違ったので、入れ替えをやめた（戦闘コマンドに戻した）")
            return False
        self._note_switch(ctx, k)
        ctx.switched = True
        if ctx.active and ctx.active != uid_of(party[k]):
            self._clear_volatile(ctx.active)
        ctx.active = uid_of(party[k])
        if ctx.seen is not None:
            ctx.seen.add(uid_of(party[k]))
        return True

    def _tm_switch(self, ctx, why, cands, chosen, opp_hp=None):
        """交代の判断をデバッグ表示へ送る（候補ごとのHP・被ダメージの見積もり・可否と理由）"""
        try:
            self.tm.battle(phase="switch", why=why, candidates=cands, chosen=chosen, opp=ctx.mon, opp_hp=opp_hp,
                           catch_prob=self._catch_prob(ctx, ctx.mon or {}, opp_hp))
        except Exception:
            pass

    def _catch_prob(self, ctx, opp, hp_frac=None):
        """野生の相手を いまボールで捕まえられる確率（表示用。battle.catch。トレーナー戦では出さない）"""
        if ctx.in_battle != "wild" or not opp or not opp.get("species"):
            return None
        try:
            from battle.catch import catch_table
            if hp_frac is None:
                hp_frac = opp_hp_fraction(self.last_gba) if self.last_gba is not None else None
            lv = opp.get("level")
            if not lv:
                return None
            return catch_table(opp["species"], hp_frac, lv, getattr(self, "opp_conds", []) or [])
        except Exception:
            return None

    def throw_ball(self, ctx):
        """戦闘コマンドから モンスターボールを投げる。
        バッグは前に開いたポケットで開く（item_menu.c OPEN_BAG_LAST）が、ポケットの切り替えは端で止まる
        （ProcessPocketSwitchInput: どうぐ→だいじなもの→ボール）ので、右を2回押せば必ずボールのポケット。
        道具を選ぶと「つかう／やめる」が出る（sContextMenuItems_BattleUse）ので A を2回"""
        ctx.throws += 1
        lim = self.static_max_throws if self.static_catch else self.max_throws
        if ctx.throws > lim:
            raise Stop(f"ボールを {lim} 回投げても捕まらない")
        if self.balls is not None and self.balls <= (1 if self.static_catch else 0):
            # ボールのポケットは手に入れた順。モンスターボールが 0 になると先頭が別のボール（マスターボール）になりうるので、1 個は残す
            raise Stop(f"モンスターボールの残りが {self.balls}（記録）。先頭がマスターボールにならないよう、これ以上投げない")
        if not ctx.answers:
            ctx.answers.append(False)      # 捕まえたあとの「ニックネームを つけますか？」は いいえ
        self.press("UP")
        self.press("LEFT")
        self.press("RIGHT")                # バッグ
        self.press("A")
        self.sleep(1.2)                    # バッグの画面が開くのを待つ
        self.press("RIGHT")
        self.sleep(0.4)
        self.press("RIGHT")
        self.sleep(0.4)
        if not self.dry_run:
            # 実機: ポケットの先頭という決まりだけで投げない。選んでいる行の名前が投げてよいボール（モンスターボール）で、
            # 個数が読めることを画面で確かめてから A（マスターボールの誤使用を防ぐ。recognition/bag.py）
            self._confirm_ball()
            if self.balls is not None and self.balls <= (1 if self.static_catch else 0):
                self._back_out_of_bag()
                raise Stop(f"モンスターボールの残りが画面で {self.balls}。これ以上投げない")
        if self.balls is not None:
            self.balls -= 1
        self.log(f"  {ctx.mon['species']} にモンスターボールを投げる（{ctx.throws}回目、残り {self.balls}）")
        if self.on_throw:
            self.on_throw(self.balls)
        self.press("A")                    # モンスターボール
        self.sleep(0.4)
        if not self.dry_run:
            from recognition.bag import item_menu
            im = None
            for _ in range(10):
                im = item_menu(to_gba(self.src.frame()))
                if im:
                    break
                self.sleep(0.15)
            if not im or im["cursor"] is None or im["items"][im["cursor"]] != "つかう":
                self._back_out_of_bag()
                raise Stop(f"ボールの小メニューのカーソルが「つかう」と読めない（{im}）。投げずに止まる")
        self.press("A")                    # つかう

    BALL_READS = 3      # ボールの数が記録と違うときに読み直す回数

    def _confirm_ball(self):
        """ボールのポケットで、選んでいる行が投げてよいボールかを名前で確かめ、違えばそこへカーソルを動かす。
        画面の個数が記録（self.balls）と違えば読み直し、同じ数が続けば画面の数に合わせる。
        確かめられなければ、バッグを閉じて止まる"""
        from recognition import bag, ocr

        def read():
            return bag.bag_screen(ocr.sample_gba(self.src.frame(), off=(0, 0)))
        seen = []
        for _ in range(8):
            bs = None
            for _ in range(10):
                bs = read()
                if bs:
                    break
                self.sleep(0.15)
            ch = bag.ball_choice(bs, self.balls)
            if ch[0] == "stop":
                self._back_out_of_bag()
                raise Stop(f"ボールを投げる前の確かめ: {ch[1]}。投げずに止まる")
            if ch[0] == "move":
                self.log(f"  ボールのポケットで選んでいる行が投げてよいボールでない。{ch[1]} を {ch[2]} 回押す")
                for _ in range(ch[2]):
                    self.press(ch[1])
                    self.sleep(0.25)
                continue
            _, name, cnt = ch
            seen.append(cnt)
            if self.balls is None or cnt == self.balls:
                self.balls = cnt
                return name
            if len(seen) >= self.BALL_READS and len(set(seen[-self.BALL_READS:])) == 1:
                self.log(f"  {name} の数: 記録 {self.balls} と画面 {cnt} が違う。{self.BALL_READS} 回読んで同じなので画面に合わせる")
                self.balls = cnt
                return name
            self.sleep(0.2)
        self._back_out_of_bag()
        raise Stop(f"ボールの数が読むたびに違う（{seen}、記録 {self.balls}）。投げずに止まる")

    def _back_out_of_bag(self):
        """戦闘中のバッグ・小メニューから B で戦闘コマンドへ戻る（投げるのをやめる）"""
        from recognition import bag, ocr
        for _ in range(4):
            g = to_gba(self.src.frame())
            if bag.item_menu(g) or bag.bag_any(ocr.sample_gba(self.src.frame(), off=(0, 0))):
                self.press("B")
                self.sleep(0.8)
                continue
            return

    Q_WAIT_MAX = 40     # 技の問いの はい/いいえ が判定できないまま待つ観測の回数（1回 0.2秒ほど）

    def _hold_for_question(self, ctx, kind):
        """技を忘れるかの問い（わすれさせますか?・あきらめますか?）の文が確定したあと、はい/いいえ に答えるまでは
        文字送りのボタンを押さない。戦闘の文送りの B は、出たばかりの はい/いいえ に「いいえ」と答えてしまう
        （2026-12-06 育成22: 戦闘中の はい/いいえ を判定できず、B で いいえ と答え続け、問いが最初からやり直しになり続けた）。
        はい/いいえ が判定できれば handle_ui の yesno の処理に進む。判定できないまま長く続けば止まる。
        ニックネームの問いは除く（B の いいえ が方針どおりの答え）。押さずに待つなら True"""
        if getattr(ctx, "moves_full", False) and ctx.last_q not in ("forget_q", "giveup_q"):
            # 「わざを 4つ おぼえるので せいいっぱいだ!」は 1 回だけ送る。続く「わすれさせますか?」は はい/いいえ が
            # すぐ出るので、2 回目のボタンが「いいえ」になる（2026-12-09 実機: リザードの かえんほうしゃ で
            # わすれさせますか→いいえ→あきらめますか→いいえ を繰り返した）
            if not getattr(ctx, "mf_pressed", False):
                ctx.mf_pressed = True
                return False
            ctx.q_wait += 1
            if ctx.q_wait > self.Q_WAIT_MAX:
                raise Stop("「せいいっぱいだ!」のあと、技を忘れるかの はい/いいえ が判定できない（最近の文: "
                           + " / ".join(self.text.recent(4)) + "）")
            self.sleep(0.2)
            return True
        if ctx.last_q not in ("forget_q", "giveup_q"):
            ctx.q_wait = 0
            return False
        last_t = (self.text.recent(1) or [""])[-1]
        if "おぼえずに" in last_t or ("おぼえた" in last_t and "おぼえたい" not in last_t) or "わすれた" in last_t:
            # 問いの答えはもう済んでいる（最後の文が結果）。送ってよい
            ctx.last_q, ctx.q_wait, ctx.moves_full = None, 0, False
            return False
        ctx.q_wait += 1
        if ctx.q_wait == 1:
            self.log(f"  技の問い（{ctx.last_q}）の文が出た。はい/いいえ が出るまで文送りのボタンを押さない（画面 {kind}）")
        if ctx.q_wait > self.Q_WAIT_MAX:
            raise Stop(f"技を覚える・忘れるかの問い（{ctx.last_q}）の文のあと、はい/いいえ の枠が判定できない（画面 {kind}）。"
                       "B を押すと いいえ と答えてしまうので止まる（最近の文: " + " / ".join(self.text.recent(4)) + "）")
        self.sleep(0.2)
        return True

    def _battle_key(self, ctx=None):
        """戦闘中の文字送りのボタン。B は進化をキャンセルし、A は進化させる。
        進化は既定で許す。文で「〜の ようすが」と読めた（またはレベルで進化すると分かった）種類が
        cancel_evolution にあるとき（ヒトカゲ）と、だれが進化するか分からないときは B（キャンセルはやり直せるが、進化は戻せない）"""
        if self.evolve_ok:
            return "A"
        if ctx is not None and ctx.evo and ctx.evo != "UNKNOWN" and ctx.evo not in self.cancel_evolution:
            return "A"
        if ctx is not None and ctx.evo == "UNKNOWN":
            # だれか分からなくても、手持ちにキャンセルする種類がいなければ進化させてよい
            party = {p_["species"] for p_ in load_party()}
            if not (party & self.cancel_evolution):
                return "A"
        return "B"

    def _text_ready(self, timeout=2.0, stable_s=0.5):
        """会話の文が表示し終わる（送りの赤い▼が出る、または文の枠が stable_s 秒変わらない）まで待つ。
        表示の途中や、はい/いいえ に切り替わる途中で B を押すと、その B が「いいえ・やめる」として受け取られる
        （実機で、看護師の「あずける／やめる」をこれで取り消して回復に失敗した）。
        送ってよければ True。会話でない画面に変わったら False"""
        if self.dry_run:
            return True
        clock = getattr(self.src, "clock", time.monotonic)
        t0 = clock()
        sig0, t_sig = None, t0
        while clock() - t0 < timeout:
            frame = self.src.frame()
            gba = to_gba(frame)
            self.last_gba = gba
            st = self.cls.classify(gba)
            if st.kind != "dialog" and not (st.kind == "field_or_other" and (text_waiting(gba) or sign_box(gba))):
                return False
            if text_waiting(gba):
                return True
            sig = cv2.resize(cv2.cvtColor(gba[112:160], cv2.COLOR_BGR2GRAY), (60, 12), interpolation=cv2.INTER_AREA).astype(np.int16)
            if sig0 is None or float(np.abs(sig - sig0).mean()) >= 1.5:
                sig0, t_sig = sig, clock()
            elif clock() - t_sig >= stable_s:
                return True
            self.sleep(0.05)
        return True

    def _read_stable(self, kind, ctx, timeout=1.5):
        """戦闘中の文が表示し終わる（同じ文が続く）まで画面を読み続ける。読めない文なら timeout で諦める"""
        clock = getattr(self.src, "clock", time.monotonic)
        t0 = clock()
        while clock() - t0 < timeout and time.monotonic() - t0 < timeout:
            frame = self.src.frame()
            gba = to_gba(frame)
            st = self.cls.classify(gba)
            if st.kind != kind:
                break
            try:
                rec = self.text.update(frame, kind, gba=gba, in_battle=ctx.in_battle)
            except Exception as e:
                self.log(f"  文字の読み取りで例外: {e!r}")
                break
            self.last_gba = gba
            if rec is not None or self.text.settled or self.text._pending is None:
                break
            self.sleep(0.04)
        self._text_events(ctx)

    def _ocr_state(self, snap):
        """文の見張りの状態（表示途中の文・確定した文・文字ごとの候補・根拠）をデバッグ表示へ送る"""
        try:
            self.tm._send({"type": "ocr_state", "t": time.time(), **snap})
        except Exception:
            pass

    def _text_events(self, ctx):
        """見張りが確定させた文の出来事を、戦闘の状態に反映する（表示途中の文の出来事は使わない。警戒だけ記録する）"""
        for a in self.text.pop_alerts():
            ctx.log.append({"text_alert": a})
            self.log(f"  警戒（表示途中の文）: {a['type']}{' ' + a['cond'] if a.get('cond') else ''}"
                     f"{' ' + a['species'] if a.get('species') else ''}（記録は確定してから直す）")
        for e in self.text.pop_events():
            t = e["type"]
            ctx.log.append({"text_event": e})
            try:
                self.movelog.event(e, e.get("text", ""))
            except Exception:
                pass
            self.text.mark_processed(e)
            if t == "wild_appear" and e.get("species"):
                ctx.text_species = e["species"]
                if ctx.in_battle == "trainer" and not ctx.trainer_seen:
                    # 会話のすぐあとに草むら（タワーの床）で野生が出ると、トレーナー戦と決めていた。相手が分からないまま
                    # 1 番目の技（ひっかく）をゴースに出し続け、のろい で リザードンが倒れた（2026-12-09 実機 タワー 6F）
                    self.log(f"  野生が出た文（{e['species']}）。トレーナー戦ではなく野生として戦う")
                    ctx.in_battle = "wild"
                    self.text.encounter_id = self.text.battle_id
                self.opp_conds = []
                self.stages = {"me": {}, "opp": {}}
            elif t in ("trainer_no_run", "trainer_challenge") and ctx.in_battle == "wild":
                self.log(f"  トレーナー戦の文（{e.get('text', t)}）。野生ではなくトレーナー戦として戦う")
                ctx.in_battle = "trainer"
                ctx.mon, ctx.catching, ctx.avoid, ctx.fled, ctx.training = None, False, False, False, False
                self.text.encounter_id = None
            elif t == "trainer_send" and e.get("species"):
                if ctx.in_battle == "wild":
                    # 「相手は 〜を くりだした」はトレーナー戦の文。手順の途中で視線に入ったトレーナー戦を野生と決めていた
                    # （2026-12-08 実機 3ばんどうろ。野生として逃げるを押し続けた）→ トレーナー戦に直す
                    self.log("  トレーナーが繰り出す文が出た。野生ではなくトレーナー戦として戦う")
                    ctx.in_battle = "trainer"
                    ctx.mon, ctx.catching, ctx.avoid, ctx.fled, ctx.training = None, False, False, False, False
                    self.text.encounter_id = None
                # トレーナーが次のポケモンを出した。段階・状態は新しいポケモンのもの（前のポケモンの分は消す）
                ctx.trainer_mon = {"species": e["species"], "name": e.get("name")}
                if e["species"] not in ctx.trainer_seen:
                    ctx.trainer_seen.append(e["species"])
                self.opp_conds = []
                self._stages()["opp"] = {}
                self.log(f"  文: 相手は {e.get('name')}（{e['species']}）を繰り出した")
            elif t == "stage" and e.get("side"):
                self._stage_event(e, ctx)
            elif t == "fled":
                ctx.result = "fled"
            elif t == "opp_fled" and ctx.in_battle == "wild":
                ctx.result = "opp_fled"
                self.log("  文: 野生のポケモンが逃げた（捕まえていない）")
            elif t == "caught":
                ctx.result = "caught"
            elif t == "trainer_won" and ctx.in_battle == "trainer":
                tid = getattr(ctx, "trainer_id", None)
                hint = getattr(self, "trainer_hint", None)
                if not tid and isinstance(hint, str) and hint.startswith("TRAINER_"):
                    tid = hint
                if tid:
                    add_defeated_extra(tid)
                    self.log(f"  文: {tid} に勝った（勝った記録に足す）")
            elif t == "opp_fainted" and ctx.in_battle == "wild":
                ctx.result = "defeated"
            elif t == "fainted" and ctx.in_battle in ("wild", "trainer") and not self.static_catch:
                # 倒れた: 野生戦は次の「つぎの ポケモンを つかいますか?」で はい と答えて次を出す。トレーナー戦は手持ち画面が
                # すぐ開くので、そこで選ぶ（_send_out。2026-12-09 実機: ライバルのゼニガメにリザードが倒され、止まった）
                self.log(f"  文: 手持ちの {e.get('name')} が倒れた。次のポケモンを出す")
                if ctx.active or self._field_lead():
                    self.member_hp[ctx.active or self._field_lead()] = 0.0
            elif t == "fainted":
                raise Stop(f"手持ちの {e.get('name')} が倒れた。次の手（交代・逃げる）を判断するため止まる（最近の文: "
                           + " / ".join(self.text.recent(4)) + "）")
            elif t == "blackout":
                raise Stop("目の前が真っ暗になった（全滅）")
            elif t == "level_up" and e.get("species"):
                self.log(f"  文: {e['name']} が レベル {e['num']} に上がった")
                u = self._resolve(e["species"], ctx, level=e["num"])
                self._last_leveled = u
                self._party_update(u, level=e["num"])
                self._learn_level_moves(u, e["species"], e["num"])
                if e["species"] not in self.cancel_evolution and self._evolves_at(e["species"], e["num"]):
                    # 進化の文（「おや!? 〜の ようすが」）は読み終わる前に送ってしまうことがある（実機で B を押して
                    # キャタピーの進化を止めた）。進化させる種類がレベルに届いたら、この時点で進化させると決めて A で送る
                    ctx.evo = e["species"]
                    ctx.evo_uid = u
                    self.log(f"  {e['species']} はこのレベルで進化する → 以降の文を A で送る")
            elif t == "learned" and e.get("species"):
                self.log(f"  文: {e['name']} が {e.get('move_name')} を覚えた" + ("（文は途中まで）" if e.get("partial") else ""))
                lu = getattr(self, "_last_leveled", None)
                u = lu if species_of(lu) == e["species"] else self._resolve(e["species"], ctx)
                if e.get("move"):
                    self._party_learn(u, e["move"])
            elif t == "forgot" and e.get("species") and e.get("move"):
                self.log(f"  文: {e['name']} が {e.get('move_name')} を忘れた")
                lu = getattr(self, "_last_leveled", None)
                u = lu if species_of(lu) == e["species"] else self._resolve(e["species"], ctx)
                self._party_forget(u, e["move"])
            elif t == "not_learned":
                # 問いは終わった。あとから届いた「あきらめますか」の文で、問いの待ちに戻らない
                # （2026-12-09 実機: リザードンの つばさでうつ。「おぼえずに おわった!」のあとも はい/いいえ を待って止まった）
                ctx.last_q, ctx.moves_full = None, False
                mv = e.get("move") or ctx.learning
                self.log(f"  文: {e.get('name') or '?'} は {e.get('move_name') or mv} を覚えなかった")
                for lst in self._expect().values():
                    if mv in lst:
                        lst.remove(mv)
                ctx.learning = None
            elif t == "moves_full":
                self.log("  文: 技が4つあるので、新しい技を覚えるには忘れさせる必要がある")
                ctx.moves_full, ctx.mf_pressed = True, False
            elif t == "want_learn":
                ctx.last_q = t
                if e.get("move"):
                    ctx.learning = e["move"]
            elif t in ("nickname_q", "forget_q", "giveup_q"):
                ctx.last_q = t
            elif t == "evolved" and e.get("species"):
                self.log(f"  文: {e.get('name')} に進化した")
                if ctx.evo_done != e["species"]:
                    self._party_evolve(ctx.evo, e["species"])
                    ctx.evo_done = e["species"]          # 続く「おめでとう」で二重に直さない
            elif t == "congrats" and ctx.evo and ctx.evo != "UNKNOWN" and ctx.evo not in self.cancel_evolution and not ctx.evo_done:
                after = self._level_evo_target(ctx.evo)
                if after:
                    self.log(f"  文: おめでとう（{ctx.evo} の進化が最後まで進んだ）→ 記録を {after} に直す")
                    self._party_evolve(ctx.evo, after)
                    ctx.evo_done = after
            elif t == "evolving":
                if e.get("species"):
                    ctx.evo = e["species"]            # 対象外の種類（ヒトカゲ）と読めたら、決めていても B に戻す
                elif not ctx.evo:
                    ctx.evo = self._guess_evolver() or "UNKNOWN"
                self.log(f"  文: {e.get('name') or '?'} が進化しかけている → "
                         + ("進化させる" if self._battle_key(ctx) == "A" else "B でキャンセル"))
            elif t == "evo_hint" and not ctx.evo:
                ctx.evo = self._guess_evolver() or "UNKNOWN"
                self.log(f"  文: 「おや!?」（進化の始まり。{ctx.evo}）→ "
                         + ("A で送る（進化させる）" if self._battle_key(ctx) == "A" else "B でキャンセル"))
            elif t in ("status_me", "poisoned"):
                self.status_bad = True
            elif t in ("cond", "cond_cured") and e.get("side"):
                self._cond_event(e, ctx)
            elif t in ("what_do", "send_out") and e.get("species"):
                # 「〜は どうする?」と「ゆけっ! 〜!」（入れ替えで出したとき）の両方で、場に出ている自分のポケモンを更新する
                new = self._resolve(e["species"], ctx)
                if ctx.switch_mt and e.get("mt") is not None and e["mt"] < ctx.switch_mt and new != ctx.active:
                    # 入れ替えの前から見えていた文（文の見張りのスレッドが、入れ替えを始めた後に確定させた）。
                    # 2026-12-06 「バタフリーは どうする?」でリザードへの入れ替えを上書きし、バタフリーの技で選んでいた
                    self.log(f"  入れ替える前の文「{e.get('name')}は どうする」なので、場のポケモン {ctx.active} は変えない")
                    continue
                if t == "what_do":
                    ctx.what_do_mt = e.get("mt") or time.monotonic()
                if ctx.active and new != ctx.active and not ctx.double:
                    self._clear_volatile(ctx.active)
                    self._stages()["me"] = {}
                ctx.active = new
                ctx.seen.add(ctx.active)

    def _cond_event(self, e, ctx):
        """状態異常・混乱・メロメロの文を記録する（UI 用）。自分なら名前の uid（読めなければ場のポケモン）、相手は opp_conds"""
        from recognition.text_events import MAJOR_CONDS
        c, on = e["cond"], e["type"] == "cond"
        if e["side"] == "opp":
            lst = self.opp_conds
            who = "相手"
        else:
            u = self._resolve(e["species"], ctx) if e.get("species") else (getattr(ctx, "active", None) or self._field_lead())
            if not u:
                return
            lst = self.conds.setdefault(u, [])
            who = u
            if on and c in MAJOR_CONDS:
                self.status_bad = True
        if on and c not in lst:
            if c in MAJOR_CONDS:          # 状態異常（どく・まひ など）は1つだけ。上書き
                lst[:] = [x for x in lst if x not in MAJOR_CONDS]
            lst.append(c)
            self.log(f"  文: {who} が {c}")
        elif not on and c in lst:
            lst.remove(c)
            self.log(f"  文: {who} の {c} が治った")

    def _stages(self):
        """能力の段階 {"me": {...}, "opp": {...}}（テストで __init__ を通らない Runner でも使えるように）"""
        return self.__dict__.setdefault("stages", {"me": {}, "opp": {}})

    def _stage_event(self, e, ctx):
        """能力の段階の文を記録する（-6〜+6）。自分の側は場に出ているポケモンのもの（名前が場のポケモンと違えば記録しない）"""
        side = e["side"]
        if side == "me" and e.get("species") and ctx.active and species_of(ctx.active) != e["species"]:
            self.log(f"  文: {e.get('name')} の段階の文だが、場のポケモンは {ctx.active}。記録しない")
            return
        st = self._stages().setdefault(side, {})
        v = max(-6, min(6, st.get(e["stat"], 0) + e["delta"]))
        st[e["stat"]] = v
        self.log(f"  文: {'相手' if side == 'opp' else '自分'}の {e['stat']} の段階 {v:+d}")

    def _clear_volatile(self, uid=None):
        """混乱・メロメロは戦闘が終わる・引っ込めると治る。uid を省くと全員と相手"""
        from recognition.text_events import MAJOR_CONDS
        for u, lst in self.conds.items():
            if uid is None or u == uid:
                lst[:] = [x for x in lst if x in MAJOR_CONDS]
        if uid is None:
            self.opp_conds = []
            self.stages = {"me": {}, "opp": {}}
        else:
            self._stages()["me"] = {}               # 引っ込めると段階は戻る

    @staticmethod
    def _evolves_at(species, level):
        """species がレベル level でレベル進化するか（evolution.h）"""
        from battle import data as bdata
        return any(m == "EVO_LEVEL" and isinstance(v, int) and level >= v
                   for m, v, _ in bdata.evolutions().get(species, []))

    @staticmethod
    def _level_evo_target(species):
        """レベルで進化する種類の進化先（evolution.h）。無ければ None"""
        from battle import data as bdata
        t = [to for m, v, to in bdata.evolutions().get(species, []) if m == "EVO_LEVEL"]
        return t[0] if len(t) == 1 else None

    def _guess_evolver(self):
        """「〜の ようすが」の名前が読めなかったとき、記録のレベルから進化しうる手持ちを推す。1匹に絞れなければ None"""
        from battle import data as bdata
        evo = bdata.evolutions()
        c = [p_["species"] for p_ in load_party()
             if any(m == "EVO_LEVEL" and isinstance(v, int) and p_["level"] >= v for m, v, _ in evo.get(p_["species"], []))]
        return c[0] if len(c) == 1 else None

    def _party_evolve(self, before, after):
        """進化した: 記録の種類を直す（PP・HP の記録も引き継ぐ）。DRY_RUN では書かない"""
        if not before or before == "UNKNOWN":
            before = self._guess_evolver()
        if not before:
            self.log(f"  進化したのがどの手持ちか分からない（{after}）。記録は直さない")
            return
        before = species_of(before)
        party = load_party()
        ctx = getattr(self, "_ctx", None)
        cands = [p_ for p_ in party if p_["species"] == before]
        eu = getattr(ctx, "evo_uid", None)
        tgt = next((p_ for p_ in cands if uid_of(p_) == eu), cands[0] if cands else None)
        old_u = uid_of(tgt) if tgt else before
        new_u = new_uid(after, party, exclude=tgt) if tgt else after
        if getattr(self, "main_species", None) == before and (tgt is None or old_u == self._main()):
            self.main_species = after                 # 育てている主力が進化した（ヒトカゲ → リザード）
        if getattr(self, "on_evolve", None):
            self.on_evolve(before, after)
        # uid が変わる（SPECIES_METAPOD → SPECIES_BUTTERFREE、同じ種類がいれば SPECIES_BUTTERFREE#2）。記録の名前も直す
        for d in (getattr(self, "pp", {}), getattr(self, "member_hp", {}), getattr(self, "member_hp_exact", {})):
            if old_u in d:
                d[new_u] = d.pop(old_u)
        self.move_use = {((new_u if k == old_u else k), i): v for (k, i), v in getattr(self, "move_use", {}).items()}
        if ctx is not None:
            if getattr(ctx, "active", None) == old_u:
                ctx.active = new_u
            if getattr(ctx, "seen", None) and old_u in ctx.seen:
                ctx.seen.add(new_u)          # 進化前の名前も残す（努力値の判定で進化前の名前を見る）
            if getattr(ctx, "evo_uid", None) == old_u:
                ctx.evo_uid = new_u
        if getattr(self, "_last_leveled", None) == old_u:
            self._last_leveled = new_u
        if self.dry_run or tgt is None:
            return
        tgt["species"] = after
        tgt["uid"] = new_u
        tgt["note"] = (tgt.get("note", "") + f" / {time.strftime('%Y-%m-%d')} {before} から進化（文で確認）").strip(" /")
        save_party(party)
        # 進化した直後に、進化先がそのレベルで覚える技を覚える（技が4つ未満なら問いなしで覚える）
        self._learn_level_moves(new_u, after, tgt.get("level"))
        from state import dex
        if dex.add(after, f"進化（{before}）"):
            self.log(f"  図鑑: {after} を登録（捕まえた数 {dex.count()}）")

    @staticmethod
    def _members(party, key):
        """key（uid または種類）に当たる手持ち。uid が合えばその1匹、無ければ種類が同じ最初の1匹"""
        m = [p_ for p_ in party if uid_of(p_) == key]
        if not m:
            m = [p_ for p_ in party if p_["species"] == key][:1]
        return m

    def _party_update(self, key, level=None, move=None):
        """手持ちの記録（party.json）を文に合わせて直す。key は uid（同じ種類が2匹でも1匹だけ直す）。DRY_RUN では書かない"""
        if self.dry_run:
            return
        party = load_party()
        for p_ in self._members(party, key):
            if level:
                p_["level"] = level
            if move and move not in p_["moves"] and len(p_["moves"]) < 4:
                p_["moves"].append(move)
                u = uid_of(p_)
                if u in self.pp:          # 覚えた技の PP は最大
                    pp = list(self.pp[u])[:len(p_["moves"]) - 1]
                    pp += [None] * (len(p_["moves"]) - 1 - len(pp))
                    self.pp[u] = pp + [moves_data().get(move, {}).get("pp") or 0]
                    p_["pp"] = self.pp[u]
            save_party(party)
            return

    def _learn_level_moves(self, key, species, level):
        """レベルが上がった・進化したとき、その種類がそのレベルで覚えるはずの技（level_up_learnsets.h）を予定として持つ。
        記録（party.json）には足さない。技の習得は文（learned / forgot / not_learned）か技の画面で確かめる
        （2026-12-06 次期開発指示 1.3。以前は表から足していて、覚えていない技を記録したことがある）"""
        if not level:
            return
        from battle import data as bdata
        new = [mv for l, mv in bdata.learnsets().get(species, []) if l == level]
        if not new:
            return
        lst = self._expect().setdefault(key, [])
        for mv in new:
            if mv not in lst:
                lst.append(mv)
        self.log(f"  {key} は Lv{level} で {', '.join(new)} を覚えるはず（文で確かめるまで記録しない）")

    def _expect(self):
        if not hasattr(self, "expect_moves"):
            self.expect_moves = {}
        return self.expect_moves

    def _party_learn(self, key, move):
        """文で「覚えた」と確かめた技を記録する。記録の技が既に4つなら食い違い（記録が古い）として記録しない"""
        if self.dry_run:
            return
        party = load_party()
        for p_ in self._members(party, key):
            if move in p_["moves"]:
                break
            if len(p_["moves"]) >= 4:
                self.log(f"  記録の食い違い: {uid_of(p_)} は {move} を覚えた（文）が、記録の技が4つある {p_['moves']}。"
                         "記録は直さない（技の画面で確かめる）")
                break
            self._party_update(uid_of(p_), move=move)
            break
        for lst in self._expect().values():
            if move in lst:
                lst.remove(move)

    def _party_forget(self, key, move):
        """文で「忘れた」と確かめた技を記録から消す（PP も消す）"""
        if self.dry_run:
            return
        party = load_party()
        for p_ in self._members(party, key):
            if move not in p_["moves"]:
                self.log(f"  記録の食い違い: {uid_of(p_)} は {move} を忘れた（文）が、記録に無い {p_['moves']}")
                return
            i = p_["moves"].index(move)
            p_["moves"].pop(i)
            u = uid_of(p_)
            pp = list(self.pp.get(u) or p_.get("pp") or [])
            if i < len(pp):
                pp.pop(i)
            if pp:
                self.pp[u] = pp
                p_["pp"] = pp
            save_party(party)
            return

    def _question_now(self, ctx):
        """いま画面に出ている はい/いいえ の問いの種類（文を読み直す）。読めなければ None"""
        from recognition import ocr as _ocr
        from recognition.text_events import parse as _parse
        from recognition.textfix import correct as _correct
        try:
            # 文を出し終えるまで待つ: 同じ文を 2 回続けて読めたら確定（2026-12-10 実機: 戦闘の技の問いは、はい/いいえ の枠が
            # 文より先に出る。文の途中で答えを押すと A が文を送るだけになり、答えを取り違えて忘れる技の一覧を開いた）
            prev = None
            for _i in range(10):
                frame = self.src.frame()
                box = "battle" if ctx.in_battle else "dialog"
                text, score, _ = _ocr.read_text(frame, box)
                if score < 0.8 and ctx.in_battle:
                    text, score, _ = _ocr.read_text(frame, "dialog")
                if not ctx.in_battle or (score >= 0.9 and text == prev):
                    break
                prev = text if score >= 0.9 else None
                time.sleep(0.3)
        except Exception:
            return None
        if score < 0.8:
            return None
        self._q_text = _correct(text)[0]       # 問いの文（起動し直した直後で前の文が無いとき、技の名前をここから読む）
        types = [e["type"] for e in _parse(self._q_text)]
        for q in ("giveup_q", "forget_q", "nickname_q", "want_learn"):
            if q in types:
                return q
        return None

    def _on_warp_tile(self, key):
        """(map, x, y) が踏むと別のマップへ移るワープのマス（扉・階段・ワープの床）か"""
        m = self.w.maps.get(key[0]) if hasattr(self.w.maps, "get") else None
        return bool(m is not None and (key[1], key[2]) in m.warps)

    def wait_field(self, ctx: Ctx, prior=(), timeout_presses=200, expect=None, settle_s=0.0):
        """フィールドに戻り、立ち止まった位置が2回続けて同じになるまで、会話などを処理する。
        settle_s: フィールドがこの秒数続くまで待つ（イベント中は人が歩く間、会話枠が出ない時間がある）"""
        last, unknown, since, warp_wait = None, 0, None, 0
        ui_start = ctx.ui
        self._ctx = ctx
        clock = getattr(self.src, "clock", time.monotonic)
        for _ in range(timeout_presses * 4):
            kind, x = self.observe(prior, expect=expect)
            self._text_events(ctx)
            if kind == "field":
                self.text.reset_box()
                if ctx.learning or ctx.last_q in ("forget_q", "giveup_q", "want_learn"):
                    self.log(f"  技の問いの途中（技 {ctx.learning}・問い {ctx.last_q}）でフィールドと判定した（位置 {x.map_id} "
                             f"({x.x},{x.y}) 一致 {x.score:.2f}）")
                if ctx.in_battle == "wild" and ctx.mon:
                    # 捕まえたと見込むのはボールを投げたときだけ（投げずに終わった = 相手が逃げた・倒した）
                    guess = "fled" if ctx.fled else ("caught" if ctx.catching and ctx.throws else
                                                     ("escaped" if ctx.catching else "defeated"))
                    res = ctx.result or guess
                    if ctx.result and ctx.result != guess:
                        self.log(f"  文で確かめた結果 {ctx.result}（入力からの見込みは {guess}）")
                    self.wild_log[-1]["result"] = res
                    ctx.mon["seen"] = sorted(x for x in ctx.seen if x)
                    if self.on_wild_result:
                        self.on_wild_result(ctx.mon["species"], res, ctx.mon)
                if ctx.in_battle:
                    try:
                        self.movelog.battle_end(ctx.result or (res if ctx.in_battle == "wild" and ctx.mon else None))
                    except Exception:
                        pass
                    self._pp_pending = None
                if ctx.in_battle and self.on_battle_end:
                    opp = list(ctx.trainer_seen) if ctx.in_battle != "wild" else ([ctx.mon["species"]] if ctx.mon else [])
                    self.on_battle_end(ctx.in_battle, sorted(x for x in ctx.seen if x), opp)
                if ctx.in_battle:
                    self._clear_volatile()          # 混乱・メロメロは戦闘が終わると治る
                    # トレーナーに見つかると主人公はその人の方を向く。向きを覚えたままだと、次に調べる所へ向き直さずに
                    # A を押してしまう（2026-12-09 シルフ 7F: 扉の前でしたっぱと戦ったあと、扉ではなくしたっぱに話しかけた）
                    self.facing = None
                ctx.last_ui, ctx.in_battle, ctx.mon, ctx.fled, ctx.avoid = None, None, None, False, False
                ctx.catching, ctx.throws, ctx.weaken, ctx.switched, ctx.training = False, 0, 0, False, False
                ctx.train_turns, ctx.switch_mt, ctx.wild_decided = 0, 0.0, None
                ctx.order, ctx.tactic_switches, ctx.benched = None, 0, set()
                ctx.seen = set()
                self._save_hp()
                if self.status_bad and not getattr(self, "_status_logged", False):
                    self._status_logged = True          # 回復するまで1回だけ出す（フィールドに戻るたびに出ていた）
                    self.log("  自分のポケモンが状態異常になった（文で確認）。回復が要る")
                ctx.text_species, ctx.result, ctx.last_q, ctx.evo, ctx.evo_uid, ctx.evo_done, ctx.learning = None, None, None, None, None, None, None
                key = (x.map_id, x.x, x.y)
                # 予定の位置でマスに揃って止まっていれば、1回の確認で次へ進む（曲がり角で止まる時間を短くする）
                fast = settle_s <= 0 and expect is not None and key == tuple(expect) and ctx.ui == ui_start and last is None
                if (expect is not None and expect[0] != key[0] and self._on_warp_tile(key)
                        and warp_wait < WARP_WAIT_MAX):
                    # ワープの床に乗った直後は、画面が暗くなるまで少し間がある。その間に読んだ元のマップの位置で
                    # 確定すると、次の入力がワープの先で効いて往復する（2026-12-09 シルフ 5F ⇄ 9F）。マップが変わるまで待つ
                    warp_wait += 1
                    last = None
                    self.sleep(0.15)
                    continue
                if fast or (key == last and (settle_s <= 0 or clock() - since >= settle_s)):
                    if self.on_bike and (self.pos is None or key[0] != self.pos[0]) and not self._bike_map(key[0]):
                        self.on_bike = False
                        self.log(f"  自転車に乗れない {key[0]} に入ったので、降りたとみなす")
                    self.pos = key
                    if key[0] not in self.visited_maps:
                        self.visited_maps.append(key[0])
                    return key
                if key != last:
                    last, since = key, clock()
                self.sleep(0.12 if settle_s <= 0 else 0.25)
                continue
            last = None
            if kind == "unknown" and ctx.in_battle:
                unknown += 1
                if unknown in (4, 8, 30) and ctx.in_battle in ("wild", "trainer") and not self.static_catch and not self.dry_run:
                    # 倒れたあと逃げようとして逃げられず、手持ち画面が開いた（「にげられない!」のあと）
                    from recognition import menus, ocr
                    if menus.party_screen(ocr.sample_gba(self.src.frame(), off=(0, 0))):
                        self.log("  戦闘中に手持ち画面が開いている（倒れたあと）。次のポケモンを選ぶ")
                        self._send_out(ctx)
                        unknown = 0
                        continue
                if unknown > 120:
                    raise Stop("戦闘中に判定できない画面が続く")
                self.handle_ui(kind, x, ctx)
                continue
            if kind == "unknown" and ctx.forget_slot is not None:
                # 技を忘れる画面（戦闘が終わったとみなしたあとのレベルアップ）。handle_ui が忘れる技を選ぶ
                self.handle_ui(kind, x, ctx)
                continue
            if kind == "unknown":
                unknown += 1
                if unknown in (6, 14) and self.last_gba is not None and not ctx.in_battle:
                    from recognition import menus
                    if menus.start_menu(self.last_gba):
                        # START メニューが開いたまま（手持ち画面を閉じたあとに残った。2026-12-06 実機で2回）。B で閉じる
                        self.log("  START メニューが開いたままなので B で閉じる")
                        self.press("B")
                        continue
                if unknown > 25:
                    raise Stop(f"画面が判定できない（位置推定 {x.map_id if x else '-'} {x.score if x else 0:.2f}）")
                self.sleep(0.15)
                continue
            unknown = 0
            if kind in ("battle", "battle_menu") and ctx.in_battle is None:
                # 戦闘の始まり。直前が会話（トレーナーの「勝負だ」など）ならトレーナー戦、フィールドから直接なら野生
                ctx.in_battle = "trainer" if (ctx.battle == "trainer" or ctx.last_ui == "dialog") else "wild"
                if ctx.in_battle == "wild" and self.pos and not encounter_species(self.pos[0]):
                    ctx.in_battle = "trainer"     # 野生が出ないマップの戦闘（トキワのおじいさんの捕獲の見本など）
                self.log(f"  戦闘開始（{'トレーナー' if ctx.in_battle == 'trainer' else '野生'}）")
                # 前の戦闘の相手の記録を消す（同じ Ctx で続けて戦うと、前のトレーナーの種類が残り、別の人とみなした。
                # 2026-12-09 タマムシジム: ビューティの マダツボミ を メアリー とみなし、勝った記録を取り違えた）
                ctx.trainer_seen, ctx.trainer_mon, ctx.trainer_id = [], None, None
                ctx.ball_only = False
                dbl.reset(ctx)
                ctx.what_do_mt = 0.0
                # 文の出来事に戦闘の識別子を付ける（同じ文が別の戦闘で出ても、別の出来事として扱う。次期開発指示 1.2）
                self._battle_seq = getattr(self, "_battle_seq", 0) + 1
                self.text.battle_id = f"{self.text.session_id}:b{self._battle_seq}"
                self.text.encounter_id = self.text.battle_id if ctx.in_battle == "wild" else None
            self.handle_ui(kind, x, ctx)
            if kind != "black":
                ctx.last_ui = kind
        raise Stop("フィールドに戻らない")

    def _check_trainer_mon(self, ctx):
        """トレーナー戦: 相手の HP 枠の名前で、いま出ている相手の種類を確かめる。文（〜を くりだした）と違えば名前枠に従う"""
        if self.dry_run:
            return              # 仮想ゲームの名前枠は描き直していない（check_wild と同じ）
        nb = opp_name(self.last_gba)
        if not nb:
            return
        cur = (ctx.trainer_mon or {}).get("species")
        if cur == nb["species"]:
            return
        if cur:
            self.log(f"  名前枠 {nb['name']}（{nb['species']}、一致度 {nb['score']}）と文の種類 {cur} が違う。名前枠に従う")
        ctx.trainer_mon = {"species": nb["species"], "name": nb["name"]}
        if nb["species"] not in ctx.trainer_seen:
            ctx.trainer_seen.append(nb["species"])
        try:
            self.tm.battle(phase="encounter", kind="trainer", opp={"species": nb["species"]},
                           src=f"名前枠（一致度 {nb['score']}）")
        except Exception:
            pass

    def check_wild(self, ctx=None):
        """野生の相手の種類と色違いを確かめる。色違い・判定できないときは止まる。
        「やせいの 〜が とびだしてきた」が読めていれば、種類はその文に従い、画像では色違いだけを見る"""
        # 位置がまだ分からない（戦闘中から始めた）ときは、指定されたマップ（--where）の出現表を使う
        mid = self.pos[0] if self.pos else self.home_map
        cands = encounter_species(mid) if mid else []
        ts = ctx.text_species if ctx is not None else None
        # 種類は文字で決める（2026-12-08 ユーザー「ポケモンの種類はOCRのほうが正確に判別できる」）:
        #   1) HP 枠の名前（いま出ている相手の名前。一覧との突き合わせ）
        #   2) 「やせいの 〜が とびだしてきた」の文
        #   3) どちらも読めないときだけ、出現表の種類の絵と突き合わせる
        # 絵は、決めた種類の通常色と色違いのどちらに近いか（色違いの判定）だけに使う
        # 仮想ゲームの戦闘画面は実機の撮影（ゼニガメ）の上に絵を貼ったもので、名前枠は描き直していないので読まない
        nb = None if self.dry_run else opp_name(self.last_gba)
        src_ = "画像"
        if nb:
            if ts and ts != nb["species"]:
                self.log(f"  名前枠 {nb['name']}（{nb['species']}、一致度 {nb['score']}）と文 {ts} が違う。名前枠に従う")
            elif cands and nb["species"] not in cands:
                self.log(f"  名前枠の種類 {nb['species']} はこのマップの出現表に無い（イベントの戦闘かもしれない）。名前枠に従う")
            cands, src_ = [nb["species"]], f"名前枠（一致度 {nb['score']}）"
        elif ts:
            if cands and ts not in cands:
                self.log(f"  文の種類 {ts} はこのマップの出現表に無い（読み違いかもしれない）。文に従う")
            cands, src_ = [ts], "文"
        r = self.mon.identify(self.last_gba, cands) if cands else {"species": "UNKNOWN", "shiny": None, "scores": {}}
        if len(cands) == 1 and r["species"] == "UNKNOWN" and r.get("scores"):
            # 種類は文字で決まっている。絵の一致が低い（暗転の途中など）ときも種類は文字に従い、色違いは不明のまま
            r = {**r, "species": cands[0]}
        r["species_src"] = src_
        r["gender"] = wild_gender(self.last_gba)
        r["caught_mark"] = caught_mark(self.last_gba)           # 図鑑に「捕まえた」と登録済みの印
        # 相手のレベル（枠の「Lv4」）。確からしさが低い・出現表の範囲の外なら使わない（暗くなりかけの画面で 8 と読み違えた）
        lv = opp_level(self.last_gba)
        rng = wild_level_range(r["species"], mid) if (mid and r["species"] != "UNKNOWN") else None
        if lv and lv[1] >= 0.9 and (rng is None or rng[0] <= lv[0] <= rng[1]):
            r["level"] = lv[0]
        elif lv:
            self.log(f"  相手のレベルを {lv[0]}（確からしさ {lv[1]}）と読んだが、出現表の範囲 {rng} と合わないので使わない")
            if lv[1] >= 0.95 and rng and (lv[0] > rng[1] + 2 or lv[0] < rng[0] - 2):
                r["level_mismatch"] = lv[0]
        rec = {"map": mid, "species": r["species"], "shiny": r["shiny"], "gender": r["gender"],
               "scores": {k: v for k, v in r["scores"].items() if max(v) > 0.4}}
        self.wild_log.append(rec)
        self.log(f"  野生: {r['species']}（{src_}）Lv{r.get('level', '?')} {({'M': '♂', 'F': '♀'}).get(r['gender'], '性別?')} 色違い={r['shiny']}"
                 f" 図鑑の印={({True: 'あり', False: 'なし'}).get(r['caught_mark'], '読めない')}")
        try:
            self.tm.battle(phase="encounter", kind="wild", opp=r, src=src_)
        except Exception:
            pass
        if r["shiny"] is True:
            raise Stop(f"色違いの {r['species']}！ 捕まえるため止まる（マスターボールは使わない）")
        if r["species"] == "UNKNOWN" or r["shiny"] is None:
            raise Stop(f"相手の種類か色違いかを判定できない（{rec}）。倒してしまわないよう止まる")
        return r

    # ---------- 移動 ----------
    def plan(self, goal, gs, allow_coord=()):
        mid, x, y = self.pos
        m = self.w.maps[mid]
        elev = int(m.elevation[y, x])
        self.temp_hidden = {k for k in self.temp_hidden if k[0] == mid}    # 切った木はマップを出ると戻る
        self.boulder_pos = {k: v for k, v in self.boulder_pos.items() if k[0] == mid}   # 動かした岩も戻る
        opened = {(m_, x_, y_) for f_, (m_, tiles) in FLAG_OPENS.items() if f_ in getattr(gs, "flags", set())
                  for x_, y_ in tiles}
        barrier = {(m_, x_, y_) for m_, (need, tiles) in TRAINER_BARRIERS.items()
                   if not all(t_ in getattr(gs, "defeated_trainers", set()) for t_ in need) for x_, y_ in tiles}
        # マップを読み込むたびの台本が setmetatile で閉じる・開くマス（シルフの扉・アジトの柵など。navigation/closures.py）
        from navigation import closures
        c_closed, c_open = closures.tiles_for(self.w, gs)
        barrier |= c_closed
        opened |= c_open
        allow_coord = set(allow_coord) | {t_ for f_, ts in FLAG_COORD_PASS.items() if f_ in getattr(gs, "flags", set()) for t_ in ts}
        # 通り抜けてよい座標イベント。ただし、その床そのものを踏みに行く手順（step_on）のときは足さない
        # （足すと隣の同じ床を通って先に起こし、予定と違うマスで止まった）
        passable = set(HARMLESS_COORD) | {t_ for f_, ts in TEXT_ONLY_COORD.items()
                                          if f_ in getattr(gs, "flags", set()) for t_ in ts}
        if tuple(goal) not in passable:
            allow_coord |= passable
        moved = {(m_, x_, y_) for (m_, _), (x_, y_) in self.boulder_pos.items()}
        # いてだきの洞窟 1F の薄い氷: 1 度踏むとひびが入り、もう 1 度踏むと割れて B1F へ落ちる（field_tasks.c
        # IcefallCaveIcePerStepCallback）。ひびはマップを出ると戻る（一時的な旗）。ひびの入ったマスは通らない
        if getattr(self, "_ice_map", None) != mid:
            self.cracked_ice = set()          # 別のマップへ出た（ひびは一時的な旗なので戻る）
            self._ice_map = mid
        opts = Options(npc_policy="state", game_state=gs, allow_coord=set(allow_coord),
                       blocked_tiles=set(self.blocked) | barrier | moved | self.cracked_ice,
                       hidden_npcs=set(self.temp_hidden) | set(self.boulder_pos), open_tiles=opened,
                       dynamic_warp=self.dynamic_warp)
        self.can_run = self.run_ok and "FLAG_SYS_B_DASH" in getattr(gs, "flags", set())
        flags = getattr(gs, "flags", set())
        cut = self.caps.cut or ("FLAG_BADGE02_GET" in flags and self.knows("MOVE_CUT"))
        # なみのり: ピンクバッジ（FLAG_BADGE05_GET）と、手持ちのだれかが覚えていること（field_move.c / FLDEFF_USE_SURF）
        surf = self.caps.surf or ("FLAG_BADGE05_GET" in flags and self.knows("MOVE_SURF"))
        smash = self.caps.rock_smash or ("FLAG_BADGE06_GET" in flags and self.knows("MOVE_ROCK_SMASH"))
        # たきのぼり: FLAG_BADGE07_GET と覚えていること（field_control_avatar.c: 北向きに波乗りして A）
        waterfall = getattr(self.caps, "waterfall", False) or ("FLAG_BADGE07_GET" in flags and self.knows("MOVE_WATERFALL"))
        caps = Caps(run=self.can_run, surf=surf, cut=cut, rock_smash=smash, waterfall=waterfall)
        r = find_route(self.w, State(mid, x, y, elev, bool(self.surfing)), goal[0], (goal[1], goal[2]), self.costs, caps, opts)
        try:
            # 停止時の保存（telemetry/dump.py）に残す最後の経路探索の要約
            steps = (r or {}).get("steps") or []
            self.last_plan = {"from": [mid, x, y], "goal": list(goal), "found": (r or {}).get("found"),
                              "cost": (r or {}).get("cost"), "reason": (r or {}).get("reason"), "n_steps": len(steps),
                              "head": steps[:12], "blocked": len(self.blocked), "caps": vars(caps)}
        except Exception:
            pass
        return r

    THIN_ICE = 0x26        # MB_THIN_ICE（いてだきの洞窟 1F）

    def _mark_thin_ice(self, before, now):
        """before から now へまっすぐ歩いた間の薄い氷のマスに、ひびが入ったと記録する（同じマップの中だけ）"""
        if not before or not now or before[0] != now[0]:
            return
        m = self.w.maps[now[0]]
        x0, y0, x1, y1 = before[1], before[2], now[1], now[2]
        if x0 != x1 and y0 != y1:
            return
        n = max(abs(x1 - x0), abs(y1 - y0))
        dx, dy = (x1 > x0) - (x1 < x0), (y1 > y0) - (y1 < y0)
        for i in range(1, n + 1):
            x, y = x0 + dx * i, y0 + dy * i
            if m.inside(x, y) and int(m.behavior[y, x]) == self.THIN_ICE:
                if not hasattr(self, "cracked_ice"):
                    self.cracked_ice = set()
                if (now[0], x, y) not in self.cracked_ice:
                    self.cracked_ice.add((now[0], x, y))
                    self.log(f"  薄い氷 ({x},{y}) にひびが入った（もう一度踏むと下の階へ落ちる）")

    def knows(self, move):
        """手持ちのだれかがその技を覚えているか（記録の技。仮想ゲームでは assume_moves も見る）"""
        if move in self.assume_moves:
            return True
        return any(move in (p_.get("moves") or []) for p_ in load_party())

    def can_fly(self, gs):
        """いま そらをとぶ を使えるか（オレンジバッジ・だれかが覚えている・外のマップ・波乗りしていない）"""
        from navigation import fly
        if not self.fly_ok or self.pos is None or self.surfing:
            return False
        if fly.FLY_BADGE not in getattr(gs, "flags", set()) or not self.knows("MOVE_FLY"):
            return False
        return fly.can_fly_from(self.w.maps[self.pos[0]].header)

    def plan_from(self, start, goal, gs, allow_coord=()):
        """start=(map,x,y) から探したときの経路（そらをとぶ の着地先からの見積もり用。いまの位置などは変えない）"""
        keep = (self.pos, set(self.temp_hidden), self.facing)
        try:
            self.pos = tuple(start)
            return self.plan(goal, gs, allow_coord)
        finally:
            self.pos, self.temp_hidden, self.facing = keep[0], keep[1], keep[2]

    def _outdoor_for_fly(self, goal, gs, allow_coord=()):
        """建物の中で歩く経路が無いとき（2026-12-13 シオンのポケモンセンターから 15ばんどうろ へ、いあいぎり の木で経路なし）、
        歩いて行ける とぶ の着地点（外）まで出る。そこで goto の続きが そらをとぶ を考える。出たら True"""
        from navigation import fly
        if not self.fly_ok or self.surfing or self.pos is None:
            return False
        if fly.FLY_BADGE not in getattr(gs, "flags", set()) or not self.knows("MOVE_FLY"):
            return False
        if fly.can_fly_from(self.w.maps[self.pos[0]].header):
            return False
        best = None
        for sec, land in fly.destinations(getattr(gs, "flags", set())):
            r = self.plan(land, gs)
            if r.get("found") and (best is None or r["cost"] < best[0]):
                best = (r["cost"], sec, land)
        if best is None:
            return False
        self.log(f"  建物の中から歩く経路が無い。外の {best[1]} まで出てから そらをとぶ を考える")
        return self.goto(best[2], gs)

    def maybe_fly(self, goal, gs, allow_coord=()):
        """歩くより とぶ ほうが速ければ、いちばん速くなる町へとぶ。とんだら True"""
        from navigation import fly
        if not self.can_fly(gs) or self.pos[0] == goal[0]:
            return False
        walk = self.plan(goal, gs, allow_coord)
        walk_cost = walk["cost"] if walk.get("found") else float("inf")
        if walk_cost <= fly.FLY_COST:
            return False
        best = None
        for sec, land in fly.destinations(getattr(gs, "flags", set())):
            if land[0] == self.pos[0]:
                continue
            r = self.plan_from(land, goal, gs, allow_coord)
            if r.get("found") and (best is None or r["cost"] < best[0]):
                best = (r["cost"], sec, land)
        if best is None or best[0] + fly.FLY_COST >= walk_cost:
            return False
        cost, sec, land = best
        start = fly.cursor_start(self.w.maps[self.pos[0]].header, self.pos[1], self.pos[2])
        moves = fly.cursor_moves(start, fly.cell(sec))
        self.log(f"  そらをとぶ: {sec} へ（歩くと {walk_cost:.0f}、とぶと {fly.FLY_COST:.0f}+{cost:.0f}。"
                 f"地図のカーソル {start}→{fly.cell(sec)} {moves}）")
        if self.dry_run:
            # 仮想ゲーム: 着地先へ移す（手持ちの画面・地図の操作は再現しない）
            if hasattr(self.src, "fly_to"):
                self.src.fly_to(*land)
            self.log("  （仮想ゲーム）とんだとみなす")
        elif self.fly_hook:
            self.fly_hook(moves, land)
        else:
            return False
        self.surfing = False
        self.on_bike = False          # とんだ先には歩いて降りる
        self.facing = None
        now = self.wait_field(Ctx(), prior=[land[0]], expect=land)
        if tuple(now[:3]) != tuple(land):
            self.log(f"  とんだ先が予定 {land} と違う（{now}）。その場から探し直す")
        return True

    def field_obstacle(self, step, gs):
        """経路の いあいぎり の木・いわくだき の岩を、向いて A → はい で消す（マップを出るまで消えたまま）"""
        d = step["dir"]
        mid, x, y = step["map_id"], step["x"], step["y"]
        self.face(d)
        self.press("A")
        self.wait_field(Ctx(answers=[True, True]), settle_s=self.event_settle)
        for n in self.w.maps[mid].npcs:
            if (n["x"], n["y"]) == (x, y):
                self.temp_hidden.add((mid, n["npc_index"]))
                sim = getattr(self.src, "sim", None)
                if sim is not None and sim.state.map_id == mid:
                    sim.dyn_hidden.add(n["npc_index"])      # 仮想ゲーム: 手持ちの技を知らないので、ここで消す
        self.log(f"  {('いあいぎり' if step['action'] == 'cut' else 'いわくだき')} で {x},{y} を通れるようにした")

    def surf_start(self, step):
        """水の方を向いて A →「なみのりを つかいますか？」に はい → 水の上へ（field_specials / FldEff_UseSurf）"""
        d = step["dir"]
        self.on_bike = False          # なみのりをすると自転車からは降りる（SetPlayerAvatarTransitionFlags SURFING）
        self.face(d)
        self.press("A")
        self.wait_field(Ctx(answers=[True]), settle_s=self.event_settle)
        target = (step["map_id"], step["x"], step["y"])
        if self.pos and tuple(self.pos) == target:
            self.surfing = True
            self.log(f"  なみのり で {target[1]},{target[2]} の水に入った")
        else:
            raise Stop(f"なみのり で水に入れなかった（いま {self.pos}、予定 {target}）")

    def waterfall_up(self, step):
        """波乗りで滝の下から北を向いて A →「たきのぼりを つかいますか？」に はい → 滝の上へ
        （field_control_avatar.c TryStartInteractionScript / EventScript_UseWaterfall）"""
        self.face("UP")
        self.press("A")
        target = (step["map_id"], step["x"], step["y"])
        self.wait_field(Ctx(answers=[True]), settle_s=self.event_settle, expect=target)
        if self.pos and tuple(self.pos) == target:
            self.surfing = True
            self.log(f"  たきのぼり で {target[1]},{target[2]} へ上った")
        else:
            raise Stop(f"たきのぼり で上れなかった（いま {self.pos}、予定 {target}）")

    def run_tile(self, step):
        """その1マスを走れるか（ランニングシューズがあり、マップが走るのを許し、床が走れない種類でない）。
        2026-12-08 ユーザーの指示: シューズ・自転車を手に入れたら、いちばん早い方法で移動する"""
        if not getattr(self, "can_run", False) or step["action"] not in ("walk", "run"):
            return False
        m = self.w.maps.get(step["map_id"])
        if m is None or not m.header.get("allow_running"):
            return False
        return not self.w.is_("IsRunningDisallowed", int(m.behavior[step["y"], step["x"]]))

    def _bike_map(self, mid):
        m = self.w.maps.get(mid)
        return bool(m is not None and m.header.get("allow_cycling")) and mid not in self.no_bike_maps

    def bike_tile(self, step):
        """その1マスを自転車で進めるか（乗っていて、マップが自転車を許し、床が自転車で通れない種類でない。
        走れない床 MB_RUNNING_DISALLOWED は自転車では壁になる: bike.c MetatileBehaviorForbidsBiking）"""
        if not self.on_bike or step["action"] not in ("walk", "run", "connection"):
            return False
        m = self.w.maps.get(step["map_id"])
        if m is None or not self._bike_map(step["map_id"]):
            return False
        return not self.w.is_("IsRunningDisallowed", int(m.behavior[step["y"], step["x"]]))

    def maybe_mount(self, moves, ctx):
        """自転車に乗れるマップで、この先しばらく自転車で進めるなら SELECT（登録した自転車）で乗る。
        2026-12-09 ユーザー「走れるフィールドでは走り以上のスピードで移動して」"""
        if not self.bike_ok or self.on_bike or self.surfing or self.dry_run or not self.pos:
            return False
        mid = self.pos[0]
        if not self._bike_map(mid):
            return False
        m = self.w.maps[mid]
        if self.w.is_("IsRunningDisallowed", int(m.behavior[self.pos[2], self.pos[1]])):
            return False
        n = 0
        for s_ in moves:
            if s_["action"] not in ("walk", "run", "connection"):
                break
            mm = self.w.maps.get(s_["map_id"])
            if mm is None or not self._bike_map(s_["map_id"]) or self.w.is_("IsRunningDisallowed", int(mm.behavior[s_["y"], s_["x"]])):
                break
            n += 1
        if n < BIKE_MOUNT_MIN:
            return False
        self.press("MINUS", ms=80)
        self.sleep(1.0)
        st = self.cls.classify(to_gba(self.src.frame()))
        if st.kind == "dialog":
            try:
                from recognition import ocr as _ocr
                t_ = _ocr.read_text(self.src.frame(), "dialog")[0].replace(" ", "")
            except Exception:
                t_ = ""
            if "とうろく" in t_ or "SELECT" in t_.upper():
                # 何も登録されていない（「SELECTボタンに とうろく できます」の類）。自転車は使わない
                self.log(f"  SELECT に何も登録されていなかった（{t_!r}）。自転車は使わずに進む")
                self.bike_ok = False
                self.wait_field(ctx, prior=[mid])
                return False
            # 「ここでは つかえません」など。閉じて、このマップでは乗らない
            self.log(f"  {mid} では自転車に乗れなかった（文 {t_!r}）。このマップでは乗らない")
            self.no_bike_maps.add(mid)
            self.wait_field(ctx, prior=[mid])
            return False
        self.on_bike = True
        self.bike_short = 0
        self.log(f"  自転車に乗る（この先 {n} マス自転車で進む）")
        return True

    def goto(self, goal, gs, ctx=None, allow_coord=(), stop_on_ui=False):
        """goal=(map,x,y) まで1歩ずつ進む。着いたら True。
        stop_on_ui=True なら、途中で会話・イベントが起きた時点で False を返す（踏むと起きるイベントが目的のとき）"""
        ctx = ctx or Ctx()
        stuck = 0
        if self.pos is None:
            # 最初の位置推定。ポケモンセンターのように同じ見た目のマップがあるので、目的地のマップを先に調べる
            self.wait_field(ctx, prior=[goal[0]])
        flew = False
        chain_fail = 0             # 続けて歩いて予定の所へ着けなかった回数（戦闘・会話を挟まずに続いた分）
        misses = 0                 # この移動で、予定と違う所に着いた回数（多いと 1 マスずつの短い押しに切り替える）
        ui_c = ctx.ui
        for _ in range(self.max_steps):
            if tuple(self.pos) == tuple(goal):
                self.tm.set(route=None)
                return True
            if not flew and not stop_on_ui and self.pos[0] != goal[0] and self.can_fly(gs):
                # 外のマップに出た最初の 1 回だけ考える（建物の中からは とべない。出口を出たところで決める）。
                # 1 回の goto で とぶ のは 1 回まで（行ったり来たりしない）
                flew = True
                try:
                    if self.maybe_fly(goal, gs, allow_coord):
                        continue
                except Stop as e:
                    self.log(f"  そらをとぶ を使えなかった（{e}）。歩いて行く")
                    self.fly_ok = False
            self._auto_flash()
            r = self.plan(goal, gs, allow_coord)
            if not r.get("found") and not flew and not stop_on_ui and self._outdoor_for_fly(goal, gs, allow_coord):
                continue
            if not r.get("found"):
                raise Stop(f"経路なし {self.pos} → {goal}: {r.get('reason')} {r.get('blocking_npc_candidates', '')}")
            moves = [s for s in r["steps"] if s["dir"]]
            try:
                # デバッグ表示のミニマップに、いまのマップの中の予定の経路を出す（先の 150 マスまで）
                self.tm.set(route={"goal": list(goal), "map": self.pos[0],
                                   "steps": [[s_["x"], s_["y"]] for s_ in moves[:150] if s_.get("map_id") == self.pos[0]]})
            except Exception:
                pass
            d = moves[0]["dir"]
            if moves[0]["action"] in ("cut", "smash"):
                self.field_obstacle(moves[0], gs)
                continue
            if moves[0]["action"] == "surf_start":
                self.surf_start(moves[0])
                continue
            if moves[0]["action"] == "waterfall":
                self.waterfall_up(moves[0])
                continue
            if moves[0]["action"] in ("walk", "run", "connection") and self.maybe_mount(moves, ctx):
                continue
            if self.on_bike and moves[0]["action"] in ("walk", "run", "connection") and not self.bike_tile(moves[0])                     and moves[0]["map_id"] == self.pos[0]:
                # 次のマスは自転車では通れない（走れない床）。SELECT で降りる
                self.press("MINUS", ms=80)
                self.sleep(0.8)
                self.on_bike = False
                self.log("  自転車では通れない床なので降りる")
            if self.chain_ok and self.facing == d and not self.surfing and chain_fail < 2 and misses < 3:
                # なみのりは速さが違うので1マスずつ。続けて歩いて予定の所へ 2 回続けて着けなかったら、この goto の間は
                # 1 マスずつ確かめる（2026-12-09 シルフ 7F: 閉じた扉に当たって元の所へ戻り、同じ続けて歩くのを延々と繰り返した）
                self._chain_miss = False
                res = self._walk_chain(moves, ctx, stop_on_ui)
                chain_fail = chain_fail + 1 if self._chain_miss and ctx.ui == ui_c else 0
                ui_c = ctx.ui
                if res == "ui_stop":
                    return False
                if res == "ok":
                    stuck = 0
                    continue
                if res == "heal":
                    self.heal_on_the_way(gs)
                    continue
                # single / stuck: 下の1歩ずつの処理（閉ループ）で進む・確かめる
            # 同じ方向に続く普通の歩き（ワープ・段差は含めない）をまとめて長押しする
            n = 0
            for s_ in moves[:self.max_hold]:
                if s_["dir"] != d or s_["action"] not in ("walk", "run", "connection"):
                    break
                n += 1
            n = max(1, n) if moves[0]["action"] in ("walk", "run", "connection") and not self.surfing else 1
            if n > 1 and self.on_bike and not self.bike_tile(moves[0]):
                n = 1          # 自転車で通れない床（MB_RUNNING_DISALLOWED）: 押しても進めない。1 マスずつ確かめる
            if n > 1 and self.chain_ok and self.facing != d and (self.run_tile(moves[0]) or self.bike_tile(moves[0])):
                # 走れる所で向きが違う: 向き変え＋1マスだけ押し、残りは次の回に B を押しながらの一続きの入力（走り）で進む。
                # 以前はここで最大 8 マスを歩きの速さで長押ししていた（2026-12-09 ユーザー「走れるフィールドでは走り以上のスピードで」）
                n = 1
            safe = misses >= 3
            if safe:
                n = 1          # 予定と違う所に何度も着いた: 自転車か歩きかの思い込みが違うかもしれない。1 マスずつ短く押す
            step = moves[n - 1]
            expect = (step["map_id"], step["x"], step["y"])
            before = tuple(self.pos)
            if safe:
                # 向きが合っていれば、短い押しは歩きでも自転車でも 1 マス（向きが違えば向きだけ変わり、次の押しで進む）
                ms = 50
            elif n == 1 and self.on_bike:
                # 自転車は止まっていても向きを変えずにすぐ進み、1 マス 6 フレーム（約 100ms）。160ms 押すと 2 マス進んで
                # 行き過ぎ、前後を往復し続けた（2026-12-09 実機 9ばんどうろ）。1 マスより短く押す
                ms = 50
            elif n == 1:
                ms = 80 if self.facing == d else 160     # 向きが違うときは長めに押す（向き変更＋1歩）
            elif self.on_bike and self.bike_tile(moves[0]):
                # 自転車の長押し: 1 マス 6 フレーム（約 100ms）。前は歩きの長さ（1 マス 267ms）で押していて、
                # 8 マスのつもりで 20 マス進んだ（2026-12-09 実機 ハナダ。logs/move_calib.jsonl の実測 2076ms で 20 マス）。
                # 自転車は向きを変えずにすぐ進むので、向きの分は足さない。最後のマスの真ん中で離す
                ms = max(50, round((n - 0.5) * BIKE_EXACT))
            else:
                # n マス分より少し短く押す（離した時点で歩き始めた1マスは最後まで進むので、行き過ぎない）
                ms = hold_ms(n, d, self.facing)
            self.press(d, ms=ms)
            ui0 = ctx.ui
            now = self.wait_field(ctx, prior=[expect[0]], expect=expect)
            if not self.dry_run and ctx.ui == ui0 and now[0] == before[0]:
                # 押した長さと進んだマス数を残す（歩き・走り・自転車ごとに押す長さを実測で合わせるため。
                # 2026-12-09 ユーザー「入力と反映のズレを考慮すれば、目的のマスを通り過ぎるのが減るのでは」）
                try:
                    with open(LOGS_DIR / "move_calib.jsonl", "a", encoding="utf-8") as f_:
                        f_.write(json.dumps({"t": time.strftime("%Y-%m-%d %H:%M:%S"), "map": now[0], "dir": d, "ms": ms,
                                             "planned": n, "moved": abs(now[1] - before[1]) + abs(now[2] - before[2]),
                                             "bike": bool(self.on_bike), "facing_known": self.facing == d,
                                             "safe": bool(safe)}, ensure_ascii=False))
                        f_.write(chr(10))
                except OSError:
                    pass
            self._mark_thin_ice(before, now)
            # 途中で戦闘・会話が起きたら向きは分からない（トレーナーに見つかるとその人の方を向く）
            self.facing = d if ctx.ui == ui0 else None
            if now == expect:
                stuck = 0
                self._miss_hist = []
                self.surfing = bool(step.get("surf"))      # 水の上を進んだ・陸に上がった（surf_stop）・ワープした
            elif now != before:
                stuck = 0
                misses += 1
                self.log(f"  予定 {expect} と違う位置 {now}。その場から探し直す"
                         + ("（このあとは 1 マスずつ短く押す）" if misses == 3 else ""))
                if ctx.ui == ui0 and not ctx.in_battle:
                    self.check_stop_request()      # フィールド・戦闘外（移動の途中でも、予約があれば止まる）
                moved_ = abs(now[1] - before[1]) + abs(now[2] - before[2]) if now[0] == before[0] else 0
                if not self.on_bike and n > 1 and moved_ >= 2 * n + 3:
                    # 歩きの長押しで、予定の倍より大きく進んだ: 実は自転車に乗っている（降りたとみなしたのが違った。
                    # 2026-12-09 実機 タマムシ: 自転車のまま歩きの長さで押し、13 マス行き過ぎて往復し続けた）
                    self.log(f"  {n} マスのつもりが {moved_} マス進んだ。自転車に乗っているとみなす")
                    self.on_bike = True
                    self.no_bike_maps.discard(now[0])
                    self.bike_short = 0
                hist_ = getattr(self, "_miss_hist", [])[-7:] + [(expect, now)]
                self._miss_hist = hist_
                if hist_.count(hist_[-1]) >= 3 and not self.on_bike:
                    raise Stop(f"同じ所を行き来している（予定 {expect} → いつも {now}）。押し方と位置の読みが合っていない")
                if self.on_bike and len(hist_) >= 3 and hist_.count(hist_[-1]) >= 2:
                    # 同じ所を行き過ぎて往復している: 自転車を降りて歩く
                    self.log("  自転車で行き過ぎて往復している。降りて歩く")
                    self.press("MINUS")
                    self.sleep(0.6)
                    self.on_bike = False
                    self.no_bike_maps.add(now[0])
            elif ctx.ui > ui0:
                stuck = 0          # 動かなかったが、会話・イベントが起きた（看板など）
            if stop_on_ui and ctx.ui > ui0:
                return False
            if ctx.ui > ui0 and not self.healing and self.needs_heal():
                self.log(f"  {self.heal_reason()}。回復しに行く")
                self.heal_on_the_way(gs)
            elif now == before and ctx.ui <= ui0:
                # 動けず、会話も起きなかったときだけ数える（以前は歩けた回のあとにも 1 増えていて、1 回押しが効かなかった
                # だけで「ふさがっている」としていた）
                stuck += 1
                if stuck == 2:
                    # 2回押しても進めない。イベントの直後などで短い入力が効かないことがある（2026-12-09 実機: サントアンヌ号で
                    # 船乗りに勝った直後・船長室を出た直後に、何もないマスへ進めず止まった）。長く押してもう一度試す
                    self.log(f"  {before} から {d} へ進めない。長く押してもう一度試す")
                    self.press(d, ms=400)
                    now = self.wait_field(ctx, prior=[expect[0]], expect=expect)
                    if now != before:
                        stuck = 0
                        if now[0] != before[0]:
                            self.blocked = {b for b in self.blocked if b[0] == now[0]}
                        continue
                    stuck += 1
                if stuck >= 3:
                    # 長く押しても進めない: そのマスに何か（NPC など）がいるとみなし、避けて探し直す
                    tgt = expect if expect[0] == before[0] else None
                    if tgt is None or tgt in self.blocked or len(self.blocked) > 30:
                        raise Stop(f"{before} から {d} へ進めない")
                    self.blocked.add(tgt)
                    self.log(f"  {tgt} に進めない。ふさがっているとみなして探し直す")
                    stuck = 0
            if now[0] != before[0]:
                self.blocked = {b for b in self.blocked if b[0] == now[0]}
                # ワープで着いた直後は、画面が明るくなり終わるまで入力が効かない（シルフ 9F で着いてすぐの 1 歩が効かず、
                # 「進めない」として長く押した入力がもう一度ワープの床に乗せた）
                self.sleep(WARP_ARRIVE_S)
        raise Stop("歩数の上限")

    def _walk_chain(self, moves, ctx, stop_on_ui):
        """経路の先頭から、普通の歩き・マップの接続だけが続く区間を、離さずに一続きの入力として予約して歩く。
        曲がり角でも止まらない（方向の切り替えは最後の1マスの途中で行い、ゲームは歩きながら次の方向へ進む）。
        歩いている間は画面の種類だけを見張り、戦闘・会話などが始まったら残りの入力を取り消す。
        ドア・段差の手前で区切り、最後に位置を確かめる。戻り値 ok / stuck / ui_stop"""
        segs, tiles = [], 0
        for s_ in moves:
            if s_["action"] not in ("walk", "run", "connection") or tiles >= MAX_CHAIN:
                break
            if self.on_bike and not self.bike_tile(s_):
                break                       # 自転車では通れない床の手前で区切る
            run = "bike" if self.on_bike else self.run_tile(s_)
            if segs and segs[-1][0] == s_["dir"] and segs[-1][2] == run:
                segs[-1][1] += 1
            else:
                segs.append([s_["dir"], 1, run])
            tiles += 1
        if tiles < 2:
            return "single"
        # 区間の終わりの時刻（走るマスは 8 フレーム、歩くマスは 16 フレーム）。切り替えは最後の1マスの真ん中
        holds, t_tiles, t_prev = [], 0.0, 0.0
        for i, (d, n, run) in enumerate(segs):
            per = BIKE_EXACT if run == "bike" else (RUN_EXACT if run else STEP_EXACT)
            t_tiles += n * per
            t_end = t_tiles - per / 2
            holds.append(((d, "B") if run is True else (d,), round(t_end) - round(t_prev)))
            t_prev = t_end
        step = moves[tiles - 1]
        expect = (step["map_id"], step["x"], step["y"])
        before = tuple(self.pos)
        ui0 = ctx.ui
        self.trace.append("chain:" + ",".join(f"{d}{n}{'b' if run == 'bike' else ('r' if run else '')}" for d, n, run in segs))
        self.pad.queue_holds(holds)
        try:
            # 入力の表示（デバッグ表示）にも送る。押し続ける入力は順に押されるので、始まるまでの時間を付ける
            t0 = 0
            for btns, ms_ in holds:
                for b in btns:
                    # 続けて歩く最初の入力（向きは合っている）で、押してから画面が動き出すまでを測る（入力遅延の常時計測）
                    self.tm.input(b, ms_, kind="hold", note="移動", delay=t0, probe=(t0 == 0 and b != "B"))
                t0 += ms_
        except Exception:
            pass
        # 歩いている間の見張り
        while self.pad.busy():
            gba = to_gba(self.src.frame())
            st = self.cls.classify(gba)
            if st.kind not in ("field_or_other",):
                self.pad.cancel()
                self.log(f"  歩く途中で {st.kind}。残りの入力を取り消す")
                break
            self.sleep(0.03)
        now = self.wait_field(ctx, prior=[expect[0]], expect=expect)
        self.facing = segs[-1][0] if now == expect and ctx.ui == ui0 else None
        if now != expect:
            self._chain_miss = True
            self.log(f"  続けて歩いた結果 {now}（予定 {expect}）。その場から探し直す")
            if self.on_bike and any(sg[2] == "bike" for sg in segs) and ctx.ui == ui0 and now[0] == before[0]:
                # 自転車の速さで押したのに、半分も進まなかった: 実は乗っていない（降りた・乗れていない）とみなす
                done = next((i + 1 for i, s_ in enumerate(moves[:tiles]) if (s_["map_id"], s_["x"], s_["y"]) == now), 0)
                if done < tiles * 0.55:
                    self.bike_short += 1
                    if self.bike_short >= 2:
                        self.log(f"  自転車の速さで進まない（{done}/{tiles} マス）。乗っていないとみなす")
                        self.on_bike = False
                        self.bike_short = 0
        elif self.on_bike:
            self.bike_short = 0
        if now[0] != before[0]:
            self.blocked = {b for b in self.blocked if b[0] == now[0]}
            self.sleep(WARP_ARRIVE_S)
        if stop_on_ui and ctx.ui > ui0:
            return "ui_stop"
        if ctx.ui > ui0 and not self.healing and self.needs_heal():
            self.log(f"  {self.heal_reason()}。回復しに行く")
            return "heal"
        if now == before and ctx.ui == ui0:
            return "stuck"
        return "ok"

    # ---------- HP・PP ----------
    def _load_pp(self):
        """手持ちの各ポケモンの技の残りPP（party.json の pp。無ければ分からない）"""
        return {uid_of(p_): list(p_["pp"]) for p_ in load_party() if p_.get("pp")}

    def hp_path(self):
        return LOGS_DIR / "party_hp.json"

    def _load_hp(self):
        """前の起動で残した手持ちの HP・状態異常（logs/party_hp.json）。手持ちの顔ぶれが同じときだけ使う。
        2026-12-09 起動のたびに「記録が無い」として遠くのポケモンセンターへ戻っていた"""
        if self.dry_run:
            return
        try:
            d = json.loads(self.hp_path().read_text(encoding="utf-8"))
        except Exception:
            return
        uids = sorted(uid_of(p_) for p_ in load_party())
        if sorted(d.get("party") or []) != uids:
            return
        self.member_hp = {k: float(v) for k, v in (d.get("member_hp") or {}).items() if k in uids}
        self.conds = {k: list(v) for k, v in (d.get("conds") or {}).items() if k in uids}
        self.status_bad = bool(d.get("status_bad"))
        if d.get("last_hp") is not None:
            self.last_hp = float(d["last_hp"])

    def _save_hp(self):
        if self.dry_run:
            return
        try:
            self.hp_path().write_text(json.dumps({
                "party": sorted(uid_of(p_) for p_ in load_party()), "member_hp": self.member_hp,
                "conds": getattr(self, "conds", {}), "status_bad": self.status_bad, "last_hp": self.last_hp,
                "t": time.strftime("%Y-%m-%d %H:%M:%S")}, ensure_ascii=False, indent=1), encoding="utf-8")
        except Exception:
            pass

    def _save_pp(self):
        self._save_hp()
        if self.dry_run:
            return
        party = load_party()
        for p_ in party:
            if uid_of(p_) in self.pp:
                p_["pp"] = self.pp[uid_of(p_)]
        save_party(party)

    def _use_pp(self, species, idx):
        """技を選んだ分だけ残りPPを1減らす（実際に出なかったときも減らすので、記録は実際より少なめ＝早めに回復する側）"""
        pp = self.pp.get(species)
        if not pp or idx >= len(pp):
            return None
        pp[idx] = max(0, pp[idx] - 1)
        self.move_use[(species, idx)] = self.move_use.get((species, idx), 0) + 1
        self._save_pp()
        return pp[idx]

    def _healed(self):
        """ポケモンセンターで回復した: HP とすべての技のPPを最大に戻す"""
        self.last_hp = 1.0
        self.status_bad = False
        self._status_logged = False
        self.member_hp = {uid_of(p_): 1.0 for p_ in load_party()}
        self.conds = {}
        self.move_use = {}
        mv = moves_data()
        self.pp = {uid_of(p_): [mv.get(m, {}).get("pp") or 0 for m in p_["moves"]] for p_ in load_party()}
        self._save_pp()

    def main_pp(self):
        """先頭のポケモンの主力の攻撃技の (技, 残りPP)。分からなければ (None, None)。
        主力 = 回復してから実際に最も多く選んだ攻撃技。まだ使っていなければ 威力×タイプ一致 が最大の技。
        （以前は威力だけで決めていて、メタルクロー（50）を主力とみなし、実際に使うひのこ（40、タイプ一致）のPPが0になっても回復しなかった）"""
        party = load_party()
        if not party:
            return None, None
        main = self._main()
        lead = next((p_ for p_ in party if uid_of(p_) == main), party[0])
        pp = self.pp.get(uid_of(lead))
        if not pp:
            return None, None
        mv = moves_data()
        from battle import data as bdata
        types = bdata.species().get(lead["species"], {}).get("types", ())
        dmg = []
        for i, m in enumerate(lead["moves"]):
            d = mv.get(m, {})
            if i >= len(pp) or not d.get("power"):
                continue
            stab = 1.5 if d.get("type") in types else 1.0
            dmg.append((self.move_use.get((uid_of(lead), i), 0), d["power"] * stab, i, m))
        if not dmg:
            return None, None
        _, val, i, m = max(dmg)
        left = pp[i]
        if left is not None and left <= self.pp_low and (mv.get(m, {}).get("pp") or 99) <= 10:
            # 最大 PP の少ない技（メガトンキック 5）が主力のときは、PP が少なくなっても、半分以上の強さの攻撃技の PP が
            # 残っていれば、それを主力とみなす
            # （2026-12-09 実機: PP 5 のメガトンキックが 2 になるたびに、25ばんどうろからハナダへ回復しに戻っていた）
            alt = [(pp[j] or 0, j, mm) for _, v, j, mm in dmg
                   if j != i and v >= val * 0.5 and pp[j] is not None and pp[j] > self.pp_low]
            if alt:
                _, j, mm = max(alt)
                return mm, pp[j]
        return m, left

    def needs_heal(self):
        """HPが少ない、または主力の技のPPが残り少ない（相手を倒せなくなる前に回復する）"""
        if self.last_hp is not None and self.last_hp < self.heal_hp:
            return True
        if any(v < self.heal_hp for v in self.member_hp.values()):
            return True
        if self.status_bad:
            return True
        _, left = self.main_pp()
        if left is not None and left <= self.pp_low:
            return True
        _, lead_left = self.lead_pp()
        return lead_left is not None and lead_left <= self.pp_low

    def _item_fix_ok(self):
        """回復が要る理由が、道具で直せるもの（HP・だれのか分かっている状態異常）だけか。
        PP が少ない・倒れたポケモンがいる・だれの状態異常か分からない なら False（ポケモンセンターへ）"""
        _, left = self.main_pp()
        if left is not None and left <= self.pp_low:
            return False
        _, lead_left = self.lead_pp()
        if lead_left is not None and lead_left <= self.pp_low:
            return False
        if any(v is not None and v <= 0 for v in self.member_hp.values()):
            return False
        if self.status_bad and not any(_status_code(c) for c in getattr(self, "conds", {}).values()):
            return False
        return True

    def balance_skip_heal(self):
        """均等なレベル上げの途中で、回復が要る理由が「先頭の育てるポケモンの HP・PP」だけなら回復しに行かない。
        主に戦うポケモンの HP が半分以上・主力の PP が残っていて状態異常が無ければ、次の戦闘からは先頭から
        主に戦うポケモンへ入れ替えて戦う（入れ替えは相手の行動より先なので、先頭は攻撃を受けない）。
        2026-12-09 実機: オニスズメが自分で戦うたびに HP が減り、1〜2 戦ごとにハナダへ回復しに戻っていた"""
        if not self.balancing or self.status_bad:
            return False
        if getattr(self, "ace_train", False):
            # 任意コード実行の準備で育てるときは、育てるポケモンに経験値をまるごと渡したいので、HP が減ったら回復しに行く
            # （2026-12-10 実機: HP の減ったバリヤードの代わりにリザードンが毎回戦い、経験値が半分になっていた）
            return False
        party = load_party()
        if not party:
            return False
        lead, main = uid_of(party[0]), self._main()
        if main == lead or self.member_hp.get(main) is None or self.member_hp[main] < self.heal_hp:
            return False
        if any(v < self.heal_hp for k, v in self.member_hp.items() if k not in (lead,) and v > 0):
            return False
        _, left = self.main_pp()
        return not (left is not None and left <= self.pp_low)

    def lead_pp(self):
        """手持ちの先頭（自分で戦って育てるポケモン。トランセルなど）の、攻撃技の残りPPの合計。(種類, 合計)。
        攻撃技を持たない・記録が無ければ (種類, None)（回復しても戦えないので、これでは回復しない）。
        2026-12-06: トランセルのたいあたりが PP 0 になり、いとをはくだけで 8 ターン戦っては逃げていた（リザードの PP しか見ていなかった）"""
        party = load_party()
        if not party:
            return None, None
        lead = party[0]
        pp = self.pp.get(uid_of(lead))
        if not pp:
            return uid_of(lead), None
        mv = moves_data()
        dmg = [pp[i] for i, m in enumerate(lead["moves"]) if i < len(pp) and mv.get(m, {}).get("power")]
        return uid_of(lead), (sum(x or 0 for x in dmg) if dmg else None)

    def heal_reason(self):
        if self.last_hp is not None and self.last_hp < self.heal_hp:
            return f"HP {self.last_hp:.0%}"
        low = {k: v for k, v in self.member_hp.items() if v < self.heal_hp}
        if low:
            return "HP " + "・".join(f"{k} {v:.0%}" for k, v in low.items())
        if self.status_bad:
            return "状態異常（まひ・どく など）"
        m, left = self.main_pp()
        if left is not None and left <= self.pp_low:
            return f"{m} の残りPP {left}"
        ls, ll = self.lead_pp()
        return f"先頭の {ls} の攻撃技の残りPP {ll}"

    def heal_on_the_way(self, gs):
        """移動の途中（戦闘のあと）の回復。回復できる所へ行けなくても、HP が 3 割以上あれば進む
        （ロケット団アジトの奥はエレベーターでしか出入りできない。2026-12-08 B1F で止まった）"""
        if self.pos and self.pos[0].startswith("MAP_SAFARI_ZONE"):
            # サファリゾーンの野生戦はボールを投げるだけで、手持ちは戦わない（2026-12-13 EAST で回復の所が無く止まった）
            self.log("  サファリゾーンの中なので回復しないで進む")
            return
        try:
            self.heal(gs)
        except Stop as e:
            if self.last_hp is None or self.last_hp < 0.3 or "回復できるポケモンセンターが見つからない" not in str(e):
                raise
            self.log(f"  {e}。HP {self.last_hp:.0%} あるので、このまま進む")

    def heal(self, gs):
        """いちばん近いポケモンセンターで回復する（全滅しないことを最優先）"""
        self.healing = True
        try:
            best = None
            near = {self.pos[0]} | set(self.graph.get(self.pos[0], ()))
            tried = set()
            # マップグラフで3つ先まで広げて探す。無ければ8つ先まで（ロケット団アジトの奥など）
            for hops in range(1, 8):
                near |= {n for m in list(near) for n in self.graph.get(m, ())}
                if hops < 3:
                    continue
                for mid, (x, y) in self.nurses.items():
                    if mid not in near or mid in tried:
                        continue
                    tried.add(mid)
                    r = self.plan((mid, x, y), gs)
                    if r.get("found") and (best is None or r["cost"] < best[0]):
                        best = (r["cost"], (mid, x, y))
                if best is not None:
                    break
            # 出るとやり直しになるマップ（チャンピオンロード: 23ばんどうろに出ると OnTransition が岩のスイッチの変数を 0 に戻す。
            # 2026-12-13 仮想ゲームで回復に出て入り直し、開けた岩の壁が閉じて「経路なし」になった）では、センターより道具を先に使う
            stay = self.pos[0] in RESET_ON_EXIT_MAPS
            if stay and self.dry_run and self._item_fix_ok():
                self._healed()
                self.log("  （仮想ゲーム）出るとやり直しになるマップなので、回復の道具で回復したとみなす")
                return
            if self.item_hook and not self.dry_run and self._item_fix_ok() and (stay or best is None or best[0] >= self.item_walk_min):
                # 2026-12-09 ユーザー「傷薬とかの回復アイテムを適宜買ったり使ったりして」: 遠いときは道具で回復する
                try:
                    if self.item_hook():
                        self.log(f"  回復の道具で回復した（ポケモンセンターまで {best[0] if best else '?'}）。センターへは行かない")
                        return
                except Exception as e_:
                    self.log(f"  回復の道具を使えなかった: {e_}。ポケモンセンターへ行く")
            if best is None:
                raise Stop(f"HPが少ないが、近くに回復できるポケモンセンターが見つからない（{self.pos}）")
            goal = best[1]
            self.log(f"  回復: {goal[0]}")
            self.goto(goal, gs, Ctx())
            for attempt in range(3):
                # 看護師の「あずかりますか？」に はい と答えたことを確かめる。
                # 話しかけてから会話が出るまで間があるので、フィールドが続くのを待つ（以前はここで待たず、
                # 回復したと見なしたまま、出てきた問いを次の移動の B（いいえ）で閉じていた）
                ctx = Ctx(answers=[True])
                if attempt:
                    self.facing = None          # 向きが分からなくなっているとみなして、押し直す
                self.face("UP")
                self.press("A")
                self.wait_field(ctx, settle_s=max(self.event_settle, 1.5) if not self.dry_run else 0.0)
                if any(e.get("answer") == "はい" for e in ctx.log):
                    self._healed()
                    self.log("  回復した（HP・PP とも満タンとみなす）")
                    if self.shop_hook and not self.dry_run:
                        try:
                            self.shop_hook(goal[0], gs)
                        except Stop:
                            raise
                        except Exception as e_:
                            self.log(f"  回復の道具を買えなかった: {e_!r}")
                    return
                self.log(f"  看護師に話しかけられなかった（{attempt + 1}回目）。やり直す")
                self.goto(goal, gs, Ctx())
            raise Stop("ポケモンセンターで回復できない（看護師に話しかけられない）")
        finally:
            self.healing = False

    def face(self, d):
        if self.facing != d:
            self.press(d, ms=50)       # 短く押して向きだけ変える
            self.facing = d

    # ---------- 手順 ----------
    def _defer_rng(self, op):
        from common.paths import DATA
        p = DATA / "story_replay" / "rng_pending.json"
        try:
            lst = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            lst = []
        key = op.get("script")
        if not any(e.get("script") == key for e in lst):
            lst.append({"script": key, "map": op.get("map"), "x": op.get("x"), "y": op.get("y"),
                        "kind": "gift" if op.get("gift_mon") else "static",
                        "added": time.strftime("%Y-%m-%d %H:%M:%S"),
                        "note": "色違いの乱数調整で手に入れる（性格はその種類に合う補正のもの。個体値はほどほど）"})
            if not self.dry_run:
                p.write_text(json.dumps(lst, ensure_ascii=False, indent=1), encoding="utf-8")
        self.log(f"  ポケモンを手に入れる手順（{key}）は、色違いの乱数調整のため後回し（rng_pending.json に記録）。先へ進む")

    @staticmethod
    def once_only(op):
        """1回しか使えないもの（教え技など）の手順か。理由の文、違えば None。
        2026-12-09 ユーザー「リザードに勝手に教え技使っただろ。1回しか使えない物は勝手に使わないで欲しい」
        （手順の 4ばんどうろ の メガトンキックの教え技で、はい と答えて覚えさせていた）"""
        sc = op.get("script") or ""
        texts = " ".join(a.get("text") or "" for a in op.get("answers") or [])
        if re.search(r"Tutor(?!ial)", sc) or "CanOnlyBeLearnedOnce" in texts or "OnlyOnce" in texts:
            return f"教え技（{sc}）は1回しか使えない"
        return None

    def _defer_once(self, op, why):
        """1回しか使えない手順を使わずに、ユーザーが決める一覧（data/story_replay/once_pending.json）に書く"""
        from common.paths import DATA
        p = DATA / "story_replay" / "once_pending.json"
        try:
            lst = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            lst = []
        key = op.get("script")
        if not any(e.get("script") == key for e in lst):
            lst.append({"script": key, "map": op.get("map"), "x": op.get("x"), "y": op.get("y"), "why": why,
                        "added": time.strftime("%Y-%m-%d %H:%M:%S"), "note": "使うか・誰に使うかはユーザーが決める"})
            if not self.dry_run:
                p.write_text(json.dumps(lst, ensure_ascii=False, indent=1), encoding="utf-8")
        self.log(f"  {why}。勝手に使わない（once_pending.json に記録）。先へ進む")

    def run_op(self, op, gs, allow_gift=False, allow_menu=False):
        self._gs = gs             # 技を覚えるときに「この先の強い相手」を決めるため（倒したトレーナー）
        kind = op["op"]
        self.cur_op = {k_: op.get(k_) for k_ in ("op", "map", "x", "y", "face", "script", "note", "battle")
                       if op.get(k_) is not None}       # 停止時の保存に残す、いま実行している手順
        once = self.once_only(op)
        if once:
            self._defer_once(op, once)
            return "skipped"
        if op.get("static_encounter") and op.get("catch_static") and not op.get("gift_mon"):
            if self.balls is not None and self.balls <= 1:
                raise Stop(f"固定シンボル（{op.get('script')}）を捕まえる前に、モンスターボールの残りが {self.balls}（記録）。止まる")
        elif (op.get("gift_mon") or op.get("static_encounter")) and not allow_gift:
            if not self.defer_rng:
                raise Stop(f"ポケモンを手に入れる手順（{op.get('script')}）。色違いの乱数調整のため止まる")
            # 2026-12-08 ユーザー「固定シンボルと人からもらえるポケモンは乱数調整で色違いをだして」。
            # 乱数調整は目の前でのセーブとリセットが要る（セーブはユーザーの許可が要る）ので、ここでは手に入れずに
            # 後回しの一覧（data/story_replay/rng_pending.json）に書いて先へ進む
            self._defer_rng(op)
            return "skipped"
        if op.get("menu") and not allow_menu:
            self.log(f"  買い物の手順は飛ばす（{op.get('script')}）")
            return "skipped"
        ctx = Ctx(answers=[a["yes"] for a in op.get("answers", [])],
                  battle="trainer" if kind == "trainer" or op.get("battle") else None)
        goal = (op["map"], op["x"], op["y"])
        boss = [b for b in (op.get("battle") or []) if b.startswith(("TRAINER_LEADER_", "TRAINER_RIVAL_", "TRAINER_CHAMPION", "TRAINER_BOSS_"))]
        if boss and self.level_hook:
            self.level_hook(boss, gs)          # ジムリーダー・ライバルの前に、レベルが足りなければ近くで上げる（全滅を避ける）
        need = self.trainer_hp if (kind == "trainer" or op.get("battle")) else self.heal_hp
        low_hp = self.last_hp is not None and self.last_hp < need
        if (low_hp or self.needs_heal()) and not (op.get("script") or "").endswith("_Nurse"):
            self.log(f"  {f'HP {self.last_hp:.0%}' if low_hp else self.heal_reason()}。この手順の前に回復する")
            if self.pos is None:
                self.wait_field(Ctx())
            try:
                self.heal(gs)
            except Stop as e:
                if (kind == "trainer" or op.get("battle")) and (self.last_hp is None or self.last_hp < 0.3):
                    raise
                # 戦う手順でも HP が 3 割以上あれば進む（サカキの部屋はエレベーターでしか出入りできない。レベルは関門で上げてある）
                # 戦わない手順（エレベーターまで歩く等）は、回復できる所へ行けなくても進む（アジトの奥はエレベーターでしか出られない）
                self.log(f"  {e}。" + ("HP が 3 割以上あるので、このまま戦う" if (kind == "trainer" or op.get("battle"))
                                       else "戦わない手順なので、このまま進む"))
        self.force_fight = bool(op.get("wild_fight"))
        self.static_catch = op["catch_static"] if op.get("static_encounter") and op.get("catch_static") else None
        try:
            return self._run_op_body(kind, op, gs, ctx, goal)
        finally:
            self.force_fight = False
            self.static_catch = None

    def _mark_op_item(self, op, gs):
        """手順で拾った道具（ボール）を拾い済みに記録する。記録しないと、段階のあとの道具集めがもう一度取りに行く
        （2026-12-09 シルフ: 手順で拾ったカードキーを道具集めで取りに戻り、5F と 9F のワープを往復した）"""
        sc = op.get("script") or ""
        if "_EventScript_Item" not in sc:
            return
        for p in pickups(op["map"]):
            if p["script"] == sc:
                self.op_items.add(p["key"])
                if not self.dry_run:
                    mark_collected(p["key"], {"item": p["item"], "map": op["map"], "xy": list(p["target"]), "by": "op"})
                gs.flags.add(p["key"])

    @staticmethod
    def _is_card_door(op):
        """カードキーで開ける扉（シルフカンパニーの看板 SilphCo_*_EventScript_Door*）"""
        sc = op.get("script") or ""
        return op.get("target") == "sign" and sc.startswith("SilphCo_") and "_EventScript_Door" in sc

    @staticmethod
    def _door_diff(a, b, face):
        """主人公の正面 2 マス分（扉は 2x2）の、押す前と後の画面の差（明るさの平均の差の絶対値の平均）"""
        # 主人公のマスは画面の (112..127, 72..87)。正面の 2 マスと、左右に 1 マスずつ広げた範囲
        x0, y0 = {"UP": (96, 40), "DOWN": (96, 88), "LEFT": (80, 56), "RIGHT": (128, 56)}[face]
        w, h = ((48, 32) if face in ("UP", "DOWN") else (32, 48))
        ra = a[y0:y0 + h, x0:x0 + w].astype(np.int16)
        rb = b[y0:y0 + h, x0:x0 + w].astype(np.int16)
        return float(np.abs(ra - rb).mean())

    def _run_op_body(self, kind, op, gs, ctx, goal):
        if kind == "talk":
            door = self._is_card_door(op)
            for attempt in range(3):
                self.goto(goal, gs, ctx)
                self.face(op["face"])
                before = to_gba(self.src.frame()) if door and not self.dry_run else None
                self.press("A")
                # 台本で別のマップへ移される手順（warp_map）は、そのマップを先に調べて位置を読む
                self.wait_field(ctx, settle_s=self.event_settle, prior=[op["warp_map"]] if op.get("warp_map") else ())
                if before is None:
                    break
                diff = self._door_diff(before, to_gba(self.src.frame()), op["face"])
                if diff >= DOOR_OPEN_DIFF:
                    self.log(f"  扉が開いた（前の正面との差 {diff:.1f}）")
                    break
                # 2026-12-09 シルフ 7F: 扉へ向かう途中でトレーナー戦になり、勝ったあと押した A では扉が開かず、
                # 開いたとして奥のわざマシンへ向かって閉じた扉に当たり続けた。開いたことを画面で確かめる
                # 前から開いていた（調べても何も変わらない）こともあるので、正面へ 1 歩進めるか試す
                here = tuple(self.pos)
                self.press(op["face"], ms=160)
                now = self.wait_field(ctx)
                if now != here:
                    self.log(f"  扉は開いていた（正面へ進めた {now}）。戻る")
                    self.goto(goal, gs, ctx)
                    break
                self.log(f"  扉が開いていない（正面の差 {diff:.1f}、{self.pos}）。もう一度調べる（{attempt + 1}/3）")
                self.sleep(0.8)
            else:
                raise Stop(f"{op.get('script')} の扉が開かない")
            self._mark_op_item(op, gs)
            if door:
                f_ = door_flag(op.get("script"))
                if f_:
                    gs.flags.add(f_)
                    if not self.dry_run:
                        add_flags_extra([f_])
            if (op.get("script") or "").endswith("_Nurse"):
                self._healed()
        elif kind == "step_on":
            ui0 = ctx.ui
            for _ in range(30):
                arrived = self.goto(goal, gs, ctx, allow_coord=[goal], stop_on_ui=True)
                self.wait_field(ctx, settle_s=self.event_settle)
                if arrived or ctx.ui == ui0 or not self.pos:
                    break
                near = self.pos[0] == goal[0] and abs(self.pos[1] - goal[1]) + abs(self.pos[2] - goal[2]) <= 1
                if near or (op.get("warp_map") and self.pos[0] == op["warp_map"]):
                    break       # 台本で別のマップへ移された（サファリゾーンの受付 → 中央）
                # 途中のトレーナー戦などで止まった（目的のマスから遠い）→ もう一度向かう（2026-12-08 ポケモンタワー 3F）
                self.log(f"  {goal} へ向かう途中で別のイベント（{self.pos}）。続けて向かう")
                ui0 = ctx.ui
            if ctx.ui == ui0:
                # 実機の進行がストーリー再生と違い、イベントが済んでいる（例: メニューを既に開いた）ことがある
                self.log(f"  {goal} を踏んだがイベントが起きない（{op.get('script')}）。済んでいるとみなして進む")
                return "no_event"
        elif kind == "trainer":
            ctx.battle = "trainer"
            ui0 = ctx.ui
            self.goto(goal, gs, ctx, stop_on_ui=True)
            if ctx.ui == ui0:
                self.log(f"  トレーナー戦が起きなかった（{op.get('script')}）。撃破済みか、視線の判定違い")
        elif kind in ("enter", "goto") and op.get("through"):
            # 踏むと動くマス（through）を通ってよい goto。サファリゾーンの受付へ戻ると、着いた所で「もう でますか？」→
            # 2 歩下へ歩かされるので、受付の床（入場の踏むマス）を通る経路で目的のマスを決めておく。
            # 途中の野生戦では止まらない（stop_on_ui を使わない）
            self.goto(goal, gs, ctx, allow_coord=[(op["map"], x, y) for x, y in op["through"]])
        elif kind in ("enter", "goto"):
            self.goto(goal, gs, ctx)
        elif kind == "vermilion_trash":
            self.vermilion_trash(gs)
        elif kind == "teach_hm":
            mons_ = [m_ for m_ in ([op["mon"]] if op.get("mon") else []) + list(op.get("mon_prefer") or [])]
            bad_ = [m_ for m_ in mons_ if not can_learn_tmhm(m_, op["item"])]
            if mons_ and len(bad_) == len(mons_):
                raise Stop(f"{op['item']} を {mons_} は覚えられない（tmhm_learnsets.h）")
            if self.knows(op["move"]):
                self.log(f"  {op['move']} はもう覚えている")
            elif self.dry_run:
                self.log(f"  （仮想ゲーム）{op['item']} で {op['move']} を覚えたとみなす")
                self.assume_moves.add(op["move"])
            elif self.teach_hook:
                self.teach_hook(op)
            else:
                raise Stop(f"{op['item']}（{op['move']}）を覚えさせる仕組みが無い")
        elif kind == "mart":
            # 店員の前に立って向き、買う（実機は画面の文と合計金額を確かめながら）
            self.goto(goal, gs, ctx)
            self.face(op["face"])
            if self.dry_run:
                self.log(f"  （仮想ゲーム）{op.get('item')} を {op.get('qty')} の多い順に買えるだけ買うとみなす")
            elif self.mart_hook:
                self.mart_hook(op, goal)
            else:
                raise Stop("ショップで買う仕組みが無い")
        elif kind == "field_move":
            # 手持ちの画面から技を使う（フラッシュ: 洞窟を明るくする。外に出ると消える overworld.c）
            # いあいぎり: 遺跡の谷の点字の前（24,25）で北を向いて使うと点の穴の扉が開く（field_specials.c
            # CutMoveRuinValleyCheck / CutMoveOpenDottedHoleDoor → FLAG_USED_CUT_ON_RUIN_VALLEY_BRAILLE）
            if op["move"] not in ("MOVE_FLASH", "MOVE_CUT"):
                raise Stop(f"{op['move']} を使う仕組みが無い")
            self.goto(goal, gs, ctx)
            if op.get("face"):
                self.face(op["face"])
            if not self.knows(op["move"]):
                raise Stop(f"{op['move']} を覚えているポケモンがいない")
            if self.dry_run:
                self.log(f"  （仮想ゲーム）{op['move']} を使ったとみなす")
            elif self.field_move_hook:
                self.field_move_hook(op)
                self.pos = list(goal)
                if op["move"] == "MOVE_CUT":
                    self.wait_field(Ctx(), prior=[goal[0]], settle_s=1.0)
            if op["move"] == "MOVE_FLASH":
                self.flash_active = True
            sim = getattr(self.src, "sim", None)
            for f in op.get("flags_set", []):
                gs.flags.add(f)
                if sim is not None:
                    sim.gs.flags.add(f)
            if sim is not None and op["move"] == "MOVE_CUT":
                # 実機は CutMoveOpenDottedHoleDoor がその場で扉の絵を替える。仮想ゲームは読み込み時の台本をもう一度流す
                sim.run_map_script("MAP_SCRIPT_ON_LOAD")
        elif kind == "elevator":
            # エレベーターの操作盤（看板）を調べ → 階のメニュー（カーソルは今の階）→ 下に (目的 - 今) 回 → A
            # → 動いた後、出口（MAP_DYNAMIC のワープ）は選んだ階へ着く（台本の setdynamicwarp）
            self.goto(goal, gs, ctx)
            self.face(op["face"])
            dest = tuple(op["dest"])
            if self.dry_run:
                self.log(f"  （仮想ゲーム）エレベーターで {dest[0]} を選んだとみなす")
            else:
                self.press("A")
                self.sleep(1.6)                      # 「なんかいに いきますか?」とメニューが出るまで（文を送らない）
                k = op["to_index"] - op["from_index"]
                for _ in range(abs(k)):
                    self.press("DOWN" if k > 0 else "UP")
                    self.sleep(0.35)
                self.press("A")
                self.wait_field(Ctx(), settle_s=self.event_settle)
            self.dynamic_warp = dest
            sim = getattr(self.src, "sim", None)
            if sim is not None:
                sim.planner.opts.dynamic_warp = dest
        elif kind == "sail":
            # 港の船員に話しかけ → 行き先のメニュー（はい/いいえ ではない）→ 下へ choice 回 → A → 船で着く
            self.goto(goal, gs, ctx)
            self.face(op["face"])
            prior = [op["warp_map"]] if op.get("warp_map") else ()
            sim = getattr(self.src, "sim", None)
            # choice は数か、ページをまたぐときは数の並び（にじいろパスの表: 4 番目「その他」で次のページ）
            choices_ = op["choice"] if isinstance(op["choice"], list) else [op["choice"]]
            if self.dry_run and sim is not None:
                sim.choices = list(choices_)
                self.press("A")
            else:
                self.press("A")
                # 「どこに いきたいんだ?」とメニューが出るまで。トライパスの文は 2 ページで、送りの▼で止まる
                # （2026-12-13 実機 クチバ: 1.6 秒で A を押すと、2 ページ目を送っただけで表を選べず「やめる」になった）。
                # ▼が出ていれば A で送り、出ていなければ表とみなす
                self.sleep(2.0)
                for _ in range(4):
                    g_ = to_gba(self.src.frame())
                    if not text_waiting(g_):
                        break
                    self.press("A")
                    self.sleep(1.6)
                for j_, ch_ in enumerate(choices_):
                    if j_:
                        self.sleep(1.0)             # 次のページの表が出るまで
                    for _ in range(ch_):
                        self.press("DOWN")
                        self.sleep(0.35)
                    self.press("A")
            self.pos = None
            self.wait_field(Ctx(), settle_s=self.event_settle, prior=prior)
        elif kind == "boulder":
            self.boulder_puzzle(op, gs, ctx)
        elif kind == "goto_event":
            # 向かう途中で台本に別のマップへ運ばれる（グレンジムを出ると、マサキに誘われて船で 1 の島へ）。
            # 運ばれた先（warp_map）に着いたら終わり
            dest = op["warp_map"]
            try:
                self.goto(goal, gs, ctx, stop_on_ui=True)
            except Stop:
                if not (self.pos and self.pos[0] == dest):
                    raise
            if not (self.pos and self.pos[0] == dest):
                self.pos = None
                self.wait_field(ctx, settle_s=self.event_settle, prior=[dest])
            if not (self.pos and self.pos[0] == dest):
                raise Stop(f"{dest} へ運ばれなかった（{self.pos}）")
            if not self.dry_run:
                # 着いた先で台本が主人公を歩かせることがある（四天王の部屋の EnterRoom）。終わるのを待って位置を読み直す
                # （2026-12-13 実機: 入口の (6,12) のままとして経路なしで止まった）
                self.sleep(2.5)
                self.pos = None
                self.facing = None
                self.wait_field(Ctx(), settle_s=self.event_settle, prior=[dest])
        elif kind == "hall_of_fame":
            # 殿堂入りのあと（special EnterHallOfFame → エンディング → タイトル → つづきから）。
            # 仮想ゲーム: 殿堂入りの台本が立てる旗・変数を立て、復活地点（マサラの家 1F）へ移す。
            # 実機: エンディングとタイトルのメニューは画面を見ながら手で進める（「さいしょから」を押さないため）
            sim = getattr(self.src, "sim", None)
            if self.dry_run and sim is not None:
                sim.run_script("EventScript_SetDefeatedEliteFourFlagsVars", kind="hall_of_fame")
                sim.gs.flags.add("FLAG_SYS_GAME_CLEAR")
                mid, x, y = op.get("respawn", ("MAP_PALLET_TOWN_PLAYERS_HOUSE_1F", 8, 5))
                self.src.fly_to(mid, x, y)
                self.pos = None
                self.wait_field(ctx, prior=[mid])
                self.log(f"  （仮想ゲーム）殿堂入りの旗を立てて {mid} ({x},{y}) へ移した")
            else:
                raise Stop("殿堂入り: エンディングとタイトルの「つづきから」は手で進める（そのあと次の段階から再開）")
        elif kind == "ice_fall":
            # いてだきの洞窟 1F: 薄い氷 (x,y) に乗って（ひび）→ 隣（off の向き）へ降り → 戻って乗ると割れて
            # 下の階（to）の同じ座標へ落ちる（FourIsland_IcefallCave_1F_EventScript_FallDownHole: warphole）
            off = op["off"]
            dx_, dy_ = DIRS_XY[off]
            nb = (goal[0], goal[1] + dx_, goal[2] + dy_)
            self.goto(goal, gs, ctx)
            if self.dry_run:
                self.goto(nb, gs, ctx)
                if hasattr(self.src, "fly_to"):
                    self.src.fly_to(op["to"], goal[1], goal[2])
                self.log(f"  （仮想ゲーム）薄い氷 ({goal[1]},{goal[2]}) を割って {op['to']} へ落ちたとみなす")
                self.pos = None
                self.wait_field(Ctx(), prior=[op["to"]])
            else:
                self.cracked_ice = set(getattr(self, "cracked_ice", set())) | {tuple(goal)}
                self._ice_map = goal[0]
                self.goto(nb, gs, ctx)
                back = OPPOSITE[off]
                self.face(back)
                self.press(back, ms=80)
                self.pos = None
                self.wait_field(Ctx(), settle_s=self.event_settle, prior=[op["to"]])
            if not (self.pos and self.pos[0] == op["to"]):
                raise Stop(f"薄い氷を割って {op['to']} へ落ちなかった（{self.pos}）")
            self.facing = None
        elif kind == "dex_gate":
            # 図鑑で捕まえた数が n に届いていること（2番道路の研究員の フラッシュ は 10 匹）
            if self.dry_run:
                self.log(f"  （仮想ゲーム）図鑑の捕まえた数が {op['n']} に届いているとみなす（実機では足りなければ {op.get('maps')} で捕まえる）")
            elif self.dex_hook:
                self.dex_hook(op, gs)
            else:
                raise Stop(f"図鑑の捕まえた数を {op['n']} にする仕組みが無い")
        return "done"

    # ---------- かいりきの岩押し ----------
    def _boulders_here(self, mid, gs):
        """いまのマップの岩の位置 {人の番号: (x, y)} と、動かない物のマス"""
        sim = getattr(self.src, "sim", None)
        boul, others = {}, set()
        for n in self.w.maps[mid].npcs:
            if self.dry_run and sim is not None:
                if not sim.npc_visible(mid, n):
                    continue
                xy = sim.npc_pos(mid, n)
            else:
                if (mid, n["npc_index"]) in self.temp_hidden or not gs.npc_visible(n.get("flag")):
                    continue
                xy = self.boulder_pos.get((mid, n["npc_index"]), (n["x"], n["y"]))
            if "PUSHABLE_BOULDER" in (n.get("graphics_id") or ""):
                boul[n["npc_index"]] = xy
            else:
                others.add(xy)
        return boul, others

    def boulder_puzzle(self, op, gs, ctx):
        """かいりきで岩を押して、op["targets"] のマス（床のスイッチ・穴）のどれかに入れる（2026-12-13 チャンピオンロード）。
        解き方はその場の位置から navigation/sokoban.py で探す。1 歩・1 押しごとに位置を確かめ、ずれたら探し直す"""
        from navigation import closures, sokoban
        mid = op["map"]
        targets = {tuple(t) for t in op.get("targets") or []}
        reach = {tuple(t) for t in op.get("reach") or []}       # 主人公が着けばよいマス（道をふさぐ岩をどかす）
        m = self.w.maps[mid]
        strength = False
        sim = getattr(self.src, "sim", None)
        if self.on_bike and not self.dry_run:
            # 自転車では 1 マスの短い押しでも 2 マス進む。岩押しは歩いて 1 マスずつ
            self.log("  岩押しの前に自転車を降りる")
            self.press("MINUS")
            self.sleep(0.6)
            self.on_bike = False
        for attempt in range(25):
            if self.pos is None:
                self.wait_field(Ctx(), prior=[mid])
            if self.pos[0] != mid:
                raise Stop(f"岩押し: {mid} にいない（{self.pos}）")
            boul, others = self._boulders_here(mid, gs)
            if any(xy in targets for xy in boul.values()):
                self.log("  岩はもう目的のマスにある")
                return
            if (self.pos[1], self.pos[2]) in reach:
                self.log("  もう目的のマスにいる")
                return
            if self.dry_run and sim is not None:
                closed = {(x, y) for (x, y), v in sim.metatile_coll.items() if v}
                opened = {(x, y) for (x, y), v in sim.metatile_coll.items() if not v}
            else:
                c_, o_ = closures.tiles_for(self.w, gs, maps={mid})
                closed = {(x, y) for (m_, x, y) in c_}
                opened = {(x, y) for (m_, x, y) in o_}
            start = (self.pos[1], self.pos[2])
            moves, _ = sokoban.solve(m, start, list(boul.values()), others, closed, opened, targets, reach=reach)
            if moves is None:
                raise Stop(f"岩押し: {start} から {sorted(targets) or sorted(reach)} への手順が見つからない（岩 {boul}）")
            self.log(f"  岩押しの手順（{len(moves)} 手、{sum(c.islower() for c in moves)} 押し）: {moves}")
            by_xy = {xy: i for i, xy in boul.items()}
            px, py = start
            ok = True
            for c in moves:
                d = {"U": "UP", "D": "DOWN", "L": "LEFT", "R": "RIGHT"}[c.upper()]
                dx, dy = sokoban.DIRS[c.upper()]
                if c.islower():
                    if not strength:
                        self.face(d)
                        if self.dry_run and sim is not None:
                            sim.gs.flags.add("FLAG_SYS_USE_STRENGTH")
                        else:
                            # 岩に話しかける → 「かいりきを つかいますか?」→ はい
                            self.press("A")
                            self.wait_field(Ctx(answers=[True]), prior=[mid], settle_s=1.0)
                        strength = True
                    self.face(d)
                    self.press(d, ms=80)
                    self.sleep(0.7)
                    i = by_xy.pop((px + dx, py + dy))
                    nb = (px + 2 * dx, py + 2 * dy)
                    if int(m.behavior[nb[1], nb[0]]) == sokoban.MB_FALL_WARP:
                        self.temp_hidden.add((mid, i))
                        self.boulder_pos.pop((mid, i), None)
                        n_ = next(n for n in m.npcs if n["npc_index"] == i)
                        if n_.get("flag") and n_["flag"] != "0":
                            gs.flags.add(n_["flag"])
                        if (n_.get("trainer_type") or "").startswith("FLAG_"):
                            gs.flags.discard(n_["trainer_type"])
                    else:
                        by_xy[nb] = i
                        self.boulder_pos[(mid, i)] = nb
                    now = self.wait_field(ctx, prior=[mid], expect=(mid, px, py), settle_s=0.5)
                    if tuple(now) != (mid, px, py):
                        # 押せずに歩いた＝岩が思っていた所に無い。岩の位置が分からなくなったので止める
                        # （マップを出て入り直すと岩は元の位置に戻る。チャンピオンロードは 23ばんどうろに出ると最初から）
                        raise Stop(f"岩押し: 押したあとの位置が {now}（予定 {(mid, px, py)}）。岩の位置が分からなくなった")
                else:
                    # 向きが違う・分からないときは先に向きだけ変えてから短く押す（2026-12-13 実機で、向きが分からないときの
                    # 160ms の長押しで 2 マス進み、岩押しの手順がずれた）
                    ui0 = ctx.ui
                    if self.facing != d and not self.dry_run:
                        # 向きが違う・分からない: 短く押す（向いていなければ向きだけ変わり、向いていれば 1 マス進む）。
                        # 位置を読んで、進んでいなければもう一度押す（2026-12-13 実機: 向きが分からないときに
                        # 「向きを変える押し＋歩く押し」で 2 マス進み、岩押しの手順がずれた）
                        self.press(d, ms=50)
                        self.sleep(0.35)
                        now = self.wait_field(ctx, prior=[mid], expect=(mid, px + dx, py + dy))
                        if tuple(now) == (mid, px, py) and ctx.ui == ui0:
                            self.press(d, ms=80)
                            now = self.wait_field(ctx, prior=[mid], expect=(mid, px + dx, py + dy))
                    else:
                        self.press(d, ms=80)
                        now = self.wait_field(ctx, prior=[mid], expect=(mid, px + dx, py + dy))
                    self.facing = d
                    px, py = px + dx, py + dy
                    if ctx.ui != ui0:
                        self.facing = None
                    if tuple(now) != (mid, px, py):
                        self.log(f"  歩いた結果 {now}（予定 {(mid, px, py)}）。探し直す")
                        if not self.dry_run and now[0] == mid and (now[1], now[2]) == (px + dx, py + dy):
                            # 1 マスのつもりが同じ向きに 2 マス: 自転車に乗っている（前の実行で乗ったまま止まった。
                            # 2026-12-13 実機のチャンピオンロードで 10 と 12 の間を行き来し続けた）
                            self.log("  1 マスのつもりが 2 マス進んだ。自転車に乗っているとみなして降りる")
                            self.press("MINUS")
                            self.sleep(0.6)
                            self.on_bike = False
                        ok = False
                        break
            if ok:
                hit = [xy for xy in by_xy if xy in targets]
                self.log(f"  {'目的のマスに着いた' if reach and (px, py) in reach else f'岩を {hit or chr(31348)} に入れた'}")
                for f_, v_ in op.get("vars_set", {}).items():
                    gs.vars[f_] = v_
                return
        raise Stop("岩押し: 何度探し直しても目的のマスに入らない")

    # ---------- クチバジムのゴミ箱 ----------
    TRASH_MAP = "MAP_VERMILION_CITY_GYM"

    @staticmethod
    def trash_neighbors(i):
        """1つ目のスイッチ i（1〜15、横5×縦3）の隣で、2つ目になりうるゴミ箱（field_specials.c SetVermilionTrashCans）"""
        r, c = divmod(i - 1, 5)
        out = []
        for dr, dc in ((0, 1), (1, 0), (0, -1), (-1, 0)):
            rr, cc = r + dr, c + dc
            if 0 <= rr < 3 and 0 <= cc < 5:
                out.append(rr * 5 + cc + 1)
        return out

    def _trash_check(self, i, gs):
        """ゴミ箱 i を調べ、出た文から結果を返す: first / second / reset / trash / unknown"""
        x, y = 1 + 2 * ((i - 1) % 5), 10 + 2 * ((i - 1) // 5)
        self.goto((self.TRASH_MAP, x, y + 1), gs, Ctx())     # ゴミ箱の下のマスから上を向いて調べる
        self.face("UP")
        n0 = len(self.text.history)
        self.press("A")
        self.wait_field(Ctx(), settle_s=self.event_settle)
        if self.dry_run:
            return "unknown"
        new = " ".join(r["text"] for r in list(self.text.history)[n0:])
        self.log(f"  ゴミ箱 {i}（{x},{y}）: {new or '（文が読めない）'}")
        return self.trash_result(new)

    @staticmethod
    def trash_result(new):
        """ゴミ箱を調べた文から結果を決める。文（pokefirered）:
        1つ目「おっと! ゴミばこの そこに スイッチが あった! おして みよう! … ポチッとな / でんどうドアの だい1の ロックが はずれた!」
        2つ目「おっ! また スイッチが あった! … / だい2の ロックが はずれた!」
        外れ「ガサゴソ… なかは ゴミ ばっかり! / あッ! でんどうドアの ロックが もどって しまった!」
        「スイッチ」は「スケッチ」と読み違えることがある（2026-12-09 実機）ので、ロック・ポチッ でも見る"""
        t = (new or "").replace(" ", "")
        if "もどっ" in t or "リセット" in t:
            return "reset"
        if any(k in t for k in ("ドアがひらいた", "ひらいた", "だい2", "だい２", "2つめ", "ふたつめ", "２つめ")) or                 (any(k in t for k in ("もうひとつ", "また")) and any(k in t for k in ("ロック", "はずれ", "スイッチ", "スケッチ"))):
            # 2つ目は「だい2の ロック」「でんどうドアが ひらいた」（英語版 The second electric lock opened! The motorized door opened!）
            return "second"
        if any(k in t for k in ("ロックがはずれ", "はずれた", "スイッチ", "スケッチ", "ポチッ", "おしてみよう", "おっと", "そこに")):
            return "first"
        if "ばっかり" in t or "ガサゴソ" in t or ("ゴミ" in t and "ゴミばこ" not in t):
            # 1つ目の文の頭「おっと! ゴミばこの そこに」にも ゴミ があるので、ゴミばこ は外れの印にしない
            return "trash"
        return "unknown"

    def vermilion_trash(self, gs):
        """クチバジムの2つのスイッチを探す。1つ目は15個のどれか（ランダム）、2つ目はその隣のどれか。
        2つ目を外すと両方が選び直しになるので、1つ目から探し直す（2026-12-08）"""
        if self.dry_run:
            self.log("  ゴミ箱のしかけ: 仮想ゲームではスイッチの場所が決まらないので、解けたものとする")
            gs.flags.add("FLAG_FOUND_BOTH_VERMILION_GYM_SWITCHES")
            sim = getattr(self.src, "sim", None)
            if sim is not None:
                sim.gs.flags.add("FLAG_FOUND_BOTH_VERMILION_GYM_SWITCHES")
                for x_, y_ in FLAG_OPENS["FLAG_FOUND_BOTH_VERMILION_GYM_SWITCHES"][1]:
                    sim.metatile_coll[(x_, y_)] = 0       # 台本の SetBeamsOff と同じ（扉が消える）
            return
        order = list(range(1, 16))
        for attempt in range(12):
            first = None
            restart = False
            for i in order:
                r = self._trash_check(i, gs)
                if r == "unknown":
                    # 1つ目を探している間は、同じゴミ箱をもう一度調べても状態は変わらない（外れならまた「ゴミばっかり」）
                    self.log(f"  ゴミ箱 {i} の文が読めない。もう一度調べる")
                    r = self._trash_check(i, gs)
                if r == "first":
                    first = i
                    break
                if r == "reset":
                    restart = True         # 前に押したスイッチが戻った（スイッチが選び直された）。最初から探す
                    self.log("  スイッチが選び直された。最初から探す")
                    break
                if r == "unknown":
                    raise Stop(f"ゴミ箱 {i} の文が読めない。しかけの状態が分からないので止まる")
            if restart:
                continue
            if first is None:
                raise Stop("15 個のゴミ箱を調べても1つ目のスイッチが無かった（読み違えのおそれ）")
            for j in self.trash_neighbors(first):
                r = self._trash_check(j, gs)
                if r == "second":
                    self.log(f"  ゴミ箱のしかけを解いた（1つ目 {first}、2つ目 {j}、{attempt + 1} 回目）")
                    gs.flags.add("FLAG_FOUND_BOTH_VERMILION_GYM_SWITCHES")
                    return
                if r == "reset":
                    self.log(f"  2つ目は {j} ではなかった。スイッチが選び直された。最初から探す")
                    break
                if r != "trash":
                    raise Stop(f"ゴミ箱 {j} の結果が分からない（{r}）")
            else:
                raise Stop(f"1つ目 {first} の隣をすべて調べても2つ目が無い（読み違えのおそれ）")
        raise Stop("ゴミ箱のしかけが 12 回やっても解けない")

    def collect_items(self, map_id, gs):
        """そのマップの道具（落ちている・隠し・もらえる）を、取れるものから全部取る。取った道具の一覧を返す"""
        done = set(load_collected()) | self.op_items
        got = []
        if self.pos is None:
            self.wait_field(Ctx(), prior=[map_id])
        todo = [p for p in pickups(map_id, gs) if p["key"] not in done]
        while todo:
            best = None
            for p in todo:          # いまの位置からいちばん近い道具から取る
                for x, y, face in approaches(self.w, map_id, p):
                    r = self.plan((map_id, x, y), gs)
                    if r.get("found") and (best is None or r["cost"] < best[0]):
                        best = (r["cost"], p, (map_id, x, y), face)
            if best is None:
                for p in todo:
                    self.log(f"  道具 {p['item']} {map_id} {p['target']} へ行けない（後で取る）")
                break
            _, p, goal, face = best
            todo.remove(p)
            self.log(f"  道具を取る: {p['item']}（{p['kind']}）{map_id} {p['target']}")
            if self.needs_heal():
                self.heal(gs)
            ctx = Ctx()
            self.goto(goal, gs, ctx)
            self.face(face)
            ui0 = ctx.ui
            self.press("A")
            self.wait_field(ctx, settle_s=self.event_settle)
            if ctx.ui > ui0:
                mark_collected(p["key"], {"item": p["item"], "map": map_id, "xy": list(p["target"])})
                if p["kind"] == "ball":
                    gs.flags.add(p["key"])      # 取ったボールは消える（経路探索の障害物から外す）
                got.append(p["item"])
            else:
                self.log(f"  {p['item']} に話しかけたが何も起きない（向き・位置のずれか、取得済み）")
        return got

    def grass_pair(self, map_id, gs):
        """いまの位置からいちばん近い、横か縦に並んだ草むら2マス"""
        m = self.w.maps[map_id]
        g = m.encounter_type == 1
        best = None
        cands = []
        for y in range(m.height):
            for x in range(m.width):
                if not g[y, x] or m.collision[y, x]:
                    continue
                for dx, dy in ((1, 0), (0, 1)):
                    x2, y2 = x + dx, y + dy
                    if x2 < m.width and y2 < m.height and g[y2, x2] and not m.collision[y2, x2]:
                        cands.append(((x, y), (x2, y2)))
        ref = None
        if self.pos and self.pos[0] == map_id:
            ref = (self.pos[1], self.pos[2])
        elif cands:
            # 別のマップにいるときは、そのマップに入る位置（経路で最初に map_id に入るマス）を基準にする。
            # 先頭の候補へ行けない（洞窟の別の区画など）ときは、出入り口のうちいちばん近く行けるものを基準にする
            # （2026-12-09 イワヤマトンネル 1F: 左上の候補へ行けず、基準が無いまま行けない候補だけ調べて「草むらが見つからない」）
            tries = [cands[0][0]] + sorted(getattr(m, "warps", {}) or {})
            best_r = None
            for xy in tries:
                r0 = self.plan((map_id, *xy), gs)
                if r0.get("found") and (best_r is None or r0["cost"] < best_r["cost"]):
                    best_r = r0
                    if xy == cands[0][0]:
                        break
            for st_ in best_r.get("steps", []) if best_r else []:
                if st_.get("map_id") == map_id:
                    ref = (st_["x"], st_["y"])
                    break
        if ref:
            cands.sort(key=lambda c: abs(c[0][0] - ref[0]) + abs(c[0][1] - ref[1]))
        for a, b in cands[:40]:
            r = self.plan((map_id, a[0], a[1]), gs)
            if r.get("found") and (best is None or r["cost"] < best[0]):
                best = (r["cost"], a, b)
        if best is None:
            raise Stop(f"{map_id} に行ける草むらが見つからない")
        return (map_id, *best[1]), (map_id, *best[2])

    def grind(self, map_id, gs, done, max_battles=500):
        """map_id の草むらを行き来して野生戦を繰り返す。done() が True になったら終える。
        戦う・逃げるは wild_policy、結果の記録は on_wild_result で決める。HPが減ったら goto の中で回復する"""
        if self.pos is None:
            self.wait_field(Ctx(), prior=[map_id])
        a, b = self.grass_pair(map_id, gs)
        n0 = len(self.wild_log)
        if self.spin_grind:
            # FRLG はマスの中心にいる瞬間ごとに野生の出現を判定する（歩いたかどうかは問わない。
            # src/field_control_avatar.c: checkStandardWildEncounter は tileTransitionState == T_TILE_CENTER で立つ）。
            # その場で向きを変えるだけで判定が起きるので、草むらの1マスに立ったまま左右に向きを変え続ける
            m = self.w.maps[map_id]

            def on_grass():
                return (self.pos and self.pos[0] == map_id and m.encounter_type[self.pos[2], self.pos[1]] == 1
                        and not m.collision[self.pos[2], self.pos[1]])
            if on_grass():
                a = tuple(self.pos)          # いま草むらにいるなら、そのマスで旋回する（戻る必要はない）
            self.log(f"[稼ぎ] {map_id} の草むら {a[1:]} でその場で向きを変えて待つ")
            while not done():
                if len(self.wild_log) - n0 >= max_battles:
                    raise Stop(f"野生戦の上限 {max_battles} 回")
                self.check_stop_request()          # フィールドにいて戦闘外（戦闘・回復のあと）
                if on_grass():
                    if tuple(self.pos) != tuple(a):
                        self.log(f"  位置が {self.pos[1:]} に変わった。草むらなのでここで旋回を続ける")
                    a = tuple(self.pos)
                else:
                    self.goto(a, gs, Ctx())
                ctx = Ctx()
                self._spin_until_ui(ctx)
                self.wait_field(ctx, prior=[map_id], expect=a)
                # 戦闘のあとの向きは、直前に押した数回のどれかまでしか分からない（出現の判定のあと、画面が
                # 戦闘に変わったと分かるまでに押した入力は無視される。撮影の遅れで1〜2回押してしまう）。
                # その候補の集合を向きとして持ち、次の旋回の最初は候補のどれとも違う向きを押す（必ず回るだけになる）
                self.facing = frozenset(self.spin_hist)
                if ctx.ui and not self.healing and self.needs_heal():
                    if self.balance_skip_heal():
                        if not getattr(self, "_bal_skip_logged", False):
                            self._bal_skip_logged = True
                            self.log(f"  {self.heal_reason()}。均等なレベル上げ中で主に戦うポケモンは元気なので、"
                                     "回復せずに入れ替えて戦う")
                    else:
                        self._bal_skip_logged = False
                        self.log(f"  {self.heal_reason()}。回復しに行く")
                        self.heal(gs)
            return len(self.wild_log) - n0
        self.log(f"[稼ぎ] {map_id} の草むら {a[1:]} ⇔ {b[1:]}")
        while not done():
            if len(self.wild_log) - n0 >= max_battles:
                raise Stop(f"野生戦の上限 {max_battles} 回")
            for goal in (a, b):
                self.goto(goal, gs, Ctx())
                if done():
                    break
        return len(self.wild_log) - n0

    def check_stop_request(self):
        """停止予約があれば、予約を消して StopRequested で止まる。フィールドで戦闘外のときだけ呼ぶ
        （2026-12-06 ユーザーの指示: プログラムを変えるたびに、止めてよい瞬間を待つのが大変）"""
        p = stop_request_path(self.dry_run)
        if not p.exists():
            return
        try:
            why = json.loads(p.read_text(encoding="utf-8")).get("reason") or ""
        except (OSError, ValueError):
            why = ""
        p.unlink(missing_ok=True)
        raise StopRequested(f"停止予約で止まった（フィールド・戦闘外）{(': ' + why) if why else ''}")

    def start_text_thread(self, hz=15.0):
        """文の見張り（TextWatcher）を別のスレッドで hz 回/秒 回す（実機）。
        主の処理はボタンを押して待つ間に画面を見ないので、1秒に1〜2回しか読めず、表示の途中で確定した文が切れていた
        （2026-12-06 ユーザーの指摘）。カメラは Capture のスレッドが読み続けていて、最新の画像の写しを読むだけ"""
        import threading
        if getattr(self, "_text_thread", None):
            return
        stop = threading.Event()
        err = []

        def loop():
            while not stop.is_set():
                t0 = time.monotonic()
                try:
                    frame = self.src.frame()
                    gba = to_gba(frame)
                    st = self.cls.classify(gba)
                    ctx = getattr(self, "_ctx", None)
                    self.text.update(frame, st.kind, gba=gba, in_battle=getattr(ctx, "in_battle", None))
                except Exception as e:
                    if not err:
                        err.append(e)
                        self._log_fn(f"  文の見張り（別スレッド）で例外（以後は出さない）: {e!r}")
                stop.wait(max(0.0, 1.0 / hz - (time.monotonic() - t0)))
        th = threading.Thread(target=loop, daemon=True, name="text-watch")
        self._text_thread = (th, stop)
        th.start()

    def stop_text_thread(self):
        t = getattr(self, "_text_thread", None)
        if t:
            t[1].set()
            t[0].join(timeout=1)
            self._text_thread = None

    def _spin_until_ui(self, ctx, max_turns=400):
        """その場で向きを変え続け、画面がフィールドでなくなったら（戦闘の始まり）戻る"""
        # 上→右→下→左 と4方向を順に押す（左右の往復だと、入力が1回無視されただけで次の入力が今の向きと同じになり、
        # 1歩歩いてしまう。向き変更は8フレームかかり（event_object_movement.c InitMoveInPlace(..., 8)）、その間の短い入力は
        # 無視される）。順に回せば、次に押す向きは直前の3回のどれとも違うので、2回続けて無視されても歩かない。
        # 戦闘のあと（self.facing が直前の数回の集合）も、その集合に無い向きから続ける
        f = self.facing
        if isinstance(f, frozenset):
            d = next(x for x in SPIN_ORDER if x not in f)
            k = SPIN_ORDER.index(d)
        elif f in SPIN_ORDER:
            k = (SPIN_ORDER.index(f) + 1) % 4
        else:
            k = 0
        for i in range(max_turns):
            d = SPIN_ORDER[(k + i) % 4]
            self.pad.press(d, ms=self.spin_ms, release_ms=self.spin_release_ms)
            try:
                self.tm.input(d, self.spin_ms, kind="turn", note="その場で向きを変える")
            except Exception:
                pass
            self.spin_dir = f = d
            self.spin_hist.append(d)
            self.trace.append(f"{d}:{self.spin_ms}")
            # 毎回確かめる（出現のあとに次の入力を送ると、その入力が向きの記録だけを狂わせる）
            st = self.cls.classify(to_gba(self.src.frame()))
            if st.kind != "field_or_other":
                return True
            if i % 40 == 39 or i == 4:
                # ときどき（と始めてすぐ）位置を確かめる（歩いてしまったときに直すため）。予定の位置に寄せない厳密な推定で。
                # ただし、いまの位置とほとんど同じくらい一致するだけなら（似た模様が続く草むら）、位置は変えない
                kind, x = self.observe(strict=True)
                if kind == "field" and x is not None and (x.map_id, x.x, x.y) != tuple(self.pos):
                    here = self.loc.score_at(self.last_gba, *self.pos) if self.pos[0] == x.map_id else -1.0
                    if x.score - here >= 0.02:
                        self.log(f"  旋回中に位置が {self.pos[1:]} → {(x.x, x.y)} に変わっていた（一致 {here:.3f} → {x.score:.3f}）")
                        self.pos = (x.map_id, x.x, x.y)
                        return False
        return False

    def run_stage(self, stage, snapshots, start_op=0, allow_gift=False, stop_after=None, collect=False):
        """collect=True: 手順の合間に、いるマップの道具を集める（道具を集める方針。ストーリー再生が取らない物も取る）"""
        results = []
        ops = stage["ops"]
        for i, op in enumerate(ops):
            if i < start_op:
                continue
            if i > start_op:
                self.check_stop_request()          # 手順の区切り（フィールド・戦闘外）。スマホの停止予約で止まる
            gs = GameState.from_json(_dumps(snapshots[op["state_before"]]))
            gs.flags |= load_flags_extra()            # 実機で開けた扉など（段階の状態に入っていないフラグ）
            # 手順の外で拾ったボール（道具集め）は、手順の状態に入っていない。消えたボールを障害物とみなすと、
            # ボールの横の行き止まりから出られない（2026-12-09 アジト B2F: すごいキズぐすりを拾った (1,14) で「経路なし」）
            gs.flags |= {k for k in load_collected() if k.startswith("FLAG_HIDE_")}
            self.log(f"[{stage['stage']} {i}] {op['op']} {op['map']} ({op['x']},{op['y']}) {op.get('script') or ''}")
            if self.progress_hook:
                try:
                    self.progress_hook(stage["stage"], i)
                except Exception:
                    pass
            try:
                self.tm.set(goal=f"{stage['stage']} {i}/{len(ops) - 1} {op['op']} {op['map']}",
                            next_action=op.get("note") or op.get("script") or op["op"])
            except Exception:
                pass
            res = self.run_op(op, gs, allow_gift=allow_gift)
            results.append({"op": i, "result": res, "pos": self.pos})
            if self.after_op_hook and not self.dry_run:
                self.after_op_hook(op, gs)
            if collect and self.pos:
                # 次の手順がこのマップを離れるときに、このマップの残りの道具を取る。
                # 状態は次の手順の直前のもの（ストーリー再生で取った道具はフラグが立っていて取らない）
                nxt = ops[i + 1] if i + 1 < len(ops) else None
                if nxt is None or nxt["map"] != self.pos[0]:
                    gs2 = GameState.from_json(_dumps(snapshots[nxt["state_before"] if nxt else op["state_before"]]))
                    gs2.flags |= load_flags_extra()
                    got = self.collect_items(self.pos[0], gs2)
                    if got:
                        results[-1]["items"] = got
            if stop_after is not None and i >= stop_after:
                break
        return results


DEFEATED_EXTRA = DATA / "story_replay" / "defeated_extra.json"
FLAGS_EXTRA = DATA / "story_replay" / "flags_extra.json"


def door_flag(script):
    """カードキーの扉の台本（SilphCo_7F_EventScript_Door1 など）が開けたときに立てるフラグ（setvar VAR_0x8004, FLAG_...）"""
    try:
        from parsers.scripts import parse_scripts
        d = parse_scripts().get(script)
    except Exception:
        return None
    for c, a in (d or {}).get("cmds", []):
        if c == "setvar" and len(a) >= 2 and a[0] == "VAR_0x8004" and a[1].startswith("FLAG_"):
            return a[1]
    return None


def load_flags_extra():
    """段階の状態に入っていない、実機で立てたフラグ（カードキーで開けた扉など。2026-12-09 段階の状態に扉のフラグが無く、
    シルフの中で「経路なし」になった）"""
    try:
        return set(json.loads(FLAGS_EXTRA.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return set()


def add_flags_extra(flags):
    have = load_flags_extra()
    if set(flags) - have:
        FLAGS_EXTRA.write_text(json.dumps(sorted(have | set(flags)), ensure_ascii=False, indent=1), encoding="utf-8")


def load_defeated_extra():
    """段階の状態に入っていない、実機で勝ったトレーナー（autoplay のトレーナー巡り・戦闘の文で足す）"""
    try:
        return set(json.loads(DEFEATED_EXTRA.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return set()


def add_defeated_extra(tid):
    s_ = load_defeated_extra()
    if tid in s_:
        return
    s_.add(tid)
    try:
        DEFEATED_EXTRA.write_text(json.dumps(sorted(s_), ensure_ascii=False, indent=1), encoding="utf-8")
    except OSError:
        pass


def _nurse_tiles(world):
    """ポケモンセンターで看護師に話しかける位置（カウンター越しに、看護師の2マス下）"""
    import sqlite3
    from common.paths import DB_PATH
    con = sqlite3.connect(DB_PATH)
    rows = con.execute("SELECT map_id, x, y FROM npcs WHERE script LIKE '%_EventScript_Nurse' "
                       "AND map_id LIKE '%POKEMON_CENTER_1F'").fetchall()
    con.close()
    return {m: (x, y + 2) for m, x, y in rows if m in world.maps}


def _dumps(d):
    import json
    return json.dumps({k: v for k, v in d.items() if k != "position"}, ensure_ascii=False)
