"""画面の文字を常に見張り、文の状態を判定して、表示し終わった文だけを確定する（logs/ocr_stream.jsonl）。

2026-12-06 次期開発指示 1.1・1.2 で作り直した。

文の状態（state）:
  EMPTY      文の枠が無い・文字が無い
  TYPING     表示の途中（前に読んだ文と違う・伸びている）
  STABLE     同じ文が stable_s 秒以上、別々の撮影で2回以上続いた（まだ表示し終わったとは限らない）
  READY      表示し終わったと確かめた（根拠は ready_reason）
  COMMITTED  確定して出来事を取り出した（1つの文で1回だけ）
  CLOSED     文の枠が閉じた（すぐ EMPTY になる）

表示し終わった根拠（どれか1つ）:
  arrow    送りの赤い▼が出ている（会話・戦闘とも。▼が2回以上の撮影で見えた）
  choice   はい/いいえ の選択肢、または戦闘のコマンド（たたかう/バッグ…）が出ている
  stable   STABLE で、文が「!」「?」「。」「……」で終わる（自動で次へ進む戦闘の文は▼が出ない）
  next     別の文に切り替わった・枠が閉じた（ゲームは前の文を表示し終えて先へ進んだ）。
           読めていたのが途中までなら partial を付ける

永続的な状態（努力値・経験値・技・持ち物など）は、確定した文の出来事（pop_events）だけで更新する。
表示途中の文からは、安全に関わる出来事（倒れた・状態異常・めのまえが まっくら）だけを alerts に出す（警戒用。記録は更新しない）。

出来事の識別子（1.2）: event_id = "<session_id>:<message_id>:<番号>"。message_id は文ごと（伸びる途中は同じ文で、
message_revision が増える）。battle_id・encounter_id は runner が設定する。確定は1つの文で1回だけなので、
文が伸びても（extends）出来事は二重にならない。同じ文が別の戦闘で出れば、別の文（別の message_id）になる。
再起動しても二重にしないため、最後に確定した文を logs/text_state.json に残し、起動直後（120秒以内）に同じ文を
確定したら dup_of_previous_session を付けて出来事を出さない。
確定した出来事は logs/event_ledger.jsonl に書き、runner が処理したら mark_processed で「処理済み」を書く。
"""
import datetime
import hashlib
import json
import os
import re
import threading
import time
from collections import Counter, deque

import cv2
import numpy as np

from common.paths import LOGS
from recognition import ocr
from recognition.text_events import parse
from recognition.textfix import correct

STREAM = LOGS / "ocr_stream.jsonl"
SAMPLES = LOGS / "ocr_samples"
SEQ = LOGS / "ocr_seq"
# 読み直さない条件: 文の枠を 60x12 に縮めた見た目で、どの区画の差もこれ未満（2026-12-06 育成21）。
# 以前は差の平均 1.5 未満だったが、1文字増えても平均は 1.2 ほどしか変わらず、表示途中の古い文を使い続けた
# （「や」のまま ▼ で確定し、「やせいの 〜は たおれた!」が記録されなかった）。字の線が1画素でも区画に入ると差は 10 前後になる
SIG_MAX_DIFF = 6
# 画素の取り方のずれの選び直し: 一致度がこれ未満の読みで、最短この間隔で、次のずれ（撮影画像の画素）を試す
RECAL_BELOW = 0.95
RECAL_EVERY_S = 0.5
RECAL_OFFSETS = tuple((ox, oy) for ox in range(-3, 4) for oy in (-1, 0, 1))
LEDGER = LOGS / "event_ledger.jsonl"
TEXT_STATE = LOGS / "text_state.json"

# 画面の種類 → 読む枠
BOX_OF = {"dialog": "dialog", "yesno": "dialog", "battle": "battle", "battle_box": "battle",
          "battle_menu": "battle_menu"}
