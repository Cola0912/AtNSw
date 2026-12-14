"""DRY_RUN 用の仮想ゲーム。Sim（pokefirered のスクリプトで動くフィールドシミュレータ）を、
キャプチャ画像のような 1920x1080 のフレームとして見せ、コントローラ入力で動かす。

目的: 自動進行の処理（位置推定・画面判定・経路の実行・会話の送り・はい/いいえ）を、実機に触れずに通しで試すこと。
- フィールド: 地形画像（data/templates）をプレイヤー位置で切り出す。NPC は描かない（位置推定と同じ前提）
- 会話・はい/いいえ・戦闘: 実機の撮影画像（リポジトリ最上位の work/）から切り出した枠を重ねる
- 実機の暗い表示をまねて、暗くしてノイズを足す（明るさ設定は実機でも変えない）
ここでの戦闘は「メッセージ数回 → コマンド → 攻撃」を3回繰り返すだけの簡略モデル。
"""
import math
from pathlib import Path

import cv2
import numpy as np

from common.paths import TEMPLATES
from navigation.pathfind import State
from navigation.world import DIR_NAME
from recognition.localize import PLAYER_PX, TILE, DEFAULT_RECT_1080, GBA_W, GBA_H
from simulation.fieldsim import Sim, DIR_BY_NAME

from common.paths import WORK  # noqa: E402
TURN_MS = 60         # これより短い押下は「向きを変えるだけ」（向きが違うとき）。実機の値は未確認
STEP_MS = 267        # 1マス歩く時間（16フレーム）
RUN_MS = 134         # 1マス走る時間（8フレーム）


def _gba(path):
    from recognition.localize import to_gba
    return to_gba(cv2.imread(str(path)))


