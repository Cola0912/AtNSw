"""画面の文字を常に見張り、読めた文を記録する（logs/ocr_stream.jsonl）。

- 自動進行（runner）が画面を見るたびに update(撮影画像, 画面の種類) を呼ぶ。会話・はい/いいえ・戦闘の画面のときだけ読む
- 文は1文字ずつ表示されるので、同じ文が2回続けて読めたら確定とする（表示途中の文は記録しない）
- 文字の枠の部分が前回と同じなら読み直さない（速さのため）
- 確定した文ごとに、text_events.parse で起きたこと（逃げた・倒れた・レベルが上がった など）を付けて1行ずつ書く
- Claude に渡すのはこの記録（recent() / scripts/ocr_watch.py --tail）。画像は渡さない
"""
import datetime
import json
import threading
import time
from collections import deque

import cv2
import numpy as np

from common.paths import LOGS
from recognition import ocr
from recognition.text_events import parse

STREAM = LOGS / "ocr_stream.jsonl"

# 画面の種類 → 読む枠
BOX_OF = {"dialog": "dialog", "yesno": "dialog", "battle": "battle", "battle_box": "battle",
          "battle_menu": "battle_menu"}


class TextWatcher:
    def __init__(self, path=STREAM, min_score=0.8, keep=50, write=True, stable_s=0.2, low_dir=LOGS / "ocr_low", low_keep=60):
        self.path = path
        self.min_score = min_score
        self.write = write
        self.history = deque(maxlen=keep)     # 確定した文の記録（新しいものが後ろ）
        self.events = deque(maxlen=keep)      # 起きたこと（取り出したら消える: pop_events）
        self._sig = None
        self._last_read = None                # (文, スコア, 行)
        self._pending = None                  # 確定待ちの文
        self._emitted = None                  # 最後に確定した文
        self._off = None
        self.reads = 0
        self.stable_s = stable_s              # 同じ文がこの秒数以上続いたら確定（撮影の同じフレームを2回読んだだけで確定しない）
        self._pending_t = 0.0
        self.low_dir, self.low_keep, self._low_n = low_dir, low_keep, 0   # 読みにくかった画面を後で調べるために残す
        # 主の処理と見張りのスレッド（Runner.start_text_thread）の両方から呼ばれるので、状態の読み書きはこの鍵の中で
        self._lock = threading.RLock()

    # 文字の枠の部分の見た目（変わったかどうかの判定用）
    @staticmethod
    def _signature(gba):
        g = cv2.cvtColor(gba[112:160], cv2.COLOR_BGR2GRAY)
        return cv2.resize(g, (60, 12), interpolation=cv2.INTER_AREA).astype(np.int16)

    def update(self, frame, kind, gba=None, in_battle=None):
        """新しく確定した文の記録（dict）を返す。無ければ None"""
        with self._lock:
            return self._update(frame, kind, gba, in_battle)

    def _update(self, frame, kind, gba=None, in_battle=None):
        box = BOX_OF.get(kind)
        if box is None and in_battle and kind in ("unknown", "field_or_other"):
            box = "battle"          # 戦闘中の判定できない画面（進化の画面など）も読んでみる
        if box is None:
            self._pending = None
            self._sig = None
            return None
        if gba is None:
            from recognition.localize import to_gba
            gba = to_gba(frame)
        sig = self._signature(gba)
        if self._sig is not None and self._last_read is not None and float(np.abs(sig - self._sig).mean()) < 1.5:
            text, score, lines = self._last_read
        else:
            if self._off is None or self.reads % 50 == 0:
                self._off = ocr.calibrate_offset(frame) if frame.shape[1] != ocr.GBA_W else (0, 0)
            text, score, lines = ocr.read_text(frame, box, off=self._off)
            if box == "dialog" and in_battle and score < self.min_score:
                text, score, lines = ocr.read_text(frame, "battle", off=self._off)
            self.reads += 1
            self._last_read = (text, score, lines)
        self._sig = sig
        if text.strip() and 0.5 <= score < 0.9 and self.write and self._low_n < self.low_keep and self.reads % 5 == 0:
            self.low_dir.mkdir(parents=True, exist_ok=True)
            cv2.imwrite(str(self.low_dir / f"{datetime.datetime.now():%H%M%S_%f}_{score:.2f}.png"), frame)
            self._low_n += 1
        if not text.strip() or score < self.min_score:
            self._pending = None
            return None
        now = time.monotonic()
        if text != self._pending:
            self._pending, self._pending_t = text, now
            return None
        if text == self._emitted:
            return None
        if now - self._pending_t < self.stable_s:
            return None
        # 表示途中で確定した文の続きなら、前の記録を置き換える（記録には extends を付けて書く）
        extends = None
        if self._emitted and text.startswith(self._emitted) and self.history and self.history[-1]["text"] == self._emitted:
            extends = self.history.pop()["text"]
        self._emitted = text
        rec = {"t": datetime.datetime.now().isoformat(timespec="milliseconds"), "screen": kind, "box": box,
               "text": text, "score": round(score, 3), "events": parse(text)}
        if in_battle:
            rec["battle"] = in_battle
        if extends:
            rec["extends"] = extends
        self.history.append(rec)
        for e in rec["events"]:
            e["mt"] = self._pending_t           # この文が最初に見えた時刻（time.monotonic）。入れ替えより前の文を見分ける
            self.events.append(e)
        if self.write:
            self.path.parent.mkdir(exist_ok=True)
            with self.path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        return rec

    @property
    def settled(self):
        """いま見えている文を確定済み（表示し終わっている）"""
        return self._pending is not None and self._pending == self._emitted

    def pop_events(self):
        with self._lock:
            out = list(self.events)
            self.events.clear()
            return out

    def recent(self, n=8):
        """最近の文（Claude に渡す要約用）"""
        with self._lock:
            return [r["text"].replace("\n", " ") for r in list(self.history)[-n:]]

    def reset_box(self):
        """枠が閉じた（フィールドに戻った）。次に同じ文が出ても新しい文として扱う"""
        with self._lock:
            self._emitted = None
            self._pending = None
            self._sig = None


def tail(n=20, path=STREAM):
    if not path.exists():
        return []
    lines = path.read_text(encoding="utf-8").splitlines()[-n:]
    return [json.loads(x) for x in lines if x.strip()]
