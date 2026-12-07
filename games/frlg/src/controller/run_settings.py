"""動いている育成（scripts/ev_train.py）の設定を、止めずに変える（2026-12-07 ユーザーの指示「いちいち再起動しないで、設定を読む方式にして」）。

設定のファイル: data/run_settings.json（実機ごと・公開しない）。育成は戦闘と戦闘の合間（done() の中）でファイルの更新を調べ、
変わっていれば読み直して、次の戦闘から使う。読み直した内容と前との違いはログに残す。

- 起動したとき: ファイルがあれば、起動の指定（コマンドラインの引数）の上にファイルの内容を重ねる（再開しても変えた設定が残る）。
  ファイルが無ければ、起動の指定からファイルを作る
- ファイルが壊れている・値が正しくないときは、前の設定のまま続け、理由をログに残す（推測で直さない）
- 変えられないもの: マップ・開始位置・実機かどうか・ポート・カメラ（場所を変えるには移動が要るので、起動し直す）
- 安全のための動作（色違いは必ず止まって捕まえる・HP が減ったら回復・技の問いで判断が要れば止まる）は、ここでは変えられない

キー（どれも省いてよい。省いたキーは今の値のまま）:
  target        {"Speed": 252, "Attack": 127}        努力値の目標。全部そろったら終える
  wanted        ["Speed", "Attack", "SpAttack"]       倒してよい相手の努力値（これ以外の努力値をくれる相手からは逃げる）
  decline_moves ["SPECIES_BUTTERFREE:MOVE_SUPERSONIC"] 覚えない技（技が4つのときの問いで断る）
  until_move    ["SPECIES_X:MOVE_Y"]                  X が Y を覚えたら終える
  catch         true / false                          false: 捕まえない（catch_many・catch_new・catch_species を全部止める。色違いは別）
  catch_new     true / false                          図鑑に未登録の種類を捕まえる
  catch_many    {"SPECIES_PIKACHU": "M"}              出るたびに捕まえる種類と性別（null は問わない）
  catch_species ["SPECIES_X"]                         出たら捕まえる種類（--catch）
  ball_reserve  5                                     投げずに残すボールの数
  flee          ["SPECIES_WEEDLE"]                    必ず逃げる種類
  train_on      ["SPECIES_KAKUNA"]                    育てる途中のポケモンが自分で戦う相手
  _note         "..."                                 メモ（読まない）
"""
import json
import re

from common.paths import DATA

PATH = DATA / "run_settings.json"
STATS = ("HP", "Attack", "Defense", "Speed", "SpAttack", "SpDefense")
_SP = re.compile(r"^SPECIES_[A-Z0-9_]+$")
_MV = re.compile(r"^MOVE_[A-Z0-9_]+$")
KEYS = ("target", "wanted", "decline_moves", "until_move", "catch", "catch_new", "catch_many", "catch_species",
        "ball_reserve", "flee", "train_on")


def validate(d):
    """(正しい設定だけの dict, [誤りの説明])。誤りが1つでもあれば、呼ぶ側はファイル全体を使わない"""
    out, err = {}, []
    if not isinstance(d, dict):
        return {}, ["ファイルの中身が {...} ではない"]
    for k, v in d.items():
        if k.startswith("_"):
            continue
        if k not in KEYS:
            err.append(f"知らないキー {k}")
            continue
        if k == "target":
            if not isinstance(v, dict) or not all(s in STATS and isinstance(n, int) and 0 <= n <= 255 for s, n in v.items()):
                err.append(f"target は {{能力: 0〜255}}（能力は {', '.join(STATS)}）: {v!r}")
                continue
            if sum(v.values()) > 510:
                err.append(f"target の合計が 510 を超える: {sum(v.values())}")
                continue
        elif k == "wanted":
            if not isinstance(v, list) or not all(s in STATS for s in v):
                err.append(f"wanted は能力の並び: {v!r}")
                continue
        elif k in ("decline_moves", "until_move"):
            if not isinstance(v, list) or not all(isinstance(x, str) and _ok_move_spec(x, k == "until_move") for x in v):
                err.append(f"{k} は \"SPECIES_X:MOVE_Y\"{'' if k == 'until_move' else '（または \"MOVE_Y\"）'} の並び: {v!r}")
                continue
        elif k in ("catch", "catch_new"):
            if not isinstance(v, bool):
                err.append(f"{k} は true / false: {v!r}")
                continue
        elif k == "catch_many":
            if not isinstance(v, dict) or not all(_SP.match(s) and g in ("M", "F", None) for s, g in v.items()):
                err.append(f"catch_many は {{\"SPECIES_X\": \"M\" / \"F\" / null}}: {v!r}")
                continue
        elif k in ("catch_species", "flee", "train_on"):
            if not isinstance(v, list) or not all(isinstance(x, str) and _SP.match(x) for x in v):
                err.append(f"{k} は \"SPECIES_X\" の並び: {v!r}")
                continue
        elif k == "ball_reserve":
            if not isinstance(v, int) or isinstance(v, bool) or not 0 <= v <= 999:
                err.append(f"ball_reserve は 0 以上の整数: {v!r}")
                continue
        out[k] = v
    return out, err


def _ok_move_spec(x, need_species):
    parts = x.split(":")
    if len(parts) == 2:
        return bool(_SP.match(parts[0]) and _MV.match(parts[1]))
    return not need_species and len(parts) == 1 and bool(_MV.match(parts[0]))


def diff(old, new):
    """変わったキーの説明の並び"""
    out = []

    def norm(k, v):
        # 並び順に意味の無いキーは、並びの違いを変更としない
        return sorted(v) if k in ("wanted", "flee", "train_on") and isinstance(v, list) else v

    for k in KEYS:
        if k in new and norm(k, old.get(k)) != norm(k, new[k]):
            out.append(f"{k}: {json.dumps(old.get(k), ensure_ascii=False)} → {json.dumps(new[k], ensure_ascii=False)}")
    return out


class LiveSettings:
    """設定のファイルの更新を調べる。poll() は、変わって正しく読めたときだけ設定（dict）を返す"""

    def __init__(self, path=PATH, log=print):
        self.path, self.log = path, log
        self._mtime = None

    def read(self):
        """(設定, 誤り)。ファイルが無ければ (None, [])"""
        if not self.path.exists():
            return None, []
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            return None, [f"読めない: {e}"]
        return validate(d)

    def write(self, settings, note=""):
        body = {"_note": note or "育成の設定（scripts/ev_train.py が戦闘の合間に読み直す。キーの説明は src/controller/run_settings.py）"}
        body.update({k: settings[k] for k in KEYS if k in settings})
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(body, ensure_ascii=False, indent=1), encoding="utf-8")
        self._mtime = self.path.stat().st_mtime

    def poll(self):
        try:
            m = self.path.stat().st_mtime
        except OSError:
            return None
        if m == self._mtime:
            return None
        self._mtime = m
        s, err = self.read()
        if err:
            self.log(f"設定のファイル {self.path.name} を読み直さない（前の設定のまま続ける）: " + " / ".join(err))
            return None
        return s
