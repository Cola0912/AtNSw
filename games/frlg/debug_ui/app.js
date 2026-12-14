"use strict";
// FRLG デバッグ表示（OBS ブラウザーソース）。データは scripts/debug_server.py の WebSocket から受ける。
// ここで新しく認識はしない。自動攻略が実際に使った範囲・一致度・判断をそのまま描く。

const GAME_W = 1280, GAME_H = 720;           // OBS のシーンで映像キャプチャを置く大きさ（左上 0,0）
const params = new URLSearchParams(location.search);
if (params.get("preview")) document.body.classList.add("preview");
// OBS 以外のブラウザー（PC・スマホ）: ゲーム映像の代わりに認識の入力（GBA 画面）を出し、
// 幅が広ければ 1920x1080 の配置を画面に合わせて縮め、狭ければ（スマホ）縦に並べる
const WEB = !window.obsstudio && !params.get("obs");
// 幅は layout viewport（clientWidth）で見る。innerWidth は 1920px の配置に合わせて縮小表示された幅になることがある
const viewW = () => Math.min(window.innerWidth, document.documentElement.clientWidth || window.innerWidth);
const isPhone = () => WEB && viewW() < 1000;
function fitWeb() {
  const b = document.body, h = document.documentElement;
  h.classList.toggle("web", WEB); h.classList.toggle("phone", isPhone());
  if (WEB && !isPhone()) {
    const k = Math.min(viewW() / 1920, window.innerHeight / 1080);
    b.style.transform = `scale(${k})`; b.style.transformOrigin = "0 0";
  } else b.style.transform = "";
}
window.addEventListener("resize", fitWeb);

const S = { frame: null, battle: null, status: null, logs: [], inputs: [], records: {}, ocr: [],
            stopped: null, link: "NO_DATA", age: null, templates: null, mode: params.get("mode") || "auto",
            mapImg: {}, mapMeta: {}, frameTimes: [], lastFrameId: null, rxFrames: 0 };

const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const fmt = (v, d = 3) => (typeof v === "number" ? v.toFixed(d) : (v ?? "—"));
const pct = (v) => (typeof v === "number" ? Math.round(v * 100) + "%" : "不明");
// 種類・技は日本語名で出す（/api/names。見つからなければ英語の識別子）
let NAMES = { species: {}, moves: {}, pp: {}, evo_level: {}, base_hp: {} };
let UIC = { hp: { green: ["#73ffac", "#5ad583"], yellow: ["#ffe639", "#cdac08"], red: ["#ff7331", "#c53900"] } };
fetch("/api/ui_colors").then((r) => r.json()).then((j) => { UIC = j; dirty = true; }).catch(() => {});
fetch("/api/names").then((r) => r.json()).then((j) => { NAMES = j; dirty = true; }).catch(() => {});
const sp = (s) => {
  // 手持ちの uid（同じ種類の2匹目は SPECIES_X#2）は「名前(2)」と出す
  const [k, n] = String(s || "").split("#");
  if (k.startsWith("SPECIES_")) return (NAMES.species[k] || k.replace(/^SPECIES_/, "")) + (n ? `(${n})` : "");
  if (k.startsWith("MOVE_")) return NAMES.moves[k] || k.replace(/^MOVE_/, "");
  return k;
};
const hhmmss = (t) => (t ? new Date(t * 1000).toLocaleTimeString("ja-JP") : "—");
const UNK = '<span class="tag unk">UNKNOWN</span>';

// ---------------- 通信 ----------------
let ws = null;
function connect() {
  ws = new WebSocket(`ws://${location.host}/ws`);
  ws.binaryType = "arraybuffer";
  sentWant = null;
  // 文字は状態（JSON）、バイナリはサーバーが送り込む GBA 画面の JPEG
  ws.onmessage = (ev) => (typeof ev.data === "string" ? onMsg(JSON.parse(ev.data)) : onImg(ev.data));
  ws.onclose = () => { S.link = "SERVER_DOWN"; setTimeout(connect, 2000); };
  ws.onerror = () => ws.close();
}
function onMsg(m) {
  switch (m.type) {
    case "snapshot":
      S.frame = m.frame; S.battle = m.battle; S.logs = m.logs || []; S.inputs = m.inputs || [];
      if (m.ocr_state) S.ocrState = m.ocr_state;
      Object.assign(S, { link: m.link, age: m.age, records: m.records || {}, ocr: m.ocr || [], stopped: m.stopped, obs: m.obs,
                         imgSrc: m.img_src });
      break;
    case "frame":
      S.frame = m.frame;
      if (S.lastFrameId !== null && m.frame.frame_id < S.lastFrameId) S.frameTimes = [];   // 自動攻略を起動し直した
      S.lastFrameId = m.frame.frame_id;
      S.frameTimes.push([performance.now(), m.frame.frame_id]);
      if (S.frameTimes.length > 30) S.frameTimes.shift();
      S.rxFrames++;
      break;
    case "log": {
      const last = S.logs[S.logs.length - 1];
      if (last && last.text === m.log.text && last.cat === m.log.cat) S.logs[S.logs.length - 1] = m.log;
      else S.logs.push(m.log);
      if (S.logs.length > 60) S.logs.shift();
      renderLogs();
      return;
    }
    case "input":
      S.inputs.push(m.input); if (S.inputs.length > 60) S.inputs.shift();
      {
        // 押し始め（delay: 移動の入力はまとめて送られ、順に押される）から押し終わりまで点灯する
        const t0 = performance.now() + (m.input.delay || 0);
        (pressedAt[m.input.button] = pressedAt[m.input.button] || []).push([t0, t0 + Math.max(150, m.input.ms || 80)]);
      }
      return;
    case "battle":
      S.battle = S.battle && !S.battle.phase ? S.battle : {};
      // 新しい相手が出たら、前の相手の判断（技の選択など）は消す（古い相手の名前が残って見間違いに見えた）
      if (m.battle.phase === "encounter") S.battle = {};
      S.battle[m.battle.phase || "move"] = m.battle; break;
    case "stopped": S.stopped = m.stopped; break;
    case "ocr_state": S.ocrState = m.ocr_state; break;
    case "status":
      Object.assign(S, { link: m.link, age: m.age, records: m.records || {}, ocr: m.ocr || [], stopped: m.stopped, obs: m.obs,
                         imgSrc: m.img_src });
      break;
  }
  dirty = true;
}

// ---------------- 表示モード ----------------
function effectiveMode() {
  if (S.mode !== "auto") return S.mode;
  const scr = S.frame?.screen;
  if (S.frame?.in_battle || scr === "battle_menu" || scr === "battle") return "battle";
  return "simple";
}
document.querySelectorAll("#modes button").forEach((b) => b.onclick = () => { S.mode = b.dataset.mode; dirty = true; });

// ---------------- 座標変換（自動攻略と同じ式: localize.gba_rect） ----------------
function toScene(box, space, geom) {
  if (!geom) return null;
  let [x0, y0, x1, y1] = box;
  if (space === "gba") {
    const [rx, ry] = geom.gba_rect;
    x0 = rx + x0 * geom.scale_x; x1 = rx + x1 * geom.scale_x;
    y0 = ry + y0 * geom.scale_y; y1 = ry + y1 * geom.scale_y;
  } else if (space !== "capture") return null;
  const s = GAME_W / geom.capture_w;
  return [x0 * s, y0 * s, x1 * s, y1 * s];
}
const COLORS = { ok: "#4f4", fail: "#f44", low: "#fd2", info: "#5bf", unknown: "#999", unimplemented: "#777" };

function live() { return S.link === "LIVE"; }

