"use strict";
// FRLG デバッグ表示（OBS ブラウザーソース）。データは scripts/debug_server.py の WebSocket から受ける。
// ここで新しく認識はしない。自動攻略が実際に使った範囲・一致度・判断をそのまま描く。

const GAME_W = 1280, GAME_H = 720;           // OBS のシーンで映像キャプチャを置く大きさ（左上 0,0）
const params = new URLSearchParams(location.search);
if (params.get("preview")) document.body.classList.add("preview");

const S = { frame: null, battle: null, status: null, logs: [], inputs: [], records: {}, ocr: [],
            stopped: null, link: "NO_DATA", age: null, templates: null, mode: params.get("mode") || "auto",
            mapImg: {}, mapMeta: {}, frameTimes: [], lastFrameId: null, rxFrames: 0 };

const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const fmt = (v, d = 3) => (typeof v === "number" ? v.toFixed(d) : (v ?? "—"));
const pct = (v) => (typeof v === "number" ? Math.round(v * 100) + "%" : "不明");
const sp = (s) => String(s || "").replace(/^SPECIES_/, "").replace(/^MOVE_/, "");
const hhmmss = (t) => (t ? new Date(t * 1000).toLocaleTimeString("ja-JP") : "—");
const UNIMPL = '<span class="tag unimpl">未実装</span>';
const UNK = '<span class="tag unk">UNKNOWN</span>';

// ---------------- 通信 ----------------
let ws = null;
function connect() {
  ws = new WebSocket(`ws://${location.host}/ws`);
  ws.onmessage = (ev) => onMsg(JSON.parse(ev.data));
  ws.onclose = () => { S.link = "SERVER_DOWN"; setTimeout(connect, 2000); };
  ws.onerror = () => ws.close();
}
function onMsg(m) {
  switch (m.type) {
    case "snapshot":
      S.frame = m.frame; S.battle = m.battle; S.logs = m.logs || []; S.inputs = m.inputs || [];
      Object.assign(S, { link: m.link, age: m.age, records: m.records || {}, ocr: m.ocr || [], stopped: m.stopped });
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
      pressed[m.input.button] = performance.now() + Math.max(150, m.input.ms || 80);
      return;
    case "battle": S.battle = S.battle && !S.battle.phase ? S.battle : {}; S.battle[m.battle.phase || "move"] = m.battle; break;
    case "stopped": S.stopped = m.stopped; break;
    case "status":
      Object.assign(S, { link: m.link, age: m.age, records: m.records || {}, ocr: m.ocr || [], stopped: m.stopped });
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
    banner.className = "stale";
    banner.textContent = S.link === "SERVER_DOWN" ? "デバッグサーバーに接続できない"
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
    ["ESP32", UNIMPL],
    ["OBS 接続", UNIMPL],
    ["映像", geom ? `${geom.capture_w}x${geom.capture_h}、カメラ ${esc(st.camera ?? "?")}` : UNK],
    ["認識の回数", fps ? `${fps.toFixed(1)} 回/秒` : "—"],
    ["入力遅延", "約 0.2 秒（実測、常時計測は未実装）"],
    ["マップ", esc((f.pos && f.pos[0]) || "—")],
    ["X, Y", f.pos ? `${f.pos[1]}, ${f.pos[2]}` : "—"],
    ["向き", f.facing ? esc(f.facing) : `${UNK}${UNIMPL}`],
    ["画面の分類", esc(f.screen || "—")],
    ["目的", esc(st.goal || "—")],
    ["次の行動", esc(st.next_action || "—")],
    ["戦闘中", f.in_battle ? esc(f.in_battle) : "いいえ"],
    ["場のポケモン", esc(sp(f.active) || "—")],
  ];
  $("status").innerHTML = rows.map(([k, v]) => `<div><b>${k}</b>${v}</div>`).join("");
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
  for (const n of names) {
    const ok = th[n] != null && sc[n] >= th[n];
    h += `<tr><td>${n}</td><td class="num">${fmt(sc[n])}</td><td class="num">${fmt(th[n])}</td><td class="${ok ? "ok" : "fail"}">${ok ? "成立" : "不成立"}</td></tr>`;
  }
  h += `</table><div>結果: <b>${esc(f.screen || "—")}</b>　方式: TM_CCOEFF_NORMED（マスク付き）。一致度は確率ではない。</div>`;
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
  $("perf").innerHTML = `<table>
    <tr><td>撮影の取得</td><td class="num">${fmt(t.capture, 1)} ms</td></tr>
    <tr><td>画面の分類</td><td class="num">${fmt(t.classify, 1)} ms</td></tr>
    <tr><td>位置推定</td><td class="num">${fmt(t.localize, 1)} ms</td></tr>
    <tr><td>認識1回の合計</td><td class="num">${fmt(t.total, 1)} ms</td></tr>
    <tr><td>テレメトリー送信</td><td class="num">${fmt(p.send_ms, 3)} ms（送信 ${p.sent ?? "—"}、破棄 ${p.dropped ?? "—"}）</td></tr>
    <tr><td>認識結果の届くまで</td><td class="num">${lag != null ? (lag * 1000).toFixed(0) + " ms" : "—"}</td></tr>
    <tr><td>映像と認識結果の時間差</td><td>${UNIMPL}（撮影時刻をまだ送っていない）</td></tr>
    <tr><td>表示の受信</td><td class="num">${S.rxFrames} フレーム</td></tr></table>
    <div>CPU・メモリーへの影響は作業記録の実測を参照</div>`;
}