CHOICE_KINDS = ("yesno", "battle_menu")
TERMINAL = re.compile(r"(?:[!?！？。]|……|‥)\s*$")
# 表示途中でも警戒に使う出来事（記録は更新しない）
ALERT_TYPES = {"fainted", "blackout", "status_me", "poisoned"}
RESTART_DUP_S = 120.0

EMPTY, TYPING, STABLE, READY, COMMITTED, CLOSED = "EMPTY", "TYPING", "STABLE", "READY", "COMMITTED", "CLOSED"


def red_arrow(gba, min_px=8):
    """送りの赤い▼が文の枠の中に出ているか（会話・戦闘とも）。
    実機の戦闘の文で ▼ は赤 20〜25 画素（GBA x 157..164, y 142..145 など、文の終わりの後ろ）。文字は白か濃い灰なので赤は▼だけ"""
    if gba is None:
        return False
    g = gba[112:158, 8:234].astype(np.int16)
    b, gg, r = g[..., 0], g[..., 1], g[..., 2]
    return int(((r > 150) & (r - gg > 60) & (r - b > 60)).sum()) >= min_px


def _frontier(cur):
    """いまの文の、続きと比べる部分。表示の途中の字（描きかけ）は ▶ と読まれることがあるので、末尾の ▶ は外す
    （2026-12-07 育成23: 「あ!やせいの / ▶」→「あ!やせいの / トラン」を別の文とみなし、文が2つに割れた）"""
    base = cur.rstrip()
    if base.endswith("▶"):
        base = base[:-1].rstrip()
    return base