function drawOverlay() {
  const c = $("overlay"); c.width = GAME_W; c.height = GAME_H;
  const g = c.getContext("2d"); g.clearRect(0, 0, GAME_W, GAME_H);
  const mode = effectiveMode();
  const f = S.frame;
  const banner = $("banner");
  const stale = !live();
  if (S.stopped) {
    banner.className = "stopped";
    banner.textContent = `停止: ${S.stopped.reason}（${hhmmss(S.stopped.t)}）`;
  } else if (stale) {
    // 自動攻略のデータが来ていなくても、OBS のスクリーンショットから画面は出している（debug_server の obs_feed）。
    // そのときは映像を隠さないよう、小さく短く出す
    const obsLive = S.link !== "SERVER_DOWN" && S.imgSrc === "obs" && gbaT && Date.now() - gbaT < 3000;
    banner.className = obsLive ? "stale obs" : "stale";
    banner.textContent = S.link === "SERVER_DOWN" ? "デバッグサーバーに接続できない"
      : obsLive ? `OBS の映像（実時間）・自動進行のデータなし（最終 ${hhmmss(S.frame?.t)}）`
      : `${S.link}（最終更新 ${hhmmss(S.frame?.t)}${S.age != null ? "、" + Math.round(S.age) + " 秒前" : ""}）`;
  } else banner.className = "hidden";
  if (!f || mode === "normal") return;
  const geom = f.geometry;
  if (!geom) return;
  g.lineWidth = 2;
  g.font = "14px 'Yu Gothic UI', sans-serif";
  // GBA 画面の切り出し範囲
  const r = toScene([0, 0, geom.gba_w, geom.gba_h], "gba", geom);
  g.setLineDash([6, 4]); g.strokeStyle = stale ? "#777" : "#5bf"; g.strokeRect(r[0], r[1], r[2] - r[0], r[3] - r[1]);
  g.setLineDash([]);
  label(g, r[0] + 4, r[1] + 16, `GBA 抽出範囲 ${geom.gba_rect.join(",")}（撮影 ${geom.capture_w}x${geom.capture_h}）`, "#5bf");
  for (const d of f.detections || []) {
    const isScreen = d.group === "screen";
    if (isScreen && !(mode === "detail" || mode === "perf")) continue;
    if (mode === "ocr" && d.group !== "ocr") continue;
    const b = toScene(d.box, d.space, geom); if (!b) continue;
    const col = stale ? "#777" : (COLORS[d.status] || "#fff");
    g.strokeStyle = col; g.lineWidth = isScreen ? 1 : 2;
    if (stale) g.setLineDash([4, 4]);
    g.strokeRect(b[0], b[1], b[2] - b[0], b[3] - b[1]); g.setLineDash([]);
    if (!isScreen || d.part === 0) {
      const sc = typeof d.score === "number" ? ` 一致度 ${d.score.toFixed(3)}` : "";
      const th = typeof d.threshold === "number" ? ` / しきい値 ${d.threshold.toFixed(3)}` : "";
      label(g, b[0], Math.max(14, b[1] - 3), `${d.label}${sc}${th}${stale ? " [STALE]" : ""}`, col);
    }
  }
  // 位置推定
  const L = f.localization;
  if (L && mode !== "ocr") {
    const ch = L.chosen;
    const txt = ch ? `${ch.map.replace("MAP_", "")} (${ch.x}, ${ch.y})  一致度 ${fmt(ch.score)} / しきい値 ${fmt(L.threshold)}`
                   + (L.margin != null ? `  第2候補との差 ${fmt(L.margin)}` : "") : "位置: 判定できない";
    label(g, r[0] + 4, r[3] - 8, txt, L.ok ? "#4f4" : "#f44", 16);
  }
}
function label(g, x, y, text, col, size = 14) {
  g.font = `${size}px 'Yu Gothic UI', sans-serif`;
  const w = g.measureText(text).width;
  g.fillStyle = "rgba(0,0,0,0.65)"; g.fillRect(x - 2, y - size, w + 4, size + 4);
  g.fillStyle = col; g.fillText(text, x, y);
}

// ---------------- パネル ----------------
function renderStatus() {
  const f = S.frame || {}, st = f.state || {};
  const sys = S.stopped ? "STOPPED" : (live() ? (st.system || "RUNNING") : S.link);
  const lastIn = S.inputs[S.inputs.length - 1];
  const inAge = lastIn ? (Date.now() / 1000 - lastIn.t) : null;
  const fps = loopRate();
  const geom = f.geometry;
  const rows = [
    ["状態", `<span class="big state-${sys}">${sys}</span>`],
    ["モード", esc(st.mode || "UNKNOWN")],
    ["最終更新", `${hhmmss(f.t)}${S.age != null ? `（${S.age.toFixed(1)} 秒前）` : ""}`],
    ["停止理由", S.stopped ? `<span class="fail">${esc(S.stopped.reason)}</span>` : "—"],
    ["Claude への引き継ぎ", S.stopped ? '<span class="low">待ち（停止中）</span>' : "不要"],
    ["frame_id", f.frame_id ?? "—"],
    ["COM4", lastIn ? `入力送信 ${inAge.toFixed(1)} 秒前` : UNK],
    ["M5Stack（ESP32）", padCell(st.pad)],
    ["OBS 接続", obsCell(S.obs)],
    ["映像", geom ? `${geom.capture_w}x${geom.capture_h}、カメラ ${esc(st.camera ?? "?")}` : UNK],
    ["GBA 画面の出どころ", S.imgSrc === "obs" ? "OBS のスクリーンショット（自動進行の画像なし）"
      : S.imgSrc === "runner" ? "自動進行（認識の入力）" : "—"],
    ["認識の回数", fps ? `${fps.toFixed(1)} 回/秒` : "—"],
    ["入力遅延", latencyCell(f.perf && f.perf.latency)],
    ["マップ", esc((f.pos && f.pos[0]) || "—")],
    ["X, Y", f.pos ? `${f.pos[1]}, ${f.pos[2]}` : "—"],
    ["向き", facingCell(f)],
    ["乱数", esc(f.rng || "—")],
    ["画面の分類", esc(f.screen || "—")],
    ["目的", esc(st.goal || "—")],
    ["次の行動", esc(st.next_action || "—")],
    ["戦闘中", f.in_battle ? esc(f.in_battle) : "いいえ"],
    ["場のポケモン", esc(sp(f.active) || "—")],
  ];
  $("status").innerHTML = rows.map(([k, v]) => `<div><b>${k}</b>${v}</div>`).join("");
}
const DIR_JA = { UP: "↑ 上", DOWN: "↓ 下", LEFT: "← 左", RIGHT: "→ 右" };
const ago = (t) => (t ? `${Math.max(0, Date.now() / 1000 - t).toFixed(0)} 秒前` : "");
function padCell(p) {
  // M5Stack（ESP32 の自作ファーム）: 起動時と 60 秒ごと（入力を送っていないとき）に接続状態を問い合わせた結果
  if (!p) return `${UNK}<small>（自動攻略から未受信）</small>`;
  const conn = p.error ? `<span class="fail">問い合わせ失敗</span>`
    : p.connected == null ? "" : p.connected && p.ready ? '<span class="ok">Switch と接続・操作可</span>'
    : p.connected ? '<span class="low">接続（準備中）</span>' : '<span class="fail">Switch と未接続</span>';
  return `${conn} <small>${esc(p.name || "?")} fw ${esc(p.firmware ?? "?")}・${esc(p.port || "")}`
    + `${p.keepalive ? "・スリープ防止 " + esc(p.keepalive) : ""}（${ago(p.t)}）</small>`;
}
function obsCell(o) {
  // デバッグサーバーが 15 秒ごとに OBS へつないで読むだけ（設定は変えない）
  if (!o) return `${UNK}<small>（確認待ち）</small>`;
  if (!o.ok) return `<span class="fail">つながらない</span> <small>${esc(o.error || "")}（${ago(o.t)}）</small>`;
  const yn = (v, on, off) => (v == null ? "?" : v ? on : off);
  return `<span class="ok">接続</span> <small>OBS ${esc(o.version)}・シーン ${esc(o.scene)}・仮想カメラ ${yn(o.virtualcam, "出力中", '<span class="fail">停止</span>')}`
    + `・表示ソース ${yn(o.browser_source, "あり", '<span class="fail">なし</span>')}${o.record ? "・録画中" : ""}${o.stream ? "・配信中" : ""}`
    + `・応答 ${fmt(o.rtt_ms, 0)} ms（${ago(o.t)}）</small>`;
}
function latencyCell(l) {
  // 向きの合った歩きの入力を送ってから、撮影した画面全体が動き出すまで（M5Stack・Switch・キャプチャーの遅れの合計）
  if (!l) return `<span class="unk">未計測</span><small>（歩くと測る。参考: 以前の実測 約 0.2 秒）</small>`;
  return `<b>${(l.median / 1000).toFixed(2)} 秒</b> <small>（中央値、直近 ${l.n} 回・最小 ${l.min} / 最大 ${l.max} ms・最後 ${l.last} ms）</small>`;
}
function facingCell(f) {
  // runner の向き（入力から決めた値）と、画面の主人公の絵から読んだ向き
  const fr = f.facing, fi = f.facing_img;
  const rec = typeof fr === "string" ? DIR_JA[fr] || esc(fr)
    : Array.isArray(fr) ? `旋回中（${fr.map((d) => DIR_JA[d] || d).join("・")} のどれか）` : null;
  let img = "";
  if (fi) {
    img = fi.dir ? `${DIR_JA[fi.dir]} <small>（画像 一致度 ${fmt(fi.score, 2)}・差 ${fmt(fi.margin, 2)}）</small>`
      : `<span class="unk">画像では不明</span> <small>（最良 ${DIR_JA[fi.best] || "?"} ${fmt(fi.score, 2)} / しきい値 ${fi.accept}）</small>`;
    if (fi.dir && typeof fr === "string" && fi.dir !== fr) img += ' <span class="fail">記録と食い違い</span>';
  }
  if (!rec && !img) return f.screen === "field" ? UNK : `<span class="unk">—</span><small>（フィールドでない）</small>`;
  return [rec ? `記録 ${rec}` : `記録 ${UNK}`, img].filter(Boolean).join("　");
}
function loopRate() {
  const t = S.frameTimes; if (t.length < 2) return null;
  const [t0, i0] = t[0], [t1, i1] = t[t.length - 1];
  return t1 > t0 ? (i1 - i0) / ((t1 - t0) / 1000) : null;
}

