"""ゲーム進行状態（フラグ・VAR・倒したトレーナー）と、それに基づくNPC出現・座標イベント判定。
根拠（pokefirered）:
- ニューゲーム: ClearSav1 で全フラグ・VARが0 → EventScript_ResetAllMapFlags の setflag/setvar（src/new_game.c）
- オブジェクトは template.flagId が立っていると出現しない（TrySpawnObjectEvents）
- removeobject は対象の flag を立てる（RemoveObjectEventByLocalIdAndMap）
- FLAG_TEMP_* / VAR_TEMP_* はマップ遷移で0に戻る（ClearTempFieldEventData）。
  ただし VAR_TEMP_* はマップの ON_TRANSITION 等で再設定されることがあるため値は UNKNOWN とする
- トレーナーを倒すと trainerbattle が TRAINER_FLAGS_START+id を立てる（ここではトレーナー定数名の集合で保持）
"""
import json
import sqlite3
from dataclasses import dataclass, field

from common.paths import DB_PATH

NEW_GAME_VARS = {"VAR_MASSAGE_COOLDOWN_STEP_COUNTER": 500}   # EventScript_ResetAllMapFlags の setvar


@dataclass
class GameState:
    flags: set = field(default_factory=set)
    vars: dict = field(default_factory=dict)        # 既知のVAR。vars_complete=True なら未記載は0
    defeated_trainers: set = field(default_factory=set)   # TRAINER_* 定数名
    vars_complete: bool = True
    unknown_vars: set = field(default_factory=set)        # 値が分からなくなったVAR（数値化できない代入など）

    @classmethod
    def new_game(cls, db_path=DB_PATH):
        con = sqlite3.connect(db_path)
        flags = {r[0] for r in con.execute("SELECT flag FROM initial_flags")}
        con.close()
        return cls(flags=flags, vars=dict(NEW_GAME_VARS))

    def var(self, name):
        """値。不明なら None"""
        if name in self.unknown_vars:
            return None
        if name.startswith("VAR_TEMP_"):
            return self.vars.get(name)   # マップ進入時スクリプト次第なので、明示されない限り不明
        if name in self.vars:
            return self.vars[name]
        return 0 if self.vars_complete else None

    def npc_visible(self, flag):
        if not flag or flag in ("0", ""):
            return True
        if flag.startswith("FLAG_TEMP_"):
            return True     # マップ進入時に0へ戻る
        return flag not in self.flags

    def apply_effects(self, effects: dict):
        """NPC・イベントのスクリプト効果（npc_relations.effects 等）を適用する。
        効果は「到達可能な命令」の集合で条件分岐を評価していないため、呼び出し側が実際に起きたと確認できた場合に使う"""
        for f in effects.get("flags_set", []) + effects.get("flags_set_by_removeobject", []):
            self.flags.add(f)
        for f in effects.get("flags_cleared", []):
            self.flags.discard(f)
        for v in effects.get("vars_set", []):
            if "+=" in v or "-=" in v:
                name, val = v.replace("-=", "+=").split("+=")
                sign = -1 if "-=" in v else 1
                cur = self.var(name)
                try:
                    if cur is None:
                        raise ValueError
                    self.vars[name] = cur + sign * int(val, 0)
                    self.unknown_vars.discard(name)
                except ValueError:
                    self.vars.pop(name, None)
                    self.unknown_vars.add(name)
            elif "=" in v:
                name, val = v.split("=", 1)
                try:
                    self.vars[name] = int(val, 0)
                    self.unknown_vars.discard(name)
                except ValueError:
                    self.vars.pop(name, None)   # 定数名など数値化できない値は不明扱い
                    self.unknown_vars.add(name)
        self.defeated_trainers |= set(effects.get("trainers", []))

    def to_json(self):
        return json.dumps({"flags": sorted(self.flags), "vars": self.vars,
                           "defeated_trainers": sorted(self.defeated_trainers),
                           "vars_complete": self.vars_complete, "unknown_vars": sorted(self.unknown_vars)},
                          ensure_ascii=False, indent=1)

    @classmethod
    def from_json(cls, s):
        d = json.loads(s)
        return cls(set(d["flags"]), d["vars"], set(d["defeated_trainers"]), d.get("vars_complete", True),
                   set(d.get("unknown_vars", [])))