class TextWatcher:
    def __init__(self, path=STREAM, min_score=0.8, keep=50, write=True, stable_s=0.2, low_dir=LOGS / "ocr_low", low_keep=60,
                 ledger=LEDGER, state_path=TEXT_STATE, session_id=None, on_state=None, sample_dir=SAMPLES, sample_keep=400,
                 seq_dir=SEQ, seq_keep=4000):
        self.path = path
        self.min_score = min_score
        self.write = write
        self.history = deque(maxlen=keep)     # 確定した文の記録（新しいものが後ろ）
        self.events = deque(maxlen=keep)      # 確定した出来事（取り出したら消える: pop_events）
        self.alerts = deque(maxlen=keep)      # 表示途中でも出す警戒（取り出したら消える: pop_alerts）
        self.stable_s = stable_s              # 同じ文がこの秒数以上続いたら STABLE
        self.low_dir, self.low_keep, self._low_n = low_dir, low_keep, 0   # 読みにくかった画面を後で調べるために残す
        self.ledger_path, self.state_path = ledger, state_path
        # 確定した文のGBA画像（240x160）と読んだ結果を残す（正解を付けて評価に使う: scripts/ocr_eval.py）
        self.sample_dir, self.sample_keep, self._sample_n = sample_dir, sample_keep, 0
        # 文の時系列（読みが変わるたびの GBA 画像と結果。捨てた読み・空の枠・確定・閉じたも残す）。
        # 確定した文だけを残すと、読めなかった文が評価に入らず、結果が実際より良く見えるため（2026-12-06 ユーザーの指示）
        self.seq_dir, self.seq_keep, self._seq_n, self._seq_key = seq_dir, seq_keep, 0, None
        self._fresh = False
        self.session_id = session_id or f"{datetime.datetime.now():%Y%m%d%H%M%S}-{os.getpid()}"
        self.on_state = on_state              # 状態が変わったら呼ぶ（デバッグ表示へ送る）。引数は snapshot()
        self.battle_id = None                 # runner が戦闘ごとに設定する
        self.encounter_id = None
        self.reads = 0
        self.message_id = 0
        self.processed = set()
        self._sig = None
        self._last_read = None                # (文, スコア, 行)
        self._off = None
        self._recal_t = -1e9
        self.recal_log = deque(maxlen=50)     # ずれを選び直した記録（デバッグ表示・調査用）
        self._lock = threading.RLock()        # 主の処理と見張りのスレッドの両方から呼ばれる
        self._t_start = time.time()
        self._prev_session = self._load_state() if write else None
        self._reset_message()
        self.state = EMPTY
        self.ready_reason = None
        self._emitted = None                  # 最後に確定した文（補正前）
        self._last_commit = None
        self._snap_t = 0.0

    # ---------- 互換のための属性 ----------
    @property
    def _pending(self):
        """確定待ちの文（無ければ None）。runner が「読めない文か」を見るのに使う"""
        return self._cur if self.state in (TYPING, STABLE, READY, COMMITTED) else None

    @property
    def settled(self):
        """いま見えている文が一時的に安定した以上（STABLE・READY・COMMITTED）"""
        return self.state in (STABLE, READY, COMMITTED)

    # ---------- 内部 ----------
    def _reset_message(self):
        self._cur = None                      # いまの文（補正前）
        self._cur_t = 0.0                     # いまの文が最初に見えた時刻（monotonic）
        self._cur_frames = set()              # いまの文を読んだ撮影（frame_id）
        self._cur_lines = None
        self._cur_score = 0.0
        self._msg_t = 0.0                     # この文（message）が最初に見えた時刻
        self._rev = 0
        self._arrow_reads = []                # ▼ が見えていた読み取り [(文, スコア, 行)]
        self._alerted = set()
        self._committed_msg = False
        self._msg_kind = None
        self._msg_box = None
        self._g_by_text = {}                  # 文 → (読んだGBA画像, 使った枠)

    @staticmethod
    def _signature(gba):
        g = cv2.cvtColor(gba[112:160], cv2.COLOR_BGR2GRAY)
        return cv2.resize(g, (60, 12), interpolation=cv2.INTER_AREA).astype(np.int16)

    def _load_state(self):
        try:
            return json.loads(self.state_path.read_text(encoding="utf-8"))
        except Exception:
            return None

    def _save_state(self, rec):
        try:
            tmp = self.state_path.with_suffix(".tmp")
            tmp.write_text(json.dumps({"text": rec["raw"], "t_wall": time.time(), "session_id": self.session_id,
                                       "message_id": rec["message_id"]}, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, self.state_path)           # 途中で落ちても壊れない（置き換えは一度に行われる）
        except Exception:
            pass

    def _ledger(self, obj):
        if not self.write:
            return
        try:
            self.ledger_path.parent.mkdir(exist_ok=True)
            with self.ledger_path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(obj, ensure_ascii=False) + "\n")
        except Exception:
            pass

    # ---------- 読む ----------
    def update(self, frame, kind, gba=None, in_battle=None, frame_id=None):
        """新しく確定した文の記録（dict）を返す。無ければ None"""
        with self._lock:
            rec = self._update(frame, kind, gba, in_battle, frame_id)
            self._notify()
            return rec

    def _read(self, frame, gba, box, in_battle):
        sig = self._signature(gba)
        if self._sig is not None and self._last_read is not None and int(np.abs(sig - self._sig).max()) < SIG_MAX_DIFF:
            text, score, lines = self._last_read[:3]
        else:
            if self._off is None:
                self._off = ocr.calibrate_offset(frame) if frame.shape[1] != ocr.GBA_W else (0, 0)
            g = ocr.sample_gba(frame, off=self._off or (0, 0))
            used = box
            text, score, lines = ocr.read_gba(g, box)
            if box == "dialog" and in_battle and score < self.min_score:
                used = "battle"
                text, score, lines = ocr.read_gba(g, "battle")
            if text.strip() and score < RECAL_BELOW and frame.shape[1] != ocr.GBA_W \
                    and time.monotonic() - self._recal_t >= RECAL_EVERY_S:
                # 一致度が低い: 画素の取り方のずれを、実際に読んだ一致度で選び直す（2026-12-06 育成22）。
                # 以前は 50 回読むごとに、文字の無い画面も含めて「くっきり具合」で測り直し、外れたずれに変えることがあった
                self._recal_t = time.monotonic()
                best = (score, self._off, g, text, lines)
                for off in RECAL_OFFSETS:
                    if off == tuple(self._off or (0, 0)):
                        continue
                    g2 = ocr.sample_gba(frame, off=off)
                    t2, s2, l2 = ocr.read_gba(g2, used)
                    if t2.strip() and s2 > best[0]:
                        best = (s2, off, g2, t2, l2)
                if best[0] >= score + 0.05:
                    self.recal_log.append({"t": round(time.monotonic(), 3), "from": self._off, "to": best[1],
                                           "score_from": round(score, 3), "score_to": round(best[0], 3)})
                    self._seq_note("recal", off_from=list(self.recal_log[-1]["from"] or (0, 0)), off_to=list(best[1]),
                                   score_from=round(score, 3), score_to=round(best[0], 3))
                    score, self._off, g, text, lines = best
            self.reads += 1
            self._last_read = (text, score, lines, g, used)
            self._fresh = True
        self._sig = sig
        self._last_g = self._last_read[3:5]
        return text, score, lines

    def _update(self, frame, kind, gba=None, in_battle=None, frame_id=None):
        box = BOX_OF.get(kind)
        if box is None and in_battle and kind in ("unknown", "field_or_other"):
            box = "battle"          # 戦闘中の判定できない画面（進化の画面など）も読んでみる
        if box is None:
            return self._close("closed")
        if gba is None:
            from recognition.localize import to_gba
            gba = to_gba(frame)
        self._fresh = False
        text, score, lines = self._read(frame, gba, box, in_battle)
        self._seq_read(text, score, gba, kind, frame_id)
        if text.strip() and 0.5 <= score < 0.9 and self.write and self._low_n < self.low_keep and self.reads % 5 == 0:
            self.low_dir.mkdir(parents=True, exist_ok=True)
            cv2.imwrite(str(self.low_dir / f"{datetime.datetime.now():%H%M%S_%f}_{score:.2f}.png"), frame)
            self._low_n += 1
        if not text.strip() or score < self.min_score:
            # 読めない（枠はある）。いまの文はそのまま（読めた所までで判断する）
            return None
        now = time.monotonic()
        fid = frame_id if frame_id is not None else ("r", self.reads, id(frame))
        arrow = red_arrow(gba)
        out = None
        if self._cur is None or not text.startswith(_frontier(self._cur)) and not self._cur.startswith(text):
            # 別の文に切り替わった: 前の文がまだ確定していなければ、ゲームは表示し終えて先へ進んだ（next）
            if self._cur is not None and not self._committed_msg:
                out = self._commit("next")
            self._reset_message()
            self.message_id += 1
            self._msg_t = now
            self._cur, self._cur_t, self._cur_lines, self._cur_score = text, now, lines, score
            self._msg_kind, self._msg_box = kind, box
            self._cur_frames = {fid}
            self.state = TYPING
        elif text != self._cur:
            if self._cur.startswith(text):
                return out            # 撮影の遅れで1つ前の表示を読んだだけ（短くなった）。いまの文のまま
            # 同じ文が伸びた（表示の途中）
            self._rev += 1
            self._cur, self._cur_t, self._cur_lines, self._cur_score = text, now, lines, score
            self._cur_frames = {fid}
            self._arrow_reads = []
            if self._committed_msg:
                # 確定したあとで続きが出た（矢印が先に見えたなど）。続きは extends として、出ていない出来事だけ出す
                self._committed_msg = False
            self.state = TYPING
        else:
            self._cur_frames.add(fid)
            self._cur_score = max(self._cur_score, score)
            self._msg_kind = kind
        if arrow:
            self._arrow_reads.append((text, score, lines))
        self._g_by_text[text] = getattr(self, "_last_g", None)     # この文を読んだGBA画像（評価用に残す）
        self._alerts(text)
        if self._committed_msg:
            return out
        stable = len(self._cur_frames) >= 2 and now - self._cur_t >= self.stable_s
        if stable and self.state == TYPING:
            self.state = STABLE
        reason = None
        if kind in CHOICE_KINDS and stable:
            reason = "choice"
        elif len(self._arrow_reads) >= 2:
            reason = "arrow"
        elif stable and TERMINAL.search(text):
            reason = "stable"
        if reason:
            self.state = READY
            self.ready_reason = reason
            rec = self._commit(reason)
            return rec or out
        return out

    def _alerts(self, text):
        """表示途中でも、安全に関わる出来事を警戒として出す（記録は更新しない）"""
        for e in parse(correct(text)[0]):
            t = e["type"]
            side = e.get("side")
            if t in ALERT_TYPES or (t == "cond" and side == "me"):
                key = (t, e.get("cond"), e.get("species"))
                if key in self._alerted:
                    continue
                self._alerted.add(key)
                e = dict(e, provisional=True, message_id=self.message_id, session_id=self.session_id, text=text)
                self.alerts.append(e)

    def _vote(self):
        """▼ が見えていた読み取りの多数決（同じ文が多い方。並べば一致度の平均が高い方）"""
        if not self._arrow_reads:
            return self._cur, self._cur_score, self._cur_lines
        cnt = Counter(t for t, _, _ in self._arrow_reads)
        best = max(cnt, key=lambda t: (cnt[t], np.mean([s for x, s, _ in self._arrow_reads if x == t])))
        for t, s, ln in reversed(self._arrow_reads):
            if t == best:
                return t, s, ln
        return self._cur, self._cur_score, self._cur_lines

    def _commit(self, reason):
        """いまの文を確定する（1つの文で1回だけ）。記録（dict）を返す"""
        if self._cur is None or self._committed_msg:
            return None
        raw, score, lines = self._vote() if reason == "arrow" else (self._cur, self._cur_score, self._cur_lines)
        if reason == "next" and len(self._cur_frames) < 2 and self._rev < 2:
            # 1回しか読めていない文は確定しない（読み違いかもしれない）。ただし表示の途中で2回以上伸びた文は、
            # 読みが続けて揃っているので確定する（2026-12-07 育成23: 「あ! やせいの / トランセルが とびだしてき」が
            # 毎回伸びて、同じ表示を2回読めないまま次の文に替わり、捨てられた）
            self._committed_msg = True
            return None
        chars = ocr.line_chars(lines or [])
        text, fixes = correct(raw, chars)
        partial = reason == "next" and not TERMINAL.search(raw)
        extends = None
        if self._emitted and raw.startswith(self._emitted) and self.history and self.history[-1]["raw"] == self._emitted:
            extends = self.history.pop()["text"]
        self._committed_msg = True
        self.state = COMMITTED
        self.ready_reason = reason
        rec = {"t": datetime.datetime.now().isoformat(timespec="milliseconds"), "screen": self._msg_kind, "box": self._msg_box,
               "text": text, "raw": raw, "score": round(score, 3), "ready": reason, "partial": partial,
               "session_id": self.session_id, "message_id": self.message_id, "message_revision": self._rev,
               "battle_id": self.battle_id, "encounter_id": self.encounter_id,
               "frames": len(self._cur_frames), "latency_s": round(time.monotonic() - self._msg_t, 3)}
        if fixes:
            rec["fixes"] = fixes
        if extends:
            rec["extends"] = extends
        dup = False
        ps = self._prev_session
        if ps and not self.history and time.time() - self._t_start < RESTART_DUP_S and ps.get("text") == raw \
                and time.time() - ps.get("t_wall", 0) < RESTART_DUP_S:
            dup = True
            rec["dup_of_previous_session"] = ps.get("session_id")
        evs = [] if dup else parse(text)
        prev_types = set()
        if extends and self._last_commit and self._last_commit.get("message_id") == self.message_id:
            prev_types = {(e["type"], e.get("species"), e.get("move")) for e in self._last_commit.get("events", [])}
        out_ev = []
        for i, e in enumerate(evs):
            key = (e["type"], e.get("species"), e.get("move"))
            if key in prev_types:
                continue          # 伸びる前の文で出した出来事（二重にしない）
            e["mt"] = self._msg_t                 # この文が最初に見えた時刻（time.monotonic）。入れ替えより前の文を見分ける
            e["event_id"] = f"{self.session_id}:{self.message_id}:{self._rev}:{i}"
            e["message_id"] = self.message_id
            e["message_revision"] = self._rev
            e["battle_id"] = self.battle_id
            e["encounter_id"] = self.encounter_id
            e["committed"] = True
            e["partial"] = partial
            out_ev.append(e)
        rec["events"] = out_ev
        self._emitted = raw
        self._last_commit = rec
        self.history.append(rec)
        for e in out_ev:
            self.events.append(e)
        if self.write:
            self.path.parent.mkdir(exist_ok=True)
            with self.path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            for e in out_ev:
                self._ledger({"event_id": e["event_id"], "t": rec["t"], "type": e["type"], "species": e.get("species"),
                              "move": e.get("move"), "num": e.get("num"), "battle_id": self.battle_id,
                              "message_id": self.message_id, "partial": partial, "processed": False})
            self._save_state(rec)
            self._save_sample(rec)
            self._seq_note("commit", text=rec["text"], raw=rec["raw"], ready=reason, partial=partial,
                           fixes=rec.get("fixes"), dup=dup, events=[[e["type"], e["event_id"]] for e in out_ev])
        return rec

    # ---------- 時系列（評価・実機検証用） ----------
    def _seq_path(self):
        d = self.seq_dir / self.session_id
        d.mkdir(parents=True, exist_ok=True)
        return d

    def _seq_line(self, rec):
        try:
            with (self._seq_path() / "index.jsonl").open("a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        except Exception:
            pass

    def _seq_read(self, text, score, gba, kind, frame_id):
        """読み直したとき、読み（文・足切り・▼）が前と変わっていたら、GBA画像と結果を残す"""
        if not self.write or self.seq_dir is None or not self._fresh or self._last_read is None:
            return
        arrow = red_arrow(gba)
        status = "empty" if not text.strip() else ("rejected" if score < self.min_score else "read")
        key = (text, status, arrow)
        if key == self._seq_key:
            return
        self._seq_key = key
        rec = {"t": datetime.datetime.now().isoformat(timespec="milliseconds"), "mono": round(time.monotonic(), 3),
               "frame_id": frame_id if isinstance(frame_id, (int, str)) else None, "kind": status, "screen": kind,
               "box": self._last_read[4], "text": text, "score": round(float(score), 3), "arrow": arrow,
               "message_id": self.message_id, "rev": self._rev, "state": self.state, "battle_id": self.battle_id}
        if self._seq_n < self.seq_keep:
            name = f"{self.reads:06d}.png"
            try:
                cv2.imwrite(str(self._seq_path() / name), self._last_read[3])
                rec["file"] = name
                self._seq_n += 1
            except Exception:
                pass
        self._seq_line(rec)

    def _seq_note(self, kind, **kw):
        """確定・閉じた などの印（画像なし）"""
        if not self.write or self.seq_dir is None:
            return
        self._seq_line({"t": datetime.datetime.now().isoformat(timespec="milliseconds"), "mono": round(time.monotonic(), 3),
                        "kind": kind, "message_id": self.message_id, "rev": self._rev, "battle_id": self.battle_id, **kw})

    def _save_sample(self, rec):
        """確定した文のGBA画像と読んだ結果を残す（正解はまだ無い。scripts/ocr_eval.py で付ける）"""
        got = self._g_by_text.get(rec["raw"])
        if self.sample_dir is None or got is None or self._sample_n >= self.sample_keep:
            return
        g, used = got
        try:
            self.sample_dir.mkdir(parents=True, exist_ok=True)
            name = f"{self.session_id}_{self.message_id:05d}_{self._rev}.png"
            cv2.imwrite(str(self.sample_dir / name), g)
            with (self.sample_dir / "index.jsonl").open("a", encoding="utf-8") as f:
                f.write(json.dumps({"file": name, "box": used, "t": rec["t"], "raw": rec["raw"], "text": rec["text"],
                                    "score": rec["score"], "ready": rec["ready"], "partial": rec["partial"],
                                    "events": [e["type"] for e in rec["events"]]}, ensure_ascii=False) + "\n")
            self._sample_n += 1
        except Exception:
            pass

    def _close(self, reason):
        """文の枠が閉じた。確定していない文は next として確定する"""
        out = None
        if self._cur is not None and not self._committed_msg:
            out = self._commit("next")
        if self._cur is not None:
            self.state = CLOSED
            self._seq_note("close", reason=reason)
        else:
            self.state = EMPTY
        self._reset_message()
        self._sig = None
        self._seq_key = None
        if self.state == CLOSED:
            self._notify()
            self.state = EMPTY
        return out

    # ---------- 取り出す ----------
    def pop_events(self):
        with self._lock:
            out = list(self.events)
            self.events.clear()
            return out

    def pop_alerts(self):
        with self._lock:
            out = list(self.alerts)
            self.alerts.clear()
            return out

    def mark_processed(self, event, by="runner"):
        """出来事を処理した（状態に反映した）と記録する"""
        eid = event.get("event_id") if isinstance(event, dict) else event
        if not eid or eid in self.processed:
            return
        self.processed.add(eid)
        self._ledger({"event_id": eid, "processed": True, "by": by,
                      "t": datetime.datetime.now().isoformat(timespec="milliseconds")})
        self._snap_key, self._snap_t = None, 0.0     # 処理済みの印をすぐ表示へ送る
        self._notify()

    def recent(self, n=8):
        """最近の文（Claude に渡す要約用）"""
        with self._lock:
            return [r["text"].replace("\n", " ") for r in list(self.history)[-n:]]

    def reset_box(self):
        """枠が閉じた（フィールドに戻った）。次に同じ文が出ても新しい文として扱う"""
        with self._lock:
            self._close("reset")
            self._emitted = None

    def snapshot(self):
        """デバッグ表示用のいまの状態（表示途中の文・確定した文・文字ごとの候補・根拠）"""
        last = self.history[-1] if self.history else None
        chars = ocr.line_chars(self._cur_lines or []) if self._cur else []
        return {"state": self.state, "ready_reason": self.ready_reason, "typing": self._cur, "rev": self._rev,
                "message_id": self.message_id, "frames": len(self._cur_frames), "arrow_reads": len(self._arrow_reads),
                "score": round(self._cur_score, 3) if self._cur else None, "chars": chars, "box": self._msg_box,
                "battle_id": self.battle_id,
                "last": ({k: last.get(k) for k in ("t", "text", "raw", "ready", "partial", "fixes", "message_id", "latency_s")}
                         | {"events": [{"type": e["type"], "species": e.get("species"), "move": e.get("move"),
                                        "num": e.get("num"), "event_id": e["event_id"],
                                        "processed": e["event_id"] in self.processed} for e in last.get("events", [])]})
                if last else None,
                "alerts": [{"type": a["type"], "cond": a.get("cond"), "species": a.get("species")} for a in list(self.alerts)[-3:]],
                "cache": dict(ocr.cache_stats)}

    def _notify(self):
        if not self.on_state:
            return
        now = time.monotonic()
        key = (self.state, self._cur, self.message_id, len(self.history))
        if key == getattr(self, "_snap_key", None) and now - self._snap_t < 1.0:
            return
        if now - self._snap_t < 0.1 and self.state not in (COMMITTED, CLOSED):
            return
        self._snap_key, self._snap_t = key, now
        try:
            self.on_state(self.snapshot())
        except Exception:
            pass


def tail(n=20, path=STREAM):
    if not path.exists():
        return []
    lines = path.read_text(encoding="utf-8").splitlines()[-n:]
    return [json.loads(x) for x in lines if x.strip()]