function renderScreen() {
  const f = S.frame || {};
  const sc = f.screen_scores || {}, th = f.screen_thresholds || {};
  const names = Object.keys(sc).sort((a, b) => sc[b] - sc[a]);
  let h = `<table><tr><th>分類</th><th class="num">一致度</th><th class="num">しきい値</th><th>判定</th></tr>`;
  for (const n of names.slice(0, 7)) {
    const ok = th[n] != null && sc[n] >= th[n];
    h += `<tr><td>${n}</td><td class="num">${fmt(sc[n])}</td><td class="num">${fmt(th[n])}</td><td class="${ok ? "ok" : "fail"}">${ok ? "成立" : "不成立"}</td></tr>`;
  }
  h += `</table><div>結果: <b>${esc(f.screen || "—")}</b>　<small>（上位7件 / 全${names.length}件。TM_CCOEFF_NORMED、一致度は確率ではない）</small></div>`;
  const L = f.localization;
  if (L) {
    h += `<table><tr><th>位置の候補</th><th class="num">一致度</th><th class="num">ずれ</th></tr>`;
    (L.candidates || []).forEach((c, i) => {
      h += `<tr><td>${i + 1}. ${c.map.replace("MAP_", "")} (${c.x},${c.y})</td><td class="num">${fmt(c.score)}</td><td class="num">${c.offset}</td></tr>`;
    });
    h += `</table><div>しきい値 ${fmt(L.threshold)}（低一致の例外 ${fmt(L.low_accept)}）　第1・第2候補の差 ${fmt(L.margin)}　${L.ok ? '<span class="ok">採用</span>' : '<span class="fail">不採用</span>'}</div>`;
  }
  $("screen").innerHTML = h;
}

function renderPerf() {
  const f = S.frame || {}, t = f.timing_ms || {}, p = f.perf || {};
  const lag = f.t ? (Date.now() / 1000 - f.t) : null;
  const ms = (v, d = 1) => (typeof v === "number" ? v.toFixed(d) + " ms" : "—");
  $("perf").innerHTML = `<table>
    <tr><td>撮影の取得</td><td class="num">${ms(t.capture)}</td></tr>
    <tr><td>画面の分類</td><td class="num">${ms(t.classify)}</td></tr>
    <tr><td>位置推定</td><td class="num">${ms(t.localize)}</td></tr>
    <tr><td>認識1回の合計</td><td class="num">${ms(t.total)}</td></tr>
    <tr><td>テレメトリー送信</td><td class="num">${ms(p.send_ms, 3)}</td></tr>
    <tr><td>結果が届くまで</td><td class="num">${lag != null ? (lag * 1000).toFixed(0) + " ms" : "—"}</td></tr>
    <tr><td>映像との時間差（撮影からの経過）</td><td class="num">${ms(f.frame_age_ms)}</td></tr>
    <tr><td>入力遅延（中央値）</td><td class="num">${f.perf && f.perf.latency ? ms(f.perf.latency.median, 0) : "—"}</td></tr></table>
    <small>送信 ${p.sent ?? "—"} / 破棄 ${p.dropped ?? "—"}　表示の受信 ${S.rxFrames}</small>`;
}