function renderParty() {
  const party = S.records.party || [], tally = S.records.tally || {};
  const evo = new Set((S.frame?.state?.evolve_species) || ["SPECIES_CATERPIE", "SPECIES_METAPOD"]);
  let h = "";
  for (const p of party) {
    const hp = p.hp_frac_seen;
    const seen = p.screen_seen_at ? `画面 ${p.screen_seen_at.slice(11, 16)}` : "";
    const g = p.gender === "M" ? "♂" : p.gender === "F" ? "♀" : "?";
    const moves = (p.moves || []).map((m, i) => `${sp(m)} ${p.pp ? (p.pp[i] ?? "?") : "?"}`).join("、");
    h += `<div class="mon"><div><b>${sp(p.species)}</b> Lv${p.level} ${g}${p.shiny ? ' <span class="low">★色違い</span>' : ""}
      <div class="bar"><i style="width:${hp != null ? hp * 100 : 0}%"></i></div>
      <small>HP ${pct(hp)} <span class="tag est">推定 ${seen}</span></small></div>
      <div>${esc(moves)} <span class="tag est">PP は数えた値</span><br>
      <small>進化: ${evo.has(p.species) ? '<span class="ok">許可</span>' : '<span class="fail">キャンセル</span>'}　性格 ${UNK}　個体値 ${UNIMPL}　状態異常 ${UNK}　${hp === 0 ? '<span class="fail">瀕死</span>' : ""}</small></div></div>`;
  }
  const ev = tally.ev || {};
  if (tally.mon) {
    const total = Object.values(ev).reduce((a, b) => a + b, 0);
    const want = { SpAttack: 252, Speed: 252 };
    const off = Object.entries(ev).filter(([k]) => !(k in want)).reduce((a, [, v]) => a + v, 0);
    h += `<div style="margin-top:4px"><b>努力値（${sp(tally.mon)}）</b> <span class="tag est">倒した相手から数えた値</span><table><tr>`;
    for (const k of ["HP", "Attack", "Defense", "SpAttack", "SpDefense", "Speed"]) h += `<th>${{ HP: "HP", Attack: "攻撃", Defense: "防御", SpAttack: "特攻", SpDefense: "特防", Speed: "素早" }[k]}</th>`;
    h += "</tr><tr>";
    for (const k of ["HP", "Attack", "Defense", "SpAttack", "SpDefense", "Speed"]) h += `<td class="num">${ev[k] ?? 0}</td>`;
    h += "</tr></table>";
    for (const k of ["SpAttack", "Speed"]) {
      const v = ev[k] || 0;
      h += `<div>${k === "SpAttack" ? "とくこう" : "すばやさ"} ${v}/252<div class="bar ev"><i style="width:${Math.min(100, v / 252 * 100)}%"></i></div></div>`;
    }
    h += `<div>目的外の合計 ${off}　残りの獲得可能 ${510 - total}</div></div>`;
  }
  h += `<div>モンスターボール ${tally.balls ?? "不明"} <span class="tag est">記録の値</span>　キズぐすり ${UNIMPL}　どくけし ${UNIMPL}</div>`;
  $("party").innerHTML = h || "記録なし";
}

