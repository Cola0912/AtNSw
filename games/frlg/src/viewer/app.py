"""マップビューア（tkinter）。
起動: python scripts/viewer.py
操作:
- 左のリストでマップ選択（上の欄で検索）。レイヤは上部のラジオボタンで切替（生成済みPNGを表示）
- マウス移動: 座標とマスの属性を表示 / 左クリック: そのマスのNPC・ワープ・イベント情報
- ダブルクリック: ワープマスなら行き先マップへ移動
- S / G キー（またはボタン）: マウス位置を始点 / 終点に設定 → 「経路探索」で計算し、表示中マップ上に描画
- ホイール or +/- : ズーム
- 画像認識結果の表示は recognition モジュール実装後に対応（未実装）"""
import json
import sqlite3
import tkinter as tk
from dataclasses import fields
from tkinter import ttk

from PIL import Image, ImageDraw, ImageTk

from common.paths import DB_PATH, MAPS_IMG
from navigation.pathfind import Caps, Costs, Options, State, find_route
from navigation.world import World
from rendering.render import KINDS

TILE = 16


class Viewer(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("FRLG マップビューア")
        self.geometry("1400x900")
        self.world = World()
        self.con = sqlite3.connect(DB_PATH)
        self.con.row_factory = sqlite3.Row
        self.map_ids = sorted(self.world.maps)
        self.cur = None
        self.zoom = 2
        self.kind = tk.StringVar(value="terrain")
        self.start = None
        self.goal = None
        self.route = None
        self.mouse_tile = None
        self._build()
        self.select_map("MAP_PALLET_TOWN")

    # ---------- UI ----------
    def _build(self):
        left = ttk.Frame(self)
        left.pack(side="left", fill="y")
        self.search = tk.StringVar()
        self.search.trace_add("write", lambda *_: self._fill_list())
        ttk.Entry(left, textvariable=self.search, width=36).pack(fill="x")
        self.lb = tk.Listbox(left, width=40, exportselection=False)
        self.lb.pack(fill="y", expand=True)
        self.lb.bind("<<ListboxSelect>>", lambda e: self._on_list())
        self._fill_list()

        right = ttk.Frame(self)
        right.pack(side="right", fill="y")
        box = ttk.LabelFrame(right, text="経路")
        box.pack(fill="x")
        self.lbl_sg = ttk.Label(box, text="始点: -\n終点: -", justify="left")
        self.lbl_sg.pack(anchor="w")
        ttk.Button(box, text="始点(S)", command=self.set_start).pack(fill="x")
        ttk.Button(box, text="終点(G)", command=self.set_goal).pack(fill="x")
        self.caps = {k: tk.BooleanVar() for k in ("run", "surf", "cut", "rock_smash")}
        for k, v in self.caps.items():
            ttk.Checkbutton(box, text=k, variable=v).pack(anchor="w")
        self.npc_pol = tk.StringVar(value="block_all")
        ttk.Combobox(box, textvariable=self.npc_pol, values=["block_all", "block_unflagged", "ignore"],
                     state="readonly").pack(fill="x")
        self.ign_tr = tk.BooleanVar()
        ttk.Checkbutton(box, text="トレーナー視線を無視", variable=self.ign_tr).pack(anchor="w")
        cbox = ttk.LabelFrame(right, text="コスト")
        cbox.pack(fill="x")
        self.cost_vars = {}
        for f in fields(Costs):
            row = ttk.Frame(cbox)
            row.pack(fill="x")
            ttk.Label(row, text=f.name, width=14).pack(side="left")
            v = tk.StringVar(value=str(f.default))
            ttk.Entry(row, textvariable=v, width=8).pack(side="left")
            self.cost_vars[f.name] = v
        ttk.Button(right, text="経路探索", command=self.run_route).pack(fill="x")
        self.route_txt = tk.Text(right, width=44, height=22)
        self.route_txt.pack(fill="both", expand=True)

        center = ttk.Frame(self)
        center.pack(side="left", fill="both", expand=True)
        bar = ttk.Frame(center)
        bar.pack(fill="x")
        for k in KINDS:
            ttk.Radiobutton(bar, text=k, value=k, variable=self.kind, command=self.redraw).pack(side="left")
        self.info = ttk.Label(center, text="", anchor="w", justify="left")
        self.info.pack(fill="x")
        frame = ttk.Frame(center)
        frame.pack(fill="both", expand=True)
        self.canvas = tk.Canvas(frame, bg="black")
        xs = ttk.Scrollbar(frame, orient="horizontal", command=self.canvas.xview)
        ys = ttk.Scrollbar(frame, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(xscrollcommand=xs.set, yscrollcommand=ys.set)
        xs.pack(side="bottom", fill="x")
        ys.pack(side="right", fill="y")
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<Motion>", self.on_motion)
        self.canvas.bind("<Button-1>", self.on_click)
        self.canvas.bind("<Double-Button-1>", self.on_double)
        self.canvas.bind("<MouseWheel>", lambda e: self.set_zoom(self.zoom + (1 if e.delta > 0 else -1)))
        self.bind("<KeyPress-s>", lambda e: self.set_start())
        self.bind("<KeyPress-g>", lambda e: self.set_goal())
        self.bind("<KeyPress-plus>", lambda e: self.set_zoom(self.zoom + 1))
        self.bind("<KeyPress-minus>", lambda e: self.set_zoom(self.zoom - 1))
        self.detail = tk.Text(center, height=8)
        self.detail.pack(fill="x")

    def _fill_list(self):
        q = self.search.get().upper()
        self.lb.delete(0, "end")
        self._shown = [m for m in self.map_ids if q in m or q in (self.world.maps[m].header.get("mapsec_name_en") or "").upper()]
        for m in self._shown:
            self.lb.insert("end", m)

    def _on_list(self):
        sel = self.lb.curselection()
        if sel:
            self.select_map(self._shown[sel[0]])

    # ---------- 表示 ----------
    def select_map(self, mid):
        self.cur = mid
        self.redraw()

    def set_zoom(self, z):
        self.zoom = max(1, min(6, z))
        self.redraw()

    def redraw(self):
        if not self.cur:
            return
        p = MAPS_IMG / self.cur / f"{self.kind.get()}.png"
        img = Image.open(p).convert("RGB") if p.exists() else Image.new("RGB", (16, 16), (255, 0, 255))
        d = ImageDraw.Draw(img)
        if self.route and self.route.get("found"):
            pts = []
            st = self.route["start"]
            seq = [(st["map_id"], st["x"], st["y"])] + [(s["map_id"], s["x"], s["y"]) for s in self.route["steps"]]
            for mid, x, y in seq:
                if mid == self.cur:
                    pts.append((x * TILE + 8, y * TILE + 8))
                elif pts:
                    if len(pts) > 1:
                        d.line(pts, fill=(255, 255, 0), width=3)
                    pts = []
            if len(pts) > 1:
                d.line(pts, fill=(255, 255, 0), width=3)
        for tag, sg, col in (("S", self.start, (0, 255, 0)), ("G", self.goal, (255, 0, 0))):
            if sg and sg[0] == self.cur:
                x, y = sg[1], sg[2]
                d.rectangle([x * TILE, y * TILE, x * TILE + 15, y * TILE + 15], outline=col, width=3)
        img = img.resize((img.width * self.zoom, img.height * self.zoom), Image.NEAREST)
        self._photo = ImageTk.PhotoImage(img)
        self.canvas.delete("all")
        self.canvas.create_image(0, 0, image=self._photo, anchor="nw")
        self.canvas.configure(scrollregion=(0, 0, img.width, img.height))
        h = self.world.maps[self.cur].header
        self.title(f"FRLG マップビューア - {self.cur} ({h['width']}x{h['height']}) {h['map_type']}")

    def _tile_at(self, e):
        x = int(self.canvas.canvasx(e.x) // (TILE * self.zoom))
        y = int(self.canvas.canvasy(e.y) // (TILE * self.zoom))
        m = self.world.maps[self.cur]
        return (x, y) if m.inside(x, y) else None

    def tile_info(self, mid, x, y):
        m = self.world.maps[mid]
        b = int(m.behavior[y, x])
        return (f"{mid} ({x},{y})  衝突={m.collision[y, x]} 高さ={m.elevation[y, x]} "
                f"動作={self.world.bname.get(b, b)} 地形={m.terrain[y, x]} 遭遇種別={m.encounter_type[y, x]}")

    def on_motion(self, e):
        t = self._tile_at(e)
        self.mouse_tile = t
        if t:
            self.info.configure(text=self.tile_info(self.cur, *t))

    def objects_at(self, mid, x, y):
        out = []
        for tbl in ("warps", "npcs", "events", "hidden_items", "items", "trainers"):
            for r in self.con.execute(f"SELECT * FROM {tbl} WHERE map_id=? AND x=? AND y=?", (mid, x, y)):
                out.append((tbl, dict(r)))
        return out

    def on_click(self, e):
        t = self._tile_at(e)
        if not t:
            return
        self.detail.delete("1.0", "end")
        self.detail.insert("end", self.tile_info(self.cur, *t) + "\n")
        for tbl, r in self.objects_at(self.cur, *t):
            self.detail.insert("end", f"[{tbl}] " + json.dumps(r, ensure_ascii=False) + "\n")

    def on_double(self, e):
        t = self._tile_at(e)
        if not t:
            return
        for w in self.world.maps[self.cur].warps.get(t, []):
            if w["resolved"]:
                self.select_map(w["dest_map"])
                return

    # ---------- 経路 ----------
    def set_start(self):
        if self.mouse_tile:
            self.start = (self.cur, *self.mouse_tile)
            self._update_sg()

    def set_goal(self):
        if self.mouse_tile:
            self.goal = (self.cur, *self.mouse_tile)
            self._update_sg()

    def _update_sg(self):
        self.lbl_sg.configure(text=f"始点: {self.start}\n終点: {self.goal}")
        self.redraw()

    def run_route(self):
        if not (self.start and self.goal):
            return None
        costs = Costs(**{k: float(v.get()) for k, v in self.cost_vars.items()})
        caps = Caps(**{k: v.get() for k, v in self.caps.items()})
        opts = Options(npc_policy=self.npc_pol.get(), ignore_trainers=self.ign_tr.get())
        mid, x, y = self.start
        m = self.world.maps[mid]
        st = State(mid, x, y, int(m.elevation[y, x]), False)
        self.route = find_route(self.world, st, self.goal[0], self.goal[1:], costs, caps, opts)
        self.route_txt.delete("1.0", "end")
        r = self.route
        if not r.get("found"):
            self.route_txt.insert("end", "経路なし\n" + json.dumps(r, ensure_ascii=False, indent=1))
        else:
            self.route_txt.insert("end", f"コスト {r['cost']} / {r['num_steps']}手\n" + " → ".join(r["maps"]) + "\n\n")
            for i in r["instructions"]:
                self.route_txt.insert("end", json.dumps(i, ensure_ascii=False) + "\n")
            for wv in r["coord_event_warnings"]:
                self.route_txt.insert("end", "[注意] " + json.dumps(wv, ensure_ascii=False) + "\n")
        self.redraw()
        return r


def main(selftest=False):
    app = Viewer()
    if selftest:
        app.start = ("MAP_PALLET_TOWN", 6, 8)
        app.goal = ("MAP_ROUTE1", 12, 22)
        r = app.run_route()
        app.select_map("MAP_PALLET_TOWN")
        for k in KINDS:
            app.kind.set(k)
            app.redraw()
        app.update()
        ok = bool(r and r.get("found"))
        app.destroy()
        return ok
    app.mainloop()
    return True