// 手持ちの HP は、いちばん新しい情報を使う: 手持ち画面で読んだ値 / 戦闘画面で読んだ値 / 実行中の記録 / 回復した
const hpSeen = {};          // species -> {v, t, src}
function noteHp(species, v, t, src) {
  if (!species || typeof v !== "number" || !t) return;
  const cur = hpSeen[species];
  if (!cur || t >= cur.t) hpSeen[species] = { v, t, src };
}
// 手持ちの1匹を区別する名前（runner の uid_of と同じ）。HP・PP・場に出ているかはこれで引く
const uidOf = (p) => p.uid || p.species;
// 状態異常の色（ゲームの状態アイコンの色に近づけた）
const COND_COL = { どく: "#a040c0", もうどく: "#7a1fa0", まひ: "#c8a800", やけど: "#e05020", ねむり: "#808080", こおり: "#40a8d8", こんらん: "#e08a00", メロメロ: "#e8508a" };
const condBadges = (lst) => (lst || []).map((c) => `<span class="cond" style="background:${COND_COL[c] || "#666"}">${esc(c)}</span>`).join("");
function collectHp(party) {
  for (const p of party) {
    if (p.hp_frac_seen != null && p.screen_seen_at) noteHp(uidOf(p), p.hp_frac_seen, Date.parse(p.screen_seen_at) / 1000, "手持ち画面");
  }
  const f = S.frame;
  if (f && f.party_live && f.party_live.member_hp) {
    for (const [k, v] of Object.entries(f.party_live.member_hp)) noteHp(k, v, f.t, "実行中の記録");
  }
  const all = (S.battle && !S.battle.phase) ? S.battle : {};
  for (const b of Object.values(all)) {
    const who = b.active || b.species;
    if (who && typeof b.my_hp === "number") noteHp(who, b.my_hp, b.t, "戦闘画面");
  }
  for (const l of S.logs) {
    if (l.text && l.text.includes("回復した")) for (const p of party) noteHp(uidOf(p), 1.0, l.t, "回復");
  }
}
const cancelSet = () => new Set((S.frame?.state?.cancel_evolution) || ["SPECIES_CHARMANDER"]);
// 最大HP: 種族値・レベル・努力値から。個体値は分からないので 0〜31 の幅。
// 過去に画面で見た HP（stats_seen と stats_seen_level）があれば、それに合う個体値だけに絞る
function maxHp(p, evHp) {
  const b = NAMES.base_hp && NAMES.base_hp[p.species];
  if (!b || !p.level) return null;
  const f = (iv, lv, ev) => Math.floor((2 * b + iv + Math.floor(ev / 4)) * lv / 100) + lv + 10;
  let ivs = [...Array(32).keys()];
  // 戦闘画面の数字で、いまのレベルの最大HPを見ていれば、それが答え
  if (p.hp_seen && p.hp_seen.max && p.hp_seen.level === p.level) return { lo: p.hp_seen.max, hi: p.hp_seen.max };
  const obs = [];
  if (p.stats_seen && p.stats_seen.HP && p.stats_seen_level) obs.push([p.stats_seen.HP, p.stats_seen_level]);
  if (p.hp_seen && p.hp_seen.max && p.hp_seen.level) obs.push([p.hp_seen.max, p.hp_seen.level]);
  for (const [seen, sl] of obs) {
    const ok = ivs.filter((iv) => [0, 1, 2, 3].some((e) => f(iv, sl, Math.max(0, evHp - e * 4)) === seen));
    if (ok.length) ivs = ok;
  }
  const v = ivs.map((iv) => f(iv, p.level, evHp));
  return { lo: Math.min(...v), hi: Math.max(...v) };
}
let partyHtml = "";
// ---------------- ストーリーの進み具合 ----------------
// 記録ファイルから組み立てた見込み（src/state/progress.py）。実機の画面で確かめた値ではない
function renderProgress() {
  // 戦闘中は戦闘AIの判断の欄に場所を譲る（右の列の高さが足りない）
  $("pProgress").style.display = effectiveMode() === "battle" && !document.body.classList.contains("phone") ? "none" : "";
  const g = S.records?.progress;
  if (!g) { $("progress").innerHTML = UNK; return; }
  if (g.error) { $("progress").innerHTML = `<span class="fail">${esc(g.error)}</span>`; return; }
  const bar = (n, t) => (n != null && t) ? `<span class="bar"><i style="width:${Math.min(100, 100 * n / t)}%"></i></span>` : "";
  const num = (n, t) => n == null ? UNK : `${n}${t ? ` / ${t}` : ""}`;
  const st = g.stage;
  const stage = st ? `${esc(st.stage)}（${st.index}/${st.total}・手順 ${st.finished ? st.ops : st.op}/${st.ops}${st.finished ? "・済み" : ""}）`
    + (st.next ? ` <small class="low">次 ${esc(st.next)}</small>` : "") : UNK;
  const badges = g.badges == null ? UNK : ["グレー", "ブルー", "オレンジ", "レインボー", "ピンク", "ゴールド", "クリムゾン", "グリーン"]
    .map((b) => `<span class="badge${g.badges.includes(b) ? " on" : ""}" title="${b}バッジ"></span>`).join("") + ` ${g.badges.length}/${g.badge_total}`;
  const it = g.items || {}, rng = g.rng || {};
  const rows = [
    ["段階", stage, "wide"],
    ["バッジ", badges],
    ["図鑑（捕まえた）", num(g.dex_caught, g.dex_total) + bar(g.dex_caught, g.dex_total)],
    ["わざマシン", num((g.tms || []).length, g.tm_total) + bar((g.tms || []).length, g.tm_total)],
    ["道具", `${it.total_got ?? "?"}（落ちている ${num(it.ball, it.ball_total)}・隠し ${num(it.hidden, it.hidden_total)}・もらう ${it.gift ?? "?"}）`, "wide"],
    ["乱数調整", `済み ${(rng.done || []).length}（${esc((rng.done || []).join("・") || "—")}）・待ち ${(rng.pending || []).length}`, "wide"],
    ["メールバグ", g.mail_glitch ? '<span class="ok">済み</span>' : "まだ"],
    ["任意コード実行", g.ace ? '<span class="ok">済み</span>' : "まだ"],
  ];
  $("progress").innerHTML = rows.map(([k, v, c]) => `<div${c ? ` class="${c}"` : ""}><b>${k}</b>${v}</div>`).join("");
  $("progressNote").textContent = g.computed_at ? `記録から（${g.computed_at.slice(11)}）` : "";
}

function renderParty() {
  const party = (S.records.party || []).slice(0, 6), tally = S.records.tally || {};
  collectHp(party);
  // 場のポケモン: runner の値。無ければ直近60秒の戦闘AIの判断にあるもの
  const bm = S.battle && !S.battle.phase ? S.battle.move : null;
  const active = S.frame?.active || (bm && bm.t && Date.now() / 1000 - bm.t < 60 && S.frame?.in_battle ? bm.active : null);
  const live = S.frame?.party_live || {};
  const cancel = cancelSet();
  const ppOf = (p, i) => { const l = live.pp && live.pp[uidOf(p)]; return l ? l[i] : (p.pp ? p.pp[i] : null); };
  const isLow = (cur, mx) => cur != null && mx && cur <= Math.max(2, mx * 0.2);
  let h = '<div class="pl">';
  for (const p of party) {
    const u = uidOf(p), hs = hpSeen[u], hp = hs ? hs.v : null, faint = hp === 0;
    const evHp = (tally.mon === p.species && tally.ev) ? (tally.ev.HP || 0) : ((p.evs && p.evs.HP) || 0);
    const mx = maxHp(p, evHp);
    let num = "?/?";
    if (mx) {
      const m = Math.round((mx.lo + mx.hi) / 2);
      const cur = hp == null ? "?" : Math.max(hp > 0 ? 1 : 0, Math.round(hp * m));
      num = `${mx.lo === mx.hi ? "" : "約"}${cur}/${mx.lo === mx.hi ? mx.lo : m}`;
    }
    // 戦闘画面の数字で読めた HP（いまの割合と合っているときだけ。回復などで変わったら使わない）
    const ex = live.member_hp_exact && live.member_hp_exact[u];
    if (ex && hp != null && Math.abs(ex[0] / ex[1] - hp) < 0.01) {
      num = `${ex[0]}/${ex[1]}`;
    }
    const col = hp == null ? null : hp > 0.5 ? UIC.hp.green : hp > 0.2 ? UIC.hp.yellow : UIC.hp.red;
    const g = p.gender === "M" ? '<span class="m">♂</span>' : p.gender === "F" ? '<span class="f">♀</span>' : "";
    const el = NAMES.evo_level[p.species];
    const evo = el ? (cancel.has(p.species) ? `<span class="ev no">Lv${el} 進化×</span>` : `<span class="ev yes">Lv${el} 進化</span>`) : "";
    const mv = [0, 1, 2, 3].map((i) => {
      const m = (p.moves || [])[i];
      if (!m) return '<div class="none">—</div>';
      const cur = ppOf(p, i), mp = NAMES.pp[m];
      return `<div>${esc(sp(m))}<span class="pp${isLow(cur, mp) ? " low" : ""}">${cur ?? "?"}/${mp ?? "?"}</span></div>`;
    }).join("");
    h += `<div class="slot${u === active ? " act" : ""}${faint ? " faint" : ""}">
      <div class="ic" style="background-image:url('/ui/icon/${p.species}.png')"></div>
      <div><div class="nm">${esc(sp(p.species))}${p.shiny ? ' <span style="color:#ffe66a">★</span>' : ""} <small>Lv${p.level ?? "?"}</small> ${g}${evo}${condBadges(live.conds && live.conds[u])}</div>
        <div class="hpline"><span class="lab">HP</span><span class="hb">${col ? `<i style="width:${hp * 100}%;background:${col[0]}"></i>` : ""}</span><span class="num">${faint ? "ひんし" : num}</span></div></div>
      <div class="mv">${mv}</div></div>`;
  }
  h += "</div>";
  if (h !== partyHtml) { $("party").innerHTML = h; partyHtml = h; }
  // 見出しの下: 努力値・ボール・HP の出どころ
  const ev = tally.ev || {};
  let head = "";
  if (tally.mon) {
    const total = Object.values(ev).reduce((a, b) => a + b, 0);
    const off = Object.entries(ev).filter(([k]) => k !== "SpAttack" && k !== "Speed").reduce((a, [, v]) => a + v, 0);
    head += `${esc(sp(tally.mon))}の努力値 とくこう <b>${ev.SpAttack || 0}</b>/252 すばやさ <b>${ev.Speed || 0}</b>/252（ほか ${off}・残り ${510 - total}）　`;
  }
  head += `ボール ×${tally.balls ?? "?"}`;
  if (live.status_bad) head += '　<span class="fail">状態異常あり → 回復へ</span>';
  $("partyHead").innerHTML = head;
  const srcs = party.map((p) => hpSeen[uidOf(p)]).filter(Boolean).sort((a, b) => b.t - a.t);
  $("partyNote").textContent = (srcs.length ? `HP: ${srcs[0].src}（${hhmmss(srcs[0].t)}）` : "") + "　実数値はHPバーと能力値の計算から（約=個体値が未確定）";
}