function renderBattle() {
  const all = (S.battle && !S.battle.phase) ? S.battle : {};
  if (!Object.keys(all).length) { $("battle").innerHTML = "戦闘の判断はまだ無い"; return; }
  let h = "";
  for (const ph of ["move", "stay", "switch"]) if (all[ph]) h += battleSection(all[ph]);
  $("battle").innerHTML = h;
}
function battleSection(b) {
  const old = b.t ? (Date.now() / 1000 - b.t) : null;
  let h = `<div><small>${{ move: "技の選択", stay: "居続ける判断", switch: "交代の判断" }[b.phase] || b.phase}　${hhmmss(b.t)}（${old != null ? old.toFixed(0) : "?"} 秒前）</small></div>`;
  const o = b.opp || {};
  if (b.phase === "move") {
    const lvl = (b.table || []).find((r) => r.opp_level != null);
    h += `<div>相手: <b>${sp(o.species)}</b> ${o.gender || ""} 色違い=${o.shiny === false ? '<span class="ok">いいえ</span>' : '<span class="fail">' + o.shiny + "</span>"}
      推定Lv ${lvl ? lvl.opp_level : "?"}　自分: ${sp(b.active)} HP ${pct(b.my_hp)}</div>`;
    h += `<table><tr><th>技</th><th class="num">ダメージ</th><th class="num">相手HP</th><th class="num">命中</th><th class="num">1発</th><th class="num">相性</th><th class="num">評価</th></tr>`;
    for (const r of (b.table || []).filter((r) => r.move)) {
      if (r.skipped) { h += `<tr><td>${sp(r.move)}</td><td colspan="6" class="unk">選ばない（${r.skipped}）</td></tr>`; continue; }
      const ch = r.move === b.chosen;
      const dmg = r.max === 0 ? "補助技" : `${r.min}〜${r.max}`;
      h += `<tr class="${ch ? "ok" : ""}"><td>${ch ? "▶ " : ""}${sp(r.move)}</td><td class="num">${dmg}</td><td class="num">${r.opp_hp ?? "?"}</td><td class="num">${pct(r.acc)}</td>
        <td class="num">${fmt(r.ko, 2)}</td><td class="num">${r.eff ?? "?"}</td><td class="num">${fmt(r.expected, 1)}</td></tr>`;
    }
    h += `</table><div>方針: ${esc(b.policy)}　逃走: ${esc(b.flee)}　捕獲: ${esc(b.catch)}　ターン ${b.turn ?? "—"}</div>
      <div>選択理由: ${esc(b.reason)}</div><div><small>相手の能力値は出現表の中央のレベル・個体値15で見積もり（推定）</small></div>`;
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
    h += `</table><div>捕獲確率の推定: ${UNIMPL}</div>`;
  }
  return h;
}

function renderOcr() {
  const f = S.frame || {};
  let h = `<div>いまの文（確定済み）: <b>${esc((f.text || []).slice(-1)[0] || "—")}</b></div><table>`;
  for (const r of (S.ocr || []).slice(-9).reverse()) {
    const sc = r.score;
    const cls = sc == null ? "" : sc >= 0.9 ? "ok" : sc >= 0.8 ? "low" : "fail";
    const ev = (r.events || []).map((e) => e.type).join(",");
    h += `<tr><td><small>${esc((r.t || "").slice(11, 19))}</small></td><td>${esc(r.kind || r.screen || "")}</td>
      <td>${esc(r.text).replace(/\n/g, " / ")}</td><td class="num ${cls}">${fmt(sc, 2)}</td><td>${esc(ev)}</td></tr>`;
  }
  h += `</table><div><small>未確定の文・文字ごとの一致度と枠: ${UNIMPL}（いまは行ごとの一致度だけ記録している）</small></div>`;
  $("ocr").innerHTML = h;
}