class VirtualGame:
    def __init__(self, world, gs, pos, facing="DOWN", dark=0.1, noise=1.2, seed=0, labels=None, consts=None,
                 localizer=None, wild_rate=0.0, wild_shiny_rate=0.0):
        self.w = world
        self.localizer = localizer      # あれば、その地形画像（隣のマップを貼ったもの）で画面を作る
        self.run_hold = False           # B を押しながらの入力（走る）
        self.sim = Sim(world, labels=labels, consts=consts, gs=gs, yesno_default=1)
        m = world.maps[pos[0]]
        elev = pos[3] if len(pos) > 3 else int(m.elevation[pos[2], pos[1]])
        self.sim.enter_map(State(pos[0], pos[1], pos[2], elev, False), via="warp")
        self.sim.facing = DIR_BY_NAME[facing]
        self.dark, self.noise = dark, noise
        self.rng = np.random.default_rng(seed)
        self.mode = "field"          # field / dialog / yesno / battle / battle_menu / black
        self.queue = []              # これから出る画面の列（dialog / yesno:<答え> / battle / battle_menu）
        self.cursor = "yes"
        self.events = []             # 起きたこと（検証用）
        self.errors = []
        self._tmpl = {}
        self._dialog = _gba(WORK / "g2.png")[112:160]
        self._yesno = _gba(WORK / "s_r1.png")
        self._battle = _gba(WORK / "battle_log/220318.png")
        self._menu = _gba(WORK / "battle_log/220334.png")
        self.black_frames = 0
        self.wild_rate = wild_rate          # 草むらで1歩ごとに野生戦が起きる確率（DRY_RUN の稼ぎの検証用）
        self.wild_shiny_rate = wild_shiny_rate
        self.wild = None                    # いまの野生戦 {species, shiny, frame}
        self.run_armed = False
        self.text = None                    # いまの画面に描く文（"battle|文" の形で queue に入れる）
        self.lead = "ヒトカゲ"

    # ---------- 表示 ----------
    def _map_img(self, mid):
        if mid not in self._tmpl and self.localizer is not None and mid in self.localizer.full:
            self._tmpl[mid] = self.localizer.full[mid].astype(np.uint8)
        if mid not in self._tmpl:
            im = cv2.imread(str(TEMPLATES / f"{mid}.png"))
            P = 8 * TILE
            self._tmpl[mid] = cv2.copyMakeBorder(im, P, P, P, P, cv2.BORDER_CONSTANT, value=0)
        return self._tmpl[mid]

    def gba(self):
        if self.black_frames > 0:
            self.black_frames -= 1
            return np.zeros((GBA_H, GBA_W, 3), np.uint8)
        if self.mode in ("battle", "battle_menu"):
            g = (self._menu if self.mode == "battle_menu" else self._battle).copy()
            if self.wild:
                self._paste_mon(g)
            if self.text and self.mode == "battle":
                from recognition.ocr import render_text
                render_text(g, self.text, "battle")
            return g
        st = self.sim.state
        T = self._map_img(st.map_id)
        x0 = st.x * TILE - PLAYER_PX[0] + 8 * TILE
        y0 = st.y * TILE - PLAYER_PX[1] + 8 * TILE
        g = T[y0:y0 + GBA_H, x0:x0 + GBA_W].copy()
        cv2.rectangle(g, (PLAYER_PX[0] + 3, PLAYER_PX[1] - 6), (PLAYER_PX[0] + 12, PLAYER_PX[1] + 14), (40, 40, 200), -1)
        if self.mode in ("dialog", "yesno"):
            g[112:160] = self._dialog
        if self.mode == "yesno":
            g[64:114, 160:226] = self._yesno[64:114, 160:226]
            if self.cursor == "no":     # 矢印を「いいえ」の行へ動かす
                arrow = g[76:86, 169:177].copy()
                g[76:86, 169:177] = g[76:86, 179:187]
                g[91:101, 169:177] = arrow
        return g

    def _paste_mon(self, g):
        from recognition.battle import REGION, render
        x0, y0, x1, y1 = REGION
        g[y0:76, x0:x1] = g[y0 + 2, x0 + 2]          # 元の画像の相手を消す（背景の色で塗る。下の自分のHPバーは残す）
        img, m = render(self.wild["species"], self.wild["shiny"])
        ox, oy = 144, 10
        sub = g[oy:oy + 64, ox:ox + 64]
        sub[m.astype(bool)] = img[m.astype(bool)]

    def _maybe_wild(self):
        st = self.sim.state
        m = self.w.maps[st.map_id]
        if self.wild_rate <= 0 or m.encounter_type[st.y, st.x] != 1 or self.rng.random() >= self.wild_rate:
            return False
        from recognition.battle import encounter_species
        sp = encounter_species(st.map_id)
        if not sp:
            return False
        self.wild = {"species": sp[int(self.rng.integers(len(sp)))], "shiny": bool(self.rng.random() < self.wild_shiny_rate)}
        self.events.append({"kind": "wild", **self.wild})
        jp = self._jp(self.wild["species"])
        self.queue = [f"battle|やせいの {jp}が\nとびだしてきた!", f"battle|ゆけっ! {self.lead}!", "battle_menu",
                      f"battle|{self.lead}の\nひっかく!", "battle_menu", f"battle|{self.lead}の\nひっかく!",
                      f"battle|やせいの {jp}は\nたおれた!", f"battle|{self.lead}は 12 けいけんちを\nもらった!"]
        self._next()
        return True

    @staticmethod
    def _jp(species):
        from recognition.names import jp_of_species
        return jp_of_species().get(species, "?")

    def frame(self):
        g = self.gba().astype(np.float32)
        g = g * self.dark + 12 + self.rng.normal(0, self.noise, g.shape)
        g = np.clip(g, 0, 255).astype(np.uint8)
        x, y, w, h = DEFAULT_RECT_1080
        out = np.zeros((1080, 1920, 3), np.uint8)
        out[y:y + h, x:x + w] = cv2.resize(g, (w, h), interpolation=cv2.INTER_NEAREST)
        return out

    # ---------- 入力 ----------
    def _start_script(self, kind, info):
        self.events.append({"kind": kind, "pos": [self.sim.state.map_id, self.sim.state.x, self.sim.state.y],
                            "script": (info or {}).get("script") if isinstance(info, dict) else None,
                            "changes": (info or {}).get("changes", []) if isinstance(info, dict) else []})
        q = ["dialog", "dialog"]
        for c in (info or {}).get("changes", []) if isinstance(info, dict) else []:
            if isinstance(c, str) and c.startswith("answer="):
                q += [f"yesno:{c[7]}", "dialog"]
            if isinstance(c, str) and c.startswith("battle:"):
                q += ["battle", "battle_menu", "battle", "battle_menu", "battle", "battle_menu", "battle", "dialog"]
        self.queue = q
        self._next()

    def _next(self):
        if not self.queue:
            self.mode = "field"
            self.wild = None
            return
        n = self.queue.pop(0)
        n, _, self.text = n.partition("|")
        self.text = self.text or None
        if n.startswith("yesno:"):
            self.mode, self.expect, self.cursor = "yesno", n[6] == "1", "yes"
        else:
            self.mode = n

    def on_press(self, button, ms):
        if self.black_frames:
            return
        if self.mode == "field":
            if button in DIR_BY_NAME:
                d = DIR_BY_NAME[button]
                if self.sim.facing != d and ms < TURN_MS:
                    self.sim.turn(d)
                    self._maybe_wild()       # FRLG は向きを変えただけでも出現判定がある
                    return
                # 押している間に歩き始めた1マスは、離しても最後まで進む（16フレーム単位）
                walk_ms = ms if self.sim.facing == d else ms - TURN_MS
                m_ = self.w.maps[self.sim.state.map_id]
                run = self.run_hold and "FLAG_SYS_B_DASH" in self.sim.gs.flags and m_.header.get("allow_running")
                n = max(1, math.ceil(walk_ms / (RUN_MS if run else STEP_MS)))
                for _ in range(n):
                    before = self.sim.state.map_id
                    nlog = len(self.sim.log)
                    r, info = self.sim.walk(d)
                    if r == "warp" or self.sim.state.map_id != before and r == "warp":
                        self.black_frames = 2
                        self.events.append({"kind": "warp", "to": [self.sim.state.map_id, self.sim.state.x, self.sim.state.y]})
                        # 着いたマップの場面（MAP_SCRIPT_ON_FRAME_TABLE。グレンでマサキに誘われる等）は会話として見せる
                        scenes = [e for e in self.sim.log[nlog:] if e.get("ev") == "script"
                                  and e.get("kind") == "MAP_SCRIPT_ON_FRAME_TABLE" and e.get("changes")]
                        if scenes:
                            ch = [c for e in scenes for c in e.get("changes", [])]
                            self._start_script("scene", {"script": scenes[0].get("script"), "changes": ch})
                        break
                    if r in ("event", "trainer", "sign"):
                        self._start_script(r, info)
                        break
                    if r in ("bump", "pushed"):
                        if r == "pushed":
                            self.events.append({"kind": "boulder", "info": info})
                        break
                    if self._maybe_wild():
                        break
            elif button == "A":
                kind, info = self.sim.press_a()
                if kind in ("npc", "bg"):
                    self._start_script("talk:" + kind, info)
                elif kind == "surf":
                    self.events.append({"kind": "surf", "info": info})
                    self.queue = ["yesno:1", "dialog"]     # なみのりを つかいますか？ → はい → 〜の なみのり!
                    self._next()
                elif kind == "hidden_item":
                    self.events.append({"kind": "hidden_item", "info": info})
                    self.queue = ["dialog"]
                    self._next()
            return
        if self.mode == "yesno":
            if button in ("UP", "DOWN"):
                self.cursor = "yes" if button == "UP" else "no"
                return
            if button in ("A", "B"):
                ans = (self.cursor == "yes") if button == "A" else False
                if ans != self.expect:
                    self.errors.append(f"はい/いいえ の答えが手順と違う（手順 {'はい' if self.expect else 'いいえ'}・入力 {'はい' if ans else 'いいえ'}）")
                self.events.append({"kind": "answer", "yes": ans})
                self._next()
            return
        if self.mode == "battle_menu":
            if button == "RIGHT":
                self.run_armed = True
            elif button == "UP":
                self.run_armed = False
            elif button == "A":
                if self.wild and self.run_armed:
                    self.events.append({"kind": "wild_run", "species": self.wild["species"]})
                    self.queue = ["battle|うまく にげきれた!"]
                elif self.wild and self.queue.count("battle_menu") == 0:
                    self.events.append({"kind": "wild_defeated", "species": self.wild["species"]})
                self.run_armed = False
                self._next()
            return
        if button in ("A", "B"):     # dialog / battle のメッセージ送り
            self._next()

    def fly_to(self, map_id, x, y):
        """そらをとぶ で着地する（手持ちの画面・地図の操作は再現しない）。マップに入るときの台本は通常のワープと同じに動かす"""
        m = self.w.maps[map_id]
        self.sim.enter_map(State(map_id, x, y, int(m.elevation[y, x]), False), via="warp")
        self.sim.facing = DIR_BY_NAME["DOWN"]
        self.black_frames = 2
        self.mode = "field"
        self.events.append({"kind": "fly", "to": [map_id, x, y]})

    @property
    def pos(self):
        s = self.sim.state
        return [s.map_id, s.x, s.y, DIR_NAME[self.sim.facing]]