const STAGE_JA = { Attack: "攻", Defense: "防", Speed: "速", SpAttack: "特攻", SpDefense: "特防", Accuracy: "命中", Evasion: "回避" };
function stageBadges(st) {
  if (!st) return "";
  return Object.entries(st).filter(([, v]) => v).map(([k, v]) =>
    ` <span class="cond" style="background:${v > 0 ? "#2f6f3a" : "#7a3030"}">${STAGE_JA[k] || k}${v > 0 ? "+" : ""}${v}</span>`).join("");
}
function renderBattle() {
  const all = (S.battle && !S.battle.phase) ? S.battle : {};
  if (!Object.keys(all).length) { $("battle").innerHTML = "戦闘の判断はまだ無い"; return; }
  let h = "";
  for (const ph of ["encounter", "move", "stay", "switch"]) if (all[ph]) h += battleSection(all[ph]);
  $("battle").innerHTML = h;
}
const BALL_JA = { ITEM_POKE_BALL: "モンスターボール", ITEM_GREAT_BALL: "スーパーボール", ITEM_ULTRA_BALL: "ハイパーボール" };
function catchLine(c) {
  // battle.catch（pokefirered の Cmd_handleballthrow と同じ式）。最大HPは個体値15の推定
  if (!c || !c.balls) return "";
  const parts = Object.entries(c.balls).map(([k, v]) => `${BALL_JA[k] || k} <b>${(v * 100).toFixed(1)}%</b>`);
  return `<div>捕獲確率の推定（1 回）: ${parts.join("　")} <small>（捕獲率 ${c.rate}・HP ${pct(c.hp_frac)}・Lv ${c.level}${c.conds.length ? "・" + esc(c.conds.join("/")) : ""}。${esc(c.note)}）</small></div>`;
}
function battleSection(b) {
  const old = b.t ? (Date.now() / 1000 - b.t) : null;
  let h = `<div><small>${{ encounter: "相手の判定", move: "技の選択", stay: "居続ける判断", switch: "交代の判断" }[b.phase] || b.phase}　${hhmmss(b.t)}（${old != null ? old.toFixed(0) : "?"} 秒前）</small></div>`;
  const o = b.opp || {};
  if (b.phase === "encounter") {
    h += `<div>${b.kind === "trainer" ? "トレーナー" : "野生"}の相手: <b>${sp(o.species)}</b> ${o.gender || ""}${o.level ? " Lv " + o.level : ""}
      色違い=${o.shiny === false ? '<span class="ok">いいえ</span>' : o.shiny == null ? "—" : '<span class="fail">' + o.shiny + "</span>"}
      <small>（種類の根拠: ${esc(b.src || "?")}）</small></div>`;
  }
  if (b.phase === "move") {
    const lvl = (b.table || []).find((r) => r.opp_level != null);
    const lsrc = b.opp_level_src || (lvl && lvl.opp_level_src) || "出現表の中央";
    h += `<div>相手: <b>${sp(o.species)}</b> ${o.gender || ""} 色違い=${o.shiny === false ? '<span class="ok">いいえ</span>' : o.shiny == null ? "—" : '<span class="fail">' + o.shiny + "</span>"}
      Lv ${lvl ? lvl.opp_level : "?"}<small>（${esc(lsrc)}）</small> ${condBadges(S.frame?.party_live?.opp_conds)}${stageBadges(b.stages?.opp)}　自分: ${sp(b.active)} HP ${pct(b.my_hp)} ${condBadges(S.frame?.party_live?.conds?.[b.active])}${stageBadges(b.stages?.me)}
      　先手: ${b.first === "me" ? '<span class="ok">自分</span>' : b.first === "opp" ? '<span class="fail">相手</span>' : b.first === "tie" ? "同速" : "?"}</div>`;
    h += `<table><tr><th>技</th><th class="num">ダメージ</th><th class="num">相手HP</th><th class="num">命中</th><th class="num">1発</th><th class="num">2発まで</th><th class="num">倒すまで</th><th class="num">相性</th><th class="num">PP</th></tr>`;
    for (const r of (b.table || []).filter((r) => r.move)) {
      if (r.skipped) { h += `<tr><td>${sp(r.move)}</td><td colspan="8" class="unk">選ばない（${r.skipped}）</td></tr>`; continue; }
      const ch = r.move === b.chosen;
      const dmg = r.max === 0 ? "補助技" : `${r.min}〜${r.max}`;
      const eff = r.eff == null ? "?" : r.eff > 1 ? `<span class="ok">×${r.eff}</span>` : r.eff < 1 ? `<span class="fail">×${r.eff}</span>` : `×${r.eff}`;
      h += `<tr class="${ch ? "ok" : ""}"><td>${ch ? "▶ " : ""}${sp(r.move)}</td><td class="num">${dmg}</td><td class="num">${r.opp_hp ?? "?"}</td><td class="num">${pct(r.acc)}</td>
        <td class="num">${fmt(r.ko, 2)}</td><td class="num">${fmt(r.ko2, 2)}</td><td class="num">${r.turns == null ? "—" : fmt(r.turns, 2) + " ターン"}</td><td class="num">${eff}</td><td class="num">${r.pp_left ?? "?"}</td></tr>`;
    }
    h += `</table><div>方針: ${esc(b.policy)}　逃走: ${esc(b.flee)}　捕獲: ${esc(b.catch)}　ターン ${b.turn ?? "—"}</div>${catchLine(b.catch_prob)}
      <div>選択理由: ${esc(b.reason)}</div><div><small>倒すまでのターン数は命中・急所（1/16）・乱数（85〜100%）込みの期待値。相手の個体値は野生 15・トレーナーはデータの値（推定）</small></div>`;
  } else if (b.phase === "stay") {
    const inc = b.incoming || [];
    h += `<div>居続けてよいか（安全監視）: ${b.ok ? '<span class="ok">可</span>' : '<span class="fail">不可</span>'}　${esc(b.reason || "")}</div>
      <table><tr><td>対象</td><td>${sp(b.species)} HP ${pct(b.my_hp)}（最大HP 少なめの見積もり ${b.my_max_hp_low ?? "?"}）</td></tr>
      <tr><td>相手の1回の最大被ダメージ（急所なし）</td><td>${inc[0] ?? "?"}</td></tr>
      <tr><td>急所時の被ダメージ</td><td>${Array.isArray(inc[1]) ? inc[1].join("〜") : "?"}</td></tr>
      <tr><td>急所で倒される確率</td><td>${b.detail && b.detail.risk != null ? (b.detail.risk * 100).toFixed(2) + "%" : "?"}（上限 ${b.ko_risk_max ?? "?"}）</td></tr></table>`;
  }
  if (b.phase === "switch") {
    h += `<div>理由: ${esc(b.why)}　相手の残りHP ${pct(b.opp_hp)}　選んだ交代先: <b>${b.chosen ? sp(b.chosen) : "なし（交代しない）"}</b></div>
      <table><tr><th>候補</th><th class="num">HP</th><th class="num">被ダメージ最大</th><th class="num">急所</th><th>与ダメージ（急所込み最大）</th><th>可否・理由</th></tr>`;
    for (const c of b.candidates || []) {
      const d = c.detail || {}, e = c.est || {};
      h += `<tr><td>${sp(c.species)}</td><td class="num">${pct(c.hp)}${d.hp != null ? `（少なめ ${d.hp}）` : ""}</td><td class="num">${d.normal_max ?? "?"}</td>
        <td class="num">${d.crit ? d.crit.join("〜") : "?"}${d.risk != null ? `（倒される ${(d.risk * 100).toFixed(1)}%）` : ""}</td>
        <td>${c.move ? `${sp(c.move)} ${e.max_crit ?? "?"}（相手の残り少なめ ${e.hp ?? "?"}）` : "—"}</td>
        <td class="${c.ok ? "ok" : "fail"}">${c.ok ? "可" : "不可"}: ${esc(c.reason)}</td></tr>`;
    }
    h += `</table>${catchLine(b.catch_prob) || "<div>捕獲確率の推定: —（トレーナー戦・レベル不明）</div>"}`;
  }
  return h;
}