const pressed = {};
const PAD = [["UP", 40, 20], ["DOWN", 40, 76], ["LEFT", 12, 48], ["RIGHT", 68, 48],
  ["A", 250, 48], ["B", 222, 76], ["X", 222, 20], ["Y", 194, 48], ["L", 12, 0, 1], ["R", 250, 0, 1],
  ["ZL", 50, 0, 1], ["ZR", 212, 0, 1], ["MINUS", 112, 20, 1], ["PLUS", 152, 20, 1], ["LSTICK", 100, 76], ["RSTICK", 160, 76]];
function buildPad() {
  $("pad").innerHTML = PAD.map(([n, x, y, r]) => `<div class="btn${r ? " rect" : ""}" id="b_${n}" style="left:${x}px;top:${y}px">${{ UP: "↑", DOWN: "↓", LEFT: "←", RIGHT: "→", MINUS: "−", PLUS: "＋", LSTICK: "LS", RSTICK: "RS" }[n] || n}</div>`).join("");
}
function drawPad() {
  const now = performance.now();
  for (const [n] of PAD) {
    const el = $("b_" + n); if (el) el.classList.toggle("on", (pressed[n] || 0) > now);
  }
}
function renderInputs() {
  $("inputs").innerHTML = "<div><small>送った入力（映像での確認は位置・画面の変化で行う。入力ごとの照合は未実装）</small></div>" +
    S.inputs.slice(-9).reverse().map((i) => `<div class="log"><small>${hhmmss(i.t)}</small> ${esc(i.button)} ${i.ms}ms ${i.kind !== "press" ? esc(i.kind) : ""}</div>`).join("");
}
function renderLogs() {
  $("logs").innerHTML = S.logs.slice(-18).map((l) => `<div class="log"><small>${hhmmss(l.t)}</small> <span class="c c-${l.cat}">${l.cat}</span>${esc(l.text)}${l.count > 1 ? ` <b>×${l.count}</b>` : ""}</div>`).join("");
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
  $("loc").innerHTML = `<div>赤: 位置（${L.ok ? "画像で確認" : "最後に確かめた位置"}）</div><div>黄: 位置推定の候補</div>
    <div>青: ワープ（マップDBから投影）</div><div>経路・NPC・道具・回復地点: ${UNIMPL}</div>`;
}

// ---------------- 詳細（GBA 画像と認識範囲の切り出し） ----------------
const gbaImg = new Image();
let gbaLoading = false, gbaT = 0;
function refreshGba() {
  if (gbaLoading || !live()) return;
  gbaLoading = true;
  const im = new Image();
  im.onload = () => { gbaImg.src = im.src; gbaLoading = false; gbaT = Date.now(); };
  im.onerror = () => { gbaLoading = false; };
  im.src = "/gba.jpg?t=" + Date.now();
}
function drawDetail() {
  const c = $("gbaCanvas"), g = c.getContext("2d");
  g.fillStyle = "#000"; g.fillRect(0, 0, c.width, c.height);
  if (gbaImg.complete && gbaImg.naturalWidth) { g.imageSmoothingEnabled = false; g.drawImage(gbaImg, 0, 0, 480, 320); }
  $("gbaAge").textContent = gbaT ? `画像 ${((Date.now() - gbaT) / 1000).toFixed(1)} 秒前（2Hz、JPEG）` : "画像なし";
  const f = S.frame; if (!f) return;
  const dets = (f.detections || []).filter((d) => d.space === "gba");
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
  document.body.className = (params.get("preview") ? "preview " : "") + "mode-" + mode;
  document.querySelectorAll("#modes button").forEach((b) => b.classList.toggle("on", b.dataset.mode === S.mode));
  $("modeNow").textContent = S.mode === "auto" ? `→ ${mode}` : "";
  drawOverlay();
  drawPad();
  if (dirty || ts - lastPanel > 500) {
    if (ts - lastPanel > 100) {                      // パネルは 10Hz まで
      renderStatus(); renderScreen(); renderPerf(); renderParty(); renderBattle(); renderOcr(); renderInputs(); drawMinimap();
      lastPanel = ts; dirty = false;
    }
  }
  if ((mode === "detail" || mode === "ocr" || mode === "battle") && ts - lastGba > 500) { refreshGba(); lastGba = ts; }
  if (mode === "detail" || mode === "ocr" || mode === "battle") drawDetail();
  requestAnimationFrame(loop);
}
buildPad(); renderLogs(); connect(); requestAnimationFrame(loop);