// 文の状態（textwatch.py）: 表示途中 → 一時的に安定 → 表示完了 → 確定 → 枠が閉じた
const OCR_STATE = { EMPTY: ["文なし", ""], TYPING: ["表示途中", "low"], STABLE: ["一時的に安定", "low"],
  READY: ["表示完了", "ok"], COMMITTED: ["確定", "ok"], CLOSED: ["枠が閉じた", ""] };
const OCR_REASON = { arrow: "送りの▼", choice: "選択肢・コマンド", stable: "安定＋文末", next: "次の文へ切り替わった" };
function scoreCls(s) { return s == null ? "" : s >= 0.9 ? "ok" : s >= 0.8 ? "low" : "fail"; }
function renderOcr() {
  const o = S.ocrState;
  const detail = effectiveMode() === "ocr";
  let h = "";
  if (o) {
    const st = OCR_STATE[o.state] || [o.state, ""];
    h += `<div>状態: <b class="${st[1]}">${st[0]}</b>${o.ready_reason ? `（根拠: ${esc(OCR_REASON[o.ready_reason] || o.ready_reason)}）` : ""}
      <small>　文 #${o.message_id}・版 ${o.rev}・撮影 ${o.frames} 枚・▼ ${o.arrow_reads} 回${o.score != null ? `・一致度 ${fmt(o.score, 2)}` : ""}</small></div>`;
    h += `<div>表示中: <b>${o.typing ? esc(o.typing).replace(/\n/g, " / ") : "—"}</b></div>`;
    const L = o.last;
    if (L) {
      h += `<div>確定済み: <b>${esc(L.text || "").replace(/\n/g, " / ")}</b>${L.partial ? ' <span class="low">（途中まで）</span>' : ""}
        <small>${esc(OCR_REASON[L.ready] || L.ready || "")}・${L.latency_s != null ? L.latency_s + " 秒" : ""}</small></div>`;
      if (L.raw && L.raw !== L.text) h += `<div><small>補正前: ${esc(L.raw).replace(/\n/g, " / ")}　補正: ${esc((L.fixes || []).map((x) => x.kind + (x.to && x.kind === "name" ? " " + x.from + "→" + x.to : "")).join(", "))}</small></div>`;
      if ((L.events || []).length) h += `<div>出来事: ${L.events.map((e) => `${esc(e.type)}${e.species ? " " + sp(e.species) : ""}${e.move ? " " + sp(e.move) : ""}${e.num != null ? " " + e.num : ""} <span class="${e.processed ? "ok" : "low"}">${e.processed ? "処理済み" : "未処理"}</span>`).join("　")}</div>`;
    }
    if ((o.alerts || []).length) h += `<div class="fail">警戒（表示途中）: ${o.alerts.map((a) => esc(a.type + (a.cond ? " " + a.cond : ""))).join("、")}</div>`;
    if (detail && (o.chars || []).length) {
      h += `<table class="chars"><tr><th>字</th>${o.chars.map((c) => c ? `<td class="${scoreCls(c.s)}">${esc(c.ch === " " ? "␣" : c.ch)}</td>` : "<td>⏎</td>").join("")}</tr>`;
      h += `<tr><th>一致度</th>${o.chars.map((c) => c ? `<td class="num">${c.ch === " " ? "" : fmt(c.s, 2)}</td>` : "<td></td>").join("")}</tr>`;
      h += `<tr><th>差</th>${o.chars.map((c) => c ? `<td class="num ${c.margin != null && c.margin < 0.05 ? "fail" : ""}">${c.margin != null && c.ch !== " " ? fmt(c.margin, 2) : ""}</td>` : "<td></td>").join("")}</tr>`;
      h += `<tr><th>候補</th>${o.chars.map((c) => c ? `<td><small>${c.ch === " " ? "" : esc((c.cands || []).slice(1).map((x) => x[0]).join(""))}</small></td>` : "<td></td>").join("")}</tr></table>`;
      h += `<div><small>差 = 第1候補と第2候補の一致度の差（小さいほど取り違えやすい）。一致度は確率ではない。キャッシュ ${o.cache ? o.cache.hit + "/" + (o.cache.hit + o.cache.miss) : "—"}</small></div>`;
    }
  } else {
    h += `<div><small>文の見張りの状態はまだ届いていない（新しい自動操作で送る）</small></div>`;
  }
  h += "<table>";
  for (const r of (S.ocr || []).slice(-4).reverse()) {
    const ev = (r.events || []).map((e) => e.type).join(",");
    h += `<tr><td><small>${esc((r.t || "").slice(11, 19))}</small></td><td>${esc(r.kind || r.screen || "")}</td>
      <td>${esc(r.text).replace(/\n/g, " / ")}${r.partial ? " <small class='low'>途中</small>" : ""}</td><td class="num ${scoreCls(r.score)}">${fmt(r.score, 2)}</td><td><small>${esc(OCR_REASON[r.ready] || r.ready || "")}</small></td><td>${esc(ev)}</td></tr>`;
  }
  h += "</table>";
  $("ocr").innerHTML = h;
}

const pressedAt = {};   // ボタン → [[押し始め, 押し終わり]]（performance.now の ms）
const PAD = [["UP", 40, 20], ["DOWN", 40, 76], ["LEFT", 12, 48], ["RIGHT", 68, 48],
  ["A", 250, 48], ["B", 222, 76], ["X", 222, 20], ["Y", 194, 48], ["L", 12, 0, 1], ["R", 250, 0, 1],
  ["ZL", 50, 0, 1], ["ZR", 212, 0, 1], ["MINUS", 112, 20, 1], ["PLUS", 152, 20, 1], ["LSTICK", 100, 76], ["RSTICK", 160, 76]];
function buildPad() {
  $("pad").innerHTML = PAD.map(([n, x, y, r]) => `<div class="btn${r ? " rect" : ""}" id="b_${n}" style="left:${x}px;top:${y}px">${{ UP: "↑", DOWN: "↓", LEFT: "←", RIGHT: "→", MINUS: "−", PLUS: "＋", LSTICK: "LS", RSTICK: "RS" }[n] || n}</div>`).join("");
}
function drawPad() {
  const now = performance.now();
  for (const [n] of PAD) {
    const r = (pressedAt[n] || []).filter(([, b]) => b > now);
    pressedAt[n] = r;
    const el = $("b_" + n); if (el) el.classList.toggle("on", r.some(([a, b]) => a <= now && now < b));
  }
}
const INPUT_KIND = { hold: "移動（押し続け）", turn: "向きを変える" };
function renderInputs() {
  $("inputs").innerHTML = 
    S.inputs.slice(-3).reverse().map((i) => `<div class="log"><small>${hhmmss(i.t)}</small> ${esc(i.button)} ${i.ms}ms ${i.kind !== "press" ? esc(INPUT_KIND[i.kind] || i.kind) : ""}</div>`).join("");
}
function renderLogs() {
  $("logs").innerHTML = S.logs.slice(-10).map((l) => `<div class="log"><small>${hhmmss(l.t)}</small> <span class="c c-${l.cat}">${l.cat}</span>${esc(l.text)}${l.count > 1 ? ` <b>×${l.count}</b>` : ""}</div>`).join("");
}

// ---------------- ミニマップ ----------------
function mapImage(mid) {
  if (!S.mapImg[mid]) {
    const im = new Image(); im.src = `/map/${mid}.png`; S.mapImg[mid] = im;
    fetch(`/mapmeta/${mid}`).then((r) => r.json()).then((j) => S.mapMeta[mid] = j).catch(() => {});
  }
  return S.mapImg[mid];
}
function drawMinimap() {
  const c = $("minimap"), g = c.getContext("2d");
  g.fillStyle = "#000"; g.fillRect(0, 0, c.width, c.height);
  const f = S.frame; if (!f) return;
  const L = f.localization || {};
  const cur = f.pos || (L.chosen ? [L.chosen.map, L.chosen.x, L.chosen.y] : null);
  if (!cur) { g.fillStyle = "#888"; g.fillText("位置が分からない", 10, 20); return; }
  const [mid, px, py] = cur;
  const im = mapImage(mid);
  const T = 12;                                       // 1マスの表示の大きさ
  const cx = c.width / 2 - (px + 0.5) * T, cy = c.height / 2 - (py + 0.5) * T;
  if (im.complete && im.naturalWidth) {
    g.imageSmoothingEnabled = false;
    g.drawImage(im, cx, cy, im.naturalWidth / 16 * T, im.naturalHeight / 16 * T);
  }
  const meta = S.mapMeta[mid] || {};
  g.fillStyle = "rgba(80,140,255,0.8)";
  for (const [wx, wy] of meta.warps || []) g.fillRect(cx + wx * T + 2, cy + wy * T + 2, T - 4, T - 4);
  // 予定の経路（runner が計画した、このマップの中の歩くマス）
  const route = S.frame?.state?.route;
  if (route && route.map === mid && (route.steps || []).length) {
    g.strokeStyle = "rgba(0,255,200,0.9)"; g.lineWidth = 3; g.beginPath();
    g.moveTo(cx + (px + 0.5) * T, cy + (py + 0.5) * T);
    for (const [sx, sy] of route.steps) g.lineTo(cx + (sx + 0.5) * T, cy + (sy + 0.5) * T);
    g.stroke();
    if (route.goal && route.goal[0] === mid) {
      g.strokeStyle = "#0fc"; g.lineWidth = 2;
      g.strokeRect(cx + route.goal[1] * T + 1, cy + route.goal[2] * T + 1, T - 2, T - 2);
    }
  }
  // 人（初期位置。動く人は今いる場所と違うことがある）: トレーナーは橙、ほかは白
  for (const n of meta.npcs || []) {
    g.fillStyle = n.kind === "trainer" ? "rgba(255,150,40,0.95)" : "rgba(240,240,240,0.85)";
    g.beginPath(); g.arc(cx + (n.x + 0.5) * T, cy + (n.y + 0.5) * T, T * 0.32, 0, Math.PI * 2); g.fill();
  }
  // 道具: 落ちている物は赤、隠し道具は紫、もらう物は黄。取った物は灰色の×
  for (const it of meta.items || []) {
    const x0 = cx + it.x * T, y0 = cy + it.y * T;
    if (it.got) {
      g.strokeStyle = "rgba(150,150,150,0.8)"; g.lineWidth = 1.5; g.beginPath();
      g.moveTo(x0 + 3, y0 + 3); g.lineTo(x0 + T - 3, y0 + T - 3); g.moveTo(x0 + T - 3, y0 + 3); g.lineTo(x0 + 3, y0 + T - 3); g.stroke();
      continue;
    }
    g.fillStyle = it.kind === "hidden" ? "#c6f" : it.kind === "gift" ? "#fe4" : "#f44";
    g.beginPath(); g.moveTo(x0 + T / 2, y0 + 1); g.lineTo(x0 + T - 1, y0 + T / 2); g.lineTo(x0 + T / 2, y0 + T - 1); g.lineTo(x0 + 1, y0 + T / 2); g.fill();
  }
  // 回復地点: ジョーイさん（中で話しかける所）と、そらをとぶの着地点
  for (const h of meta.heal || []) {
    const x0 = cx + h.x * T, y0 = cy + h.y * T;
    g.fillStyle = "#3f6"; g.fillRect(x0 + T / 2 - 1.5, y0 + 2, 3, T - 4); g.fillRect(x0 + 2, y0 + T / 2 - 1.5, T - 4, 3);
  }
  // 位置の候補（同じマップのもの）
  for (const cand of (L.candidates || []).slice(0, 5)) {
    if (cand.map !== mid) continue;
    g.strokeStyle = "rgba(255,220,0,0.9)"; g.lineWidth = 1;
    g.strokeRect(cx + cand.x * T, cy + cand.y * T, T, T);
  }
  // 確かめた位置（画像で確認）と、記録上の位置
  g.strokeStyle = L.ok ? "#f33" : "#f9a"; g.lineWidth = 2;
  g.strokeRect(cx + px * T - 1, cy + py * T - 1, T + 2, T + 2);
  g.fillStyle = "#fff"; g.font = "12px sans-serif";
  g.fillText(`${mid.replace("MAP_", "")} (${px},${py})`, 4, 14);
  const nItems = (meta.items || []).filter((i) => !i.got).length;
  $("loc").innerHTML = `<div>赤枠: 位置（${L.ok ? "画像で確認" : "最後に確かめた位置"}）　黄枠: 位置推定の候補　青: ワープ</div>
    <div><span style="color:#0fc">━</span> 予定の経路${route && route.map === mid ? `（${route.steps.length} マス）` : "（なし）"}
    　<span style="color:#fa4">●</span> トレーナー　<span style="color:#eee">●</span> 人（初期位置）</div>
    <div><span style="color:#f44">◆</span> 道具　<span style="color:#c6f">◆</span> 隠し道具　<span style="color:#fe4">◆</span> もらう物（未取得 ${nItems}）
    　<span style="color:#3f6">✚</span> 回復地点</div>`;
}

// ---------------- 詳細（GBA 画像と認識範囲の切り出し） ----------------
const gbaImg = new Image();
let gbaLoading = false, gbaT = 0, pushT = 0, sentWant = null, imgUrl = null;
const imgTimes = [];
function noteImg() { const n = Date.now(); gbaT = n; imgTimes.push(n); while (imgTimes.length && n - imgTimes[0] > 2000) imgTimes.shift(); }
function onImg(buf) {
  const url = URL.createObjectURL(new Blob([buf], { type: "image/jpeg" }));
  const old = imgUrl;
  imgUrl = url;
  gbaImg.onload = () => { if (old) URL.revokeObjectURL(old); };
  gbaImg.src = url;
  if (WEB) $("gameImg").src = url;
  pushT = Date.now();
  noteImg();
}
function refreshGba() {
  if (gbaLoading || !live()) return;
  gbaLoading = true;
  const im = new Image();
  im.onload = () => { gbaImg.src = im.src; gbaLoading = false; noteImg(); if (WEB) $("gameImg").src = im.src; };
  im.onerror = () => { gbaLoading = false; };
  im.src = "/gba.jpg?t=" + Date.now();
}
function drawDetail() {
  const c = $("gbaCanvas"), g = c.getContext("2d");
  g.fillStyle = "#000"; g.fillRect(0, 0, c.width, c.height);
  if (gbaImg.complete && gbaImg.naturalWidth) { g.imageSmoothingEnabled = false; g.drawImage(gbaImg, 0, 0, 480, 320); }
  $("gbaAge").textContent = gbaT ? `画像 ${((Date.now() - gbaT) / 1000).toFixed(1)} 秒前（${(imgTimes.length / 2).toFixed(1)} 枚/秒、JPEG）` : "画像なし";
  const f = S.frame; if (!f) return;
  const dets = (f.detections || []).filter((d) => d.space === "gba");
  const o = S.ocrState;
  if (effectiveMode() === "ocr" && o && o.chars) {
    // 文字ごとの枠（一致度で色分け。第1候補と第2候補の差が小さい字は赤）
    for (const ch of o.chars) {
      if (!ch || ch.x == null || ch.ch === " ") continue;
      g.strokeStyle = ch.margin != null && ch.margin < 0.05 ? "#ff5050" : ch.s >= 0.9 ? "#40e080" : ch.s >= 0.8 ? "#e0c040" : "#ff5050";
      g.lineWidth = 1;
      g.strokeRect(ch.x * 2, (ch.y || 0) * 2, (ch.w || 10) * 2, 24);
    }
  }
  for (const d of dets) {
    g.strokeStyle = COLORS[d.status] || "#fff"; g.lineWidth = 1;
    g.strokeRect(d.box[0] * 2, d.box[1] * 2, (d.box[2] - d.box[0]) * 2, (d.box[3] - d.box[1]) * 2);
  }
  const box = $("rois");
  const sig = dets.map((d) => d.label + d.part + d.score).join("|") + gbaT;
  if (box.dataset.sig === sig) return;
  box.dataset.sig = sig;
  box.innerHTML = "";
  const seen = new Set();
  for (const d of dets) {
    const key = d.label + ":" + (d.part ?? "");
    if (seen.has(key)) continue; seen.add(key);
    const w = d.box[2] - d.box[0], h = d.box[3] - d.box[1];
    if (w <= 0 || h <= 0) continue;
    const k = Math.max(1, Math.min(3, Math.floor(110 / Math.max(w, h))));
    const div = document.createElement("div"); div.className = "roi";
    const cv = document.createElement("canvas"); cv.width = w * k; cv.height = h * k;
    const cg = cv.getContext("2d"); cg.imageSmoothingEnabled = false;
    if (gbaImg.naturalWidth) cg.drawImage(gbaImg, d.box[0], d.box[1], w, h, 0, 0, w * k, h * k);
    div.appendChild(cv);
    const tf = templateFile(d);
    if (tf) { const ti = document.createElement("img"); ti.src = "/tmpl/" + tf; ti.width = w * k; ti.height = h * k; ti.title = "テンプレート"; div.appendChild(ti); }
    const t = document.createElement("div");
    t.innerHTML = `${esc(d.label)}${d.part != null ? "#" + d.part : ""}<br><span class="${d.status === "ok" ? "ok" : d.status === "fail" ? "fail" : ""}">${typeof d.score === "number" ? d.score.toFixed(3) : "—"}</span>${typeof d.threshold === "number" ? " / " + d.threshold.toFixed(2) : ""}<br><small>${esc(d.source)}</small>`;
    div.appendChild(t); box.appendChild(div);
  }
}
function templateFile(d) {
  if (d.group !== "screen" || !S.templates) return null;
  const name = d.label.replace("screen:", "");
  const parts = S.templates[name]; return parts && parts[d.part] ? parts[d.part].file : null;
}
fetch("/api/templates").then((r) => r.json()).then((j) => S.templates = j).catch(() => {});

// ---------------- 描画ループ ----------------
let dirty = true, lastPanel = 0, lastGba = 0;
function loop(ts) {
  const mode = effectiveMode();
  document.body.className = (params.get("preview") ? "preview " : "") + (WEB ? "web " : "") + (isPhone() ? "phone " : "") + "mode-" + mode;
  document.querySelectorAll("#modes button").forEach((b) => b.classList.toggle("on", b.dataset.mode === S.mode));
  $("modeNow").textContent = S.mode === "auto" ? `→ ${mode}` : "";
  drawOverlay();
  drawPad();
  if (dirty || ts - lastPanel > 500) {
    if (ts - lastPanel > 100) {                      // パネルは 10Hz まで
      renderStatus(); renderProgress(); renderScreen(); renderPerf(); renderParty(); renderBattle(); renderOcr(); renderInputs(); drawMinimap();
      lastPanel = ts; dirty = false;
    }
  }
  // 映像: サーバーに送り込みを頼む（毎秒15枚まで）。送り込みが1.5秒来なければ、取りに行く（古いサーバー・画像専用スレッドが無い実行）
  const wantImg = !!(WEB || mode === "detail" || mode === "ocr" || mode === "battle");
  if (ws && ws.readyState === 1 && wantImg !== sentWant) { ws.send(JSON.stringify({ want_img: wantImg })); sentWant = wantImg; }
  if (wantImg && Date.now() - pushT > 1500 && ts - lastGba > 180) { refreshGba(); lastGba = ts; }
  if (mode === "detail" || mode === "ocr" || mode === "battle") drawDetail();
  requestAnimationFrame(loop);
}
// ---------------- 停止・再開（ブラウザーだけ。OBS の配信画面では使わない） ----------------
let ctl = null;
let auth = null;     // {auth, local, need_key}。合言葉が無い機器は制限モード（見るだけ）
async function authRefresh() {
  try { auth = await (await fetch("/api/auth", { cache: "no-store" })).json(); } catch (e) { auth = null; }
  const ok = !auth || auth.auth;
  $("ctlBtns").classList.toggle("hidden", !ok);
  $("ctlLogin").classList.toggle("hidden", ok);
  $("btnLogout").classList.toggle("hidden", !(auth && auth.auth && !auth.local && auth.need_key));
}
async function authPost(path, body) {
  const r = await fetch(path, { method: "POST", headers: { "Content-Type": "application/json", "X-FRLG": "1" },
    body: JSON.stringify(body || {}) });
  let j = {};
  try { j = await r.json(); } catch (e) { j = { msg: `失敗（${r.status}）` }; }
  $("ctlMsg").textContent = j.msg || (j.ok ? "OK" : "失敗");
  await authRefresh(); ctlRefresh();
}
async function ctlRefresh() {
  if (!WEB) return;
  try { ctl = await (await fetch("/api/control", { cache: "no-store" })).json(); } catch (e) { ctl = null; }
  const st = $("ctlState");
  if (!ctl) { st.textContent = "状態が分からない"; return; }
  const what = (ctl.scripts || []).join("・") + (ctl.progress && (ctl.scripts || []).includes("autoplay")
    ? ` ${ctl.progress.stage} 手順 ${ctl.progress.op}` : "");
  st.innerHTML = ctl.running
    ? (ctl.stop_requested ? `<span class="low">動作中（${esc(what)}）・停止を予約済み</span>` : `<span class="ok">動作中（${esc(what)}）</span>`)
    : '<span class="fail">停止中</span>';
  $("btnStop").disabled = !ctl.running || ctl.stop_requested;
  $("btnCancel").disabled = !ctl.stop_requested;
  $("btnResume").disabled = ctl.running || !ctl.last_run;
}
async function ctlPost(act, body) {
  $("ctlMsg").textContent = "送信中…";
  try {
    const r = await fetch(`/api/control/${act}`, { method: "POST", headers: { "Content-Type": "application/json", "X-FRLG": "1" },
      body: JSON.stringify(body || {}) });
    const j = await r.json();
    $("ctlMsg").textContent = j.msg || (j.ok ? "OK" : "失敗");
  } catch (e) { $("ctlMsg").textContent = "送れなかった: " + e; }
  ctlRefresh();
}
if (WEB) {
  $("btnStop").onclick = () => { if (confirm("停止を予約します。フィールドで戦闘外になったら止まります。")) ctlPost("stop"); };
  $("btnCancel").onclick = () => ctlPost("cancel");
  $("btnResume").onclick = () => {
    const p = ctl && ctl.last_pos ? `${ctl.last_pos.map} (${ctl.last_pos.x},${ctl.last_pos.y})` : "?";
    if (confirm(`前回と同じ設定で再開します（止まった位置: ${p}）。実機のボタンを押し始めます。`)) ctlPost("resume");
  };
  $("ctlLogin").onsubmit = (ev) => {
    ev.preventDefault();
    const k = $("ctlKey").value.trim();
    if (!k) return;
    $("ctlKey").value = "";
    $("ctlMsg").textContent = "確かめています…";
    authPost("/api/login", { k });
  };
  $("btnLogout").onclick = () => { if (confirm("この機器に保存した合言葉を消して、制限モード（見るだけ）に戻ります。")) authPost("/api/logout"); };
  authRefresh(); ctlRefresh(); setInterval(ctlRefresh, 3000);
}
fitWeb(); buildPad(); renderLogs(); connect(); requestAnimationFrame(loop);
