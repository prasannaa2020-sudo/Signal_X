"use strict";
const $ = id => document.getElementById(id);
const css = n => getComputedStyle(document.documentElement).getPropertyValue(n).trim();
const C = {ink: css("--ink"), soft: css("--soft"), line: css("--line"), grid: css("--grid"),
           blue: css("--blue"), magenta: css("--magenta"), amber: css("--amber"), shallow: css("--shallow"), bad: css("--bad")};
const LAT_M = 111320;
let M = null, idx = 0, horizon = 0, playing = false, passLoaded = false, compareKey = "";

/* ---------- small helpers ---------- */
function el(tag, props = {}, ...kids) {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) k in n && k !== "style" ? n[k] = v : n.setAttribute(k, v);
  n.append(...kids.filter(k => k !== null && k !== undefined));
  return n;
}
function sv(tag, attrs = {}, text) {
  const n = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, v);
  if (text !== undefined) n.textContent = text;
  return n;
}
const mmss = s => `${String(Math.floor(s / 60)).padStart(2, "0")}:${String(Math.floor(s % 60)).padStart(2, "0")}`;
const num = (v, d = 1) => v === null || v === undefined ? "none" : Number(v).toFixed(d);
const area = a => a < 10 ? a.toFixed(2) : a < 100 ? a.toFixed(1) : Math.round(a).toLocaleString("en");
const dist = m => m >= 1000 ? `${(m / 1000).toFixed(1)} km` : `${Math.round(m)} m`;
const span = h => h < 1 ? `${Math.round(h * 60)} min` : `${+h.toFixed(1)} h`;
function degMin(v, pos, neg, digits) {
  const a = Math.abs(v); let d = Math.floor(a), m = ((a - d) * 60).toFixed(digits);
  if (+m >= 60) { d++; m = (0).toFixed(digits); }
  return `${d}°${m.padStart(digits ? digits + 3 : 2, "0")}′${v >= 0 ? pos : neg}`;
}
const latText = (v, d = 3) => degMin(v, "N", "S", d), lonText = (v, d = 3) => degMin(v, "E", "W", d);

function tip(ev, rows, head) {
  const t = $("tip"); t.replaceChildren();
  if (head) t.append(el("em", {textContent: head}));
  for (const [value, label, colour] of rows) {
    const key = colour ? el("i") : null; if (key) key.style.background = colour;
    t.append(el("div", {}, key, el("strong", {textContent: value}), el("em", {textContent: label})));
  }
  t.hidden = false;
  const box = t.getBoundingClientRect();
  t.style.left = Math.max(4, Math.min(ev.clientX + 14, innerWidth - box.width - 8)) + "px";
  t.style.top = (ev.clientY + box.height + 22 > innerHeight ? ev.clientY - box.height - 12 : ev.clientY + 14) + "px";
}
const untip = () => { $("tip").hidden = true; };

/* ---------- loading ---------- */
const settings = () => ({scenario: $("f-scenario").value, object_type: $("f-object").value, horizon_h: $("f-hours").value,
  model: $("f-model").value, q: $("f-q").value, uere: $("f-uere").value, inflate: $("f-inflate").value, gate: $("f-gate").value});
async function getJSON(url) {
  const r = await fetch(url);
  if (!r.ok) throw new Error(`The program answered with error ${r.status}`);
  return r.json();
}
let loadNo = 0;
async function load(keepTime) {
  const mine = ++loadNo, q = new URLSearchParams(settings());
  $("status").className = ""; $("status").textContent = "Calculating…";
  document.querySelector("main").classList.add("busy");
  try {
    const m = await getJSON("/api/mission?" + q);
    if (mine !== loadNo) return;
    M = m; stop();
    idx = keepTime ? Math.min(idx, M.records.length - 1) : M.records.length - 1;
    horizon = M.drift.snapshots.length - 1;
    for (const k of ["csv", "nmea", "json"]) $("x-" + k).href = `/api/export/${k}?${q}`;
    $("status").textContent = "";
    buildTimeline(); buildHorizons(); fit(keepTime ? view.mode : "search"); setTime(idx);
    buildAccuracy(); buildPackets();
    if (!$("view-accuracy").hidden) loadCompare();
  } catch (e) {
    if (mine !== loadNo) return;
    $("status").className = "err"; $("status").textContent = `Could not load this mission. ${e.message}. Try Reset in Filter settings.`;
  } finally { if (mine === loadNo) document.querySelector("main").classList.remove("busy"); }
}

/* ---------- map ---------- */
const cv = $("map"), g = cv.getContext("2d");
const view = {mode: "search", lat: 13, lon: 80, mpp: 20};
const pad = {l: 40, r: 26, t: 22, b: 24};
const layers = {particles: true, gps: true, uncertainty: true, future: true, flow: false};
let W = 0, H = 0;
const lonM = lat => LAT_M * Math.cos(lat * Math.PI / 180);
const px = (lat, lon) => [(W + pad.l - pad.r) / 2 + (lon - view.lon) * lonM(view.lat) / view.mpp,
                          (H + pad.t - pad.b) / 2 - (lat - view.lat) * LAT_M / view.mpp];
const unpx = (x, y) => [view.lat - (y - (H + pad.t - pad.b) / 2) * view.mpp / LAT_M,
                        view.lon + (x - (W + pad.l - pad.r) / 2) * view.mpp / lonM(view.lat)];
function fit(mode) {
  if (mode === "free") return draw();
  view.mode = mode;
  let pts = M.records.map(r => [r.kf_lat, r.kf_lon]);
  if (mode === "search") pts = pts.concat(...M.drift.snapshots.map(s => s.hull_95_latlon));
  const la = pts.map(p => p[0]), lo = pts.map(p => p[1]);
  const s = Math.min(...la), n = Math.max(...la), w = Math.min(...lo), e = Math.max(...lo);
  view.lat = (s + n) / 2; view.lon = (w + e) / 2;
  const iw = Math.max(80, W - pad.l - pad.r - 90), ih = Math.max(80, H - pad.t - pad.b - 170);
  view.mpp = Math.max((e - w) * lonM(view.lat) / iw, (n - s) * LAT_M / ih, .05);
  if (mode === "search") view.lat += 8 * view.mpp / LAT_M;   // room for the label above the outline
  markFit(); draw();
}
function markFit() { $("fit-track").setAttribute("aria-pressed", view.mode === "track"); $("fit-search").setAttribute("aria-pressed", view.mode === "search"); }
function zoom(f, x = W / 2, y = H / 2) {
  const [la, lo] = unpx(x, y);
  view.mpp = Math.min(2000, Math.max(.05, view.mpp * f));
  const [la2, lo2] = unpx(x, y);
  view.lat += la - la2; view.lon += lo - lo2; view.mode = "free"; markFit(); draw();
}
function path(pts, close) {
  g.beginPath(); pts.forEach((p, i) => { const [x, y] = px(p[0], p[1]); i ? g.lineTo(x, y) : g.moveTo(x, y); });
  if (close) g.closePath();
}
function covEllipse(lat, lon, cov) {          // 95% ellipse straight from the filter's covariance (x east, y north)
  const [a, b, d] = [cov[0][0], cov[0][1], cov[1][1]], mid = (a + d) / 2, dif = Math.hypot((a - d) / 2, b), k = 2.4477;
  const [x, y] = px(lat, lon);
  g.beginPath();
  g.ellipse(x, y, k * Math.sqrt(Math.max(0, mid + dif)) / view.mpp, k * Math.sqrt(Math.max(0, mid - dif)) / view.mpp, -Math.atan2(2 * b, a - d) / 2, 0, 7);
}
function arrow(x, y, u, v, len, colour, wide = 1.5) {
  const s = Math.hypot(u, v) || 1, dx = u / s * len, dy = -v / s * len, a = Math.atan2(dy, dx);
  g.strokeStyle = g.fillStyle = colour; g.lineWidth = wide;
  g.beginPath(); g.moveTo(x, y); g.lineTo(x + dx, y + dy); g.stroke();
  g.beginPath(); g.moveTo(x + dx + Math.cos(a) * 5, y + dy + Math.sin(a) * 5);
  g.lineTo(x + dx + Math.cos(a + 2.5) * 5, y + dy + Math.sin(a + 2.5) * 5); g.lineTo(x + dx + Math.cos(a - 2.5) * 5, y + dy + Math.sin(a - 2.5) * 5); g.fill();
}
function halo(text, x, y, colour, align = "left", font = "15px ") {
  g.font = font + css("--face"); g.textAlign = align; g.lineWidth = 4; g.lineJoin = "round";
  g.strokeStyle = "#fff"; g.strokeText(text, x, y); g.fillStyle = colour; g.fillText(text, x, y);
}
function draw() {
  if (!M || !W) return;
  const dpr = devicePixelRatio || 1; g.setTransform(dpr, 0, 0, dpr, 0, 0); g.clearRect(0, 0, W, H);
  g.save(); g.beginPath(); g.rect(pad.l, pad.t, W - pad.l - pad.r, H - pad.t - pad.b); g.clip();
  const stepFor = target => [.05, .1, .2, .5, 1, 2, 5, 10, 20, 30, 60, 120].find(s => s * 1855 / view.mpp > target) || 240;
  const st = stepFor(74), [n0, w0] = unpx(pad.l, pad.t), [s0, e0] = unpx(W - pad.r, H - pad.b), ticksLa = [], ticksLo = [];
  for (let i = Math.ceil(s0 * 60 / st); i <= n0 * 60 / st; i++) ticksLa.push(i * st / 60);
  for (let i = Math.ceil(w0 * 60 / st); i <= e0 * 60 / st; i++) ticksLo.push(i * st / 60);
  g.strokeStyle = C.grid; g.lineWidth = 1; g.beginPath();
  for (const la of ticksLa) { const y = Math.round(px(la, 0)[1]) + .5; g.moveTo(0, y); g.lineTo(W, y); }
  for (const lo of ticksLo) { const x = Math.round(px(0, lo)[0]) + .5; g.moveTo(x, 0); g.lineTo(x, H); }
  g.stroke();

  if (layers.flow) for (const f of M.vector_field) {
    const [x, y] = px(f.lat, f.lon);
    arrow(x, y, f.wind_u, f.wind_v, 12 + f.wind_speed_ms, "#8fa3b5", 1.2); arrow(x, y, f.curr_u, f.curr_v, 8 + f.curr_speed_ms * 14, C.blue, 1.2);
  }
  // Forecast
  const snaps = M.drift.snapshots, S = snaps[horizon];
  g.lineWidth = 1; g.strokeStyle = "#e3a3c8"; g.setLineDash([4, 4]); snaps.forEach((s, i) => { if (i < horizon) { path(s.hull_95_latlon, true); g.stroke(); } }); g.setLineDash([]);
  path(S.hull_95_latlon, true); g.fillStyle = "#c2187a14"; g.fill();
  path(S.hull_50_latlon, true); g.fillStyle = "#c2187a1f"; g.fill(); g.strokeStyle = C.magenta; g.lineWidth = 1; g.stroke();
  if (layers.particles) { g.fillStyle = "#c2187a73"; for (const p of S.particles_latlon) { const [x, y] = px(p[0], p[1]); g.fillRect(x - 1, y - 1, 2.2, 2.2); } }
  path(S.hull_95_latlon, true); g.lineWidth = 2.5; g.strokeStyle = C.magenta; g.stroke();
  const cen = M.drift.centroid_track; const share = Math.max(2, Math.round(1 + (cen.length - 1) * Math.min(1, S.elapsed_h / M.drift.horizon_hours)));
  path(cen.slice(0, share)); g.setLineDash([8, 5]); g.lineWidth = 1.5; g.stroke(); g.setLineDash([]);

  // Tracks up to the selected time
  const past = M.records.slice(0, idx + 1), r = M.records[idx];
  if (layers.gps) { g.fillStyle = C.amber; for (const p of past) if (p.received && p.has_gps_fix && !p.rejected) { const [x, y] = px(p.gps_lat, p.gps_lon); g.beginPath(); g.arc(x, y, 1.7, 0, 7); g.fill(); } }
  path(past.map(p => [p.true_lat, p.true_lon])); g.strokeStyle = C.ink; g.lineWidth = 1.5; g.stroke();
  path(past.map(p => [p.kf_lat, p.kf_lon])); g.strokeStyle = C.blue; g.lineWidth = 2.5; g.stroke();
  const close = view.mpp < 8;
  for (const p of past) if (p.rejected) {
    const [x, y] = px(p.gps_lat, p.gps_lon), [kx, ky] = px(p.kf_lat, p.kf_lon);
    g.strokeStyle = C.bad; g.lineWidth = 1; g.setLineDash([2, 3]); g.beginPath(); g.moveTo(kx, ky); g.lineTo(x, y); g.stroke(); g.setLineDash([]);
    g.lineWidth = 2.5; g.beginPath(); g.moveTo(x - 5, y - 5); g.lineTo(x + 5, y + 5); g.moveTo(x + 5, y - 5); g.lineTo(x - 5, y + 5); g.stroke();
    if (close) halo("Bad fix, rejected", x + (x < kx ? -10 : 10), y + 5, C.bad, x < kx ? "right" : "left");
  }
  for (const f of M.doppler_fused_events) if (f.t_sec <= r.t_sec) {
    const [x, y] = px(f.lat, f.lon); g.fillStyle = C.magenta; g.strokeStyle = "#fff"; g.lineWidth = 2;
    g.beginPath(); g.moveTo(x, y - 9); g.lineTo(x + 8, y + 6); g.lineTo(x - 8, y + 6); g.closePath(); g.stroke(); g.fill();
    if (close) halo("Satellite Doppler fix", x + 10, y + 26, C.magenta);
  }
  if (layers.uncertainty) { covEllipse(r.kf_lat, r.kf_lon, r.kf_cov2); g.fillStyle = "#1f6fc422"; g.fill(); g.strokeStyle = C.blue; g.lineWidth = 1.2; g.stroke(); }
  const [x, y] = px(r.kf_lat, r.kf_lon); g.beginPath(); g.arc(x, y, 6, 0, 7); g.fillStyle = C.blue; g.fill(); g.strokeStyle = "#fff"; g.lineWidth = 2; g.stroke();
  // Where the simulated vessel really went after the last fix (never given to the forecast)
  if (layers.future && M.drift.true_track_after) {
    const T = M.drift.true_track_after, n = Math.max(2, Math.min(T.length, Math.round(S.elapsed_h * 6) + 1));
    path(T.slice(0, n)); g.strokeStyle = C.ink; g.lineWidth = 1.5; g.setLineDash([2, 4]); g.stroke(); g.setLineDash([]);
    const [ex, ey] = px(S.true_lat, S.true_lon); g.beginPath(); g.arc(ex, ey, 5, 0, 7); g.fillStyle = "#fff"; g.fill(); g.strokeStyle = C.ink; g.lineWidth = 2.5; g.stroke();
    halo(S.true_inside_95 ? "Really here: inside" : "Really here: outside", ex + 11, ey + 5, S.true_inside_95 ? C.ink : C.bad, "left", "13px ");
  }
  // Label the forecast at the top of its outline
  const top = S.hull_95_latlon.reduce((a, b) => b[0] > a[0] ? b : a), [tx, ty] = px(top[0], top[1]);
  if ((snaps.at(-1).hull_95_latlon.length && view.mode !== "track")) halo(`${area(S.area_95_km2)} km² to search after ${span(S.elapsed_h)}`, Math.min(Math.max(tx, pad.l + 130), W - 170), Math.max(ty - 16, pad.t + 24), C.magenta, "center", "600 17px ");
  g.restore();

  // Chart border with alternating scale bars and position labels
  g.fillStyle = "#fff"; g.fillRect(0, 0, W, pad.t); g.fillRect(0, H - pad.b, W, pad.b); g.fillRect(0, 0, pad.l, H); g.fillRect(W - pad.r, 0, pad.r, H);
  g.strokeStyle = C.ink; g.lineWidth = 1; g.strokeRect(pad.l - .5, pad.t - .5, W - pad.l - pad.r + 1, H - pad.t - pad.b + 1);
  g.strokeRect(pad.l - 6.5, pad.t - 6.5, W - pad.l - pad.r + 13, H - pad.t - pad.b + 13);
  g.fillStyle = C.ink;
  const half = st / 120;
  for (const la of [ticksLa[0] - st / 60, ...ticksLa]) { const a = Math.min(px(la, 0)[1], H - pad.b), b = Math.max(px(la + half, 0)[1], pad.t); if (a > b) { g.fillRect(pad.l - 5, b, 3, a - b); g.fillRect(W - pad.r + 3, b, 3, a - b); } }
  for (const lo of [ticksLo[0] - st / 60, ...ticksLo]) { const a = Math.max(px(0, lo)[0], pad.l), b = Math.min(px(0, lo + half)[0], W - pad.r); if (b > a) { g.fillRect(a, pad.t - 5, b - a, 3); g.fillRect(a, H - pad.b + 3, b - a, 3); } }
  g.font = "12px " + css("--face"); const dg = st < .1 ? 2 : st < 1 ? 1 : 0;
  g.textAlign = "center"; for (const lo of ticksLo) { const X = px(0, lo)[0]; if (X > pad.l + 34 && X < W - pad.r - 30) g.fillText(lonText(lo, dg), X, H - 6); }
  for (const la of ticksLa) { const Y = px(la, 0)[1]; if (Y > pad.t + 34 && Y < H - pad.b - 34) { g.save(); g.translate(13, Y); g.rotate(-Math.PI / 2); g.fillText(latText(la, dg), 0, 12); g.restore(); } }
  drawRose(r.env); drawScale();
}
function drawRose(e) {
  const R = 44, x = W - pad.r - 78, y = H - pad.b - 206;
  if (W < 620) return;
  g.fillStyle = "#ffffffd9"; g.fillRect(x - 74, y - 68, 148, 164);
  g.strokeStyle = C.magenta; g.lineWidth = 1; g.beginPath(); g.arc(x, y, R, 0, 7); g.stroke();
  for (let a = 0; a < 360; a += 10) { const t = a * Math.PI / 180, l = a % 90 ? a % 30 ? 4 : 7 : 10; g.beginPath(); g.moveTo(x + Math.sin(t) * R, y - Math.cos(t) * R); g.lineTo(x + Math.sin(t) * (R - l), y - Math.cos(t) * (R - l)); g.stroke(); }
  g.font = "600 14px " + css("--face"); g.fillStyle = C.magenta; g.textAlign = "center"; g.fillText("N", x, y - R - 6);
  arrow(x - e.wind_u_ms / e.wind_speed_ms * 26, y + e.wind_v_ms / e.wind_speed_ms * 26, e.wind_u_ms, e.wind_v_ms, 50, C.ink, 2.5);
  arrow(x, y, e.current_u_ms, e.current_v_ms, 24, C.blue, 2.5);
  g.font = "13px " + css("--face"); g.fillStyle = C.ink; g.fillText(`Wind ${num(e.wind_speed_ms)} m/s`, x, y + R + 21);
  g.fillStyle = C.blue; g.fillText(`Current ${num(e.current_speed_ms, 2)} m/s`, x, y + R + 39);
}
function drawScale() {
  const want = 110 * view.mpp, p = 10 ** Math.floor(Math.log10(want)), m = [5, 2, 1].map(k => k * p).find(v => v <= want) || p, w = m / view.mpp;
  const x = W - pad.r - 16 - w, y = H - pad.b - 62; if (W < 620) return;
  g.strokeStyle = C.ink; g.lineWidth = 1.5; g.beginPath(); g.moveTo(x, y - 5); g.lineTo(x, y); g.lineTo(x + w, y); g.lineTo(x + w, y - 5); g.stroke();
  halo(m >= 1000 ? `${m / 1000} km` : `${+m.toPrecision(2)} m`, x + w / 2, y - 7, C.ink, "center", "13px ");
}
new ResizeObserver(() => {
  const b = cv.getBoundingClientRect(); if (!b.width) return;
  const first = !W; W = b.width; H = b.height; const d = devicePixelRatio || 1; cv.width = W * d; cv.height = H * d;
  if (M) buildTimeline();
  if (M) view.mode === "free" && !first ? draw() : fit(view.mode);
}).observe(cv);
cv.addEventListener("wheel", e => { e.preventDefault(); zoom(e.deltaY > 0 ? 1.2 : 1 / 1.2, e.offsetX, e.offsetY); }, {passive: false});
let grab = null;
cv.addEventListener("pointerdown", e => { grab = [e.clientX, e.clientY]; cv.setPointerCapture(e.pointerId); cv.classList.add("drag"); untip(); });
cv.addEventListener("pointerup", () => { grab = null; cv.classList.remove("drag"); });
cv.addEventListener("pointercancel", () => { grab = null; cv.classList.remove("drag"); });
cv.addEventListener("pointerleave", untip);
cv.addEventListener("pointermove", e => {
  if (!M) return;
  if (grab) {
    view.lon -= (e.clientX - grab[0]) * view.mpp / lonM(view.lat); view.lat += (e.clientY - grab[1]) * view.mpp / LAT_M;
    grab = [e.clientX, e.clientY]; view.mode = "free"; markFit(); return draw();
  }
  let best = null, d = 16;
  for (let i = 0; i <= idx; i++) { const p = M.records[i], [x, y] = px(p.kf_lat, p.kf_lon), k = Math.hypot(x - e.offsetX, y - e.offsetY); if (k < d) { d = k; best = p; } }
  if (best) return tip(e, [[latText(best.kf_lat) + " " + lonText(best.kf_lon), ""], [`${num(best.kf_err_m)} m`, "error"], [`${num(best.kf_r95_m, 0)} m`, "95% radius"]], mmss(best.t_sec));
  const [la, lo] = unpx(e.offsetX, e.offsetY); tip(e, [[latText(la) + " " + lonText(lo), ""]]);
});
cv.addEventListener("keydown", e => {
  const s = 60 * view.mpp, k = e.key;
  if (k === "+" || k === "=") zoom(1 / 1.2); else if (k === "-") zoom(1.2);
  else if (k.startsWith("Arrow")) { if (k === "ArrowLeft") view.lon -= s / lonM(view.lat); if (k === "ArrowRight") view.lon += s / lonM(view.lat); if (k === "ArrowUp") view.lat += s / LAT_M; if (k === "ArrowDown") view.lat -= s / LAT_M; view.mode = "free"; markFit(); draw(); }
  else return; e.preventDefault();
});
$("fit-track").onclick = () => fit("track"); $("fit-search").onclick = () => fit("search");
$("zoom-in").onclick = () => zoom(1 / 1.4); $("zoom-out").onclick = () => zoom(1.4);
for (const [k, label] of [["particles", "Drift simulation points"], ["gps", "GPS fixes"], ["uncertainty", "Position uncertainty"], ["future", "What really happened next"], ["flow", "Wind and current field"]]) {
  const box = el("input", {type: "checkbox", checked: layers[k]}); box.onchange = () => { layers[k] = box.checked; draw(); };
  $("layers").append(el("label", {}, box, label));
}
for (const [colour, label, kind] of [[C.ink, "True track"], [C.blue, "Estimated track"], [C.amber, "GPS fixes", "dot"], [C.magenta, "Search area, 95% and 50%"]]) {
  const s = sv("svg", {width: 20, height: 10}); s.append(kind ? sv("circle", {cx: 10, cy: 5, r: 3, fill: colour}) : sv("line", {x1: 0, x2: 20, y1: 5, y2: 5, stroke: colour, "stroke-width": 2.5}));
  $("map-legend").append(el("span", {}, s, label));
}
function buildHorizons() {
  $("horizons").replaceChildren(...M.drift.snapshots.map((s, i) => { const b = el("button", {type: "button", textContent: span(s.elapsed_h)}); b.onclick = () => { horizon = i; if (view.mode === "track") fit("search"); markHorizon(); draw(); renderNow(); }; return b; }));
  markHorizon();
}
const markHorizon = () => [...$("horizons").children].forEach((b, i) => b.setAttribute("aria-pressed", i === horizon));

/* ---------- time ---------- */
function buildTimeline() {
  const last = M.records.length - 1, dur = M.records[last].t_sec, pct = t => t / dur * 100;
  $("scrub").max = last; $("bands").replaceChildren(); $("marks").replaceChildren();
  const names = {dropout: "GPS lost", outlier: "Bad GPS fix", tether: "Tether detached", doppler: "Satellite fix"};
  const evs = M.events.filter(e => names[e.type]).sort((a, b) => a.t_start_s - b.t_start_s);
  const width = $("marks").clientWidth || 900, ends = [-99, -99];
  evs.forEach((e, n) => {
    if (e.type === "dropout") { const d = el("div"); d.style.left = pct(e.t_start_s) + "%"; d.style.width = pct(e.t_end_s - e.t_start_s) + "%"; $("bands").append(d); }
    const x = pct(e.t_start_s) / 100 * width, w = names[e.type].length * 7 + 12;
    const next = evs[n + 1] ? pct(evs[n + 1].t_start_s) / 100 * width : 1e9, left = next < x + w && x - w > Math.max(0, ends[0]);
    const row = left || x > ends[0] ? 0 : x > ends[1] ? 1 : ends[0] <= ends[1] ? 0 : 1; ends[row] = left ? x : x + w;
    const b = el("button", {type: "button", textContent: names[e.type], title: `${names[e.type]} at ${mmss(e.t_start_s)}`, className: (row ? "low" : "") + (left ? " left" : "")});
    b.style.left = pct(e.t_start_s) + "%"; b.onclick = () => { stop(); setTime(e.idx ?? e.idx_start); fit("track"); }; $("marks").append(b);
  });
}
function setTime(i) {
  idx = Math.max(0, Math.min(i, M.records.length - 1)); const r = M.records[idx];
  $("scrub").value = idx; $("scrub").setAttribute("aria-valuetext", mmss(r.t_sec));
  $("clock").textContent = `${mmss(r.t_sec)} (${r.time_ist} IST)`; renderNow(); draw();
}
function stop() { playing = false; $("play").textContent = "Play"; $("play").setAttribute("aria-label", "Play"); }
$("play").onclick = () => {
  if (playing) return stop();
  if (idx >= M.records.length - 1) setTime(0);
  if (view.mode === "search") fit("track");
  playing = true; $("play").textContent = "Pause"; $("play").setAttribute("aria-label", "Pause");
  let t = M.records[idx].t_sec, prev = performance.now(); const run = M, step = M.scenario.step_s;
  requestAnimationFrame(function tick(now) {
    if (!playing || run !== M) return;
    t += Math.min(.25, (now - prev) / 1000) * +$("speed").value; prev = now;
    const i = Math.floor(t / step); if (i !== idx) setTime(i);
    if (idx >= M.records.length - 1) { stop(); return fit("search"); }
    requestAnimationFrame(tick);
  });
};
$("scrub").oninput = e => { stop(); setTime(+e.target.value); };

/* ---------- side panel ---------- */
function renderNow() {
  const r = M.records[idx], S = M.drift.snapshots[horizon];
  const [cls, text] = r.rejected ? ["bad", "Bad GPS fix rejected"] : r.doppler_event ? ["sat", "Satellite Doppler fix"] : !r.has_gps_fix ? ["dark", "No GPS, estimating"] : r.received ? ["", "GPS fix received"] : r.sent ? ["dark", "Message lost, estimating"] : ["", "Waiting for next message"];
  const dl = rows => el("dl", {}, ...rows.flatMap(([a, b]) => [el("dt", {textContent: a}), el("dd", {textContent: b})]));
  const batt = el("div", {className: "batt"}), fill = el("b"); fill.style.width = r.battery_pct + "%"; if (r.battery_pct < 25) fill.style.background = C.bad; batt.append(fill);
  $("now").replaceChildren(
    el("div", {className: "state " + cls}, el("i"), text),
    el("div", {className: "pos", textContent: `${latText(r.kf_lat)}  ${lonText(r.kf_lon)}`}),
    dl([["95% radius", `${num(r.kf_r95_m, 0)} m`], ["Actual error", `${num(r.kf_err_m)} m`], ["Drifting", `${num(r.kf_speed_ms, 2)} m/s at ${num(r.kf_heading_deg, 0)}°`]]),
    el("hr"),
    dl([["Beacon", r.beacon_id], ["Tether", r.tether_status === "DETACHED" ? "Detached" : "Attached"], ["Signal", `${num(r.rssi_dbm, 0)} dBm, SNR ${num(r.snr_db)} dB`], ["Message", r.received ? `#${r.seq} received` : r.sent ? `#${r.seq} lost` : `#${r.seq} was the last`],
        ["Battery", `${num(r.battery_pct, 0)}%, sends every ${r.tx_interval_s} s`]]), batt,
    el("hr"), sky(r), el("p", {className: "skynote", textContent: `${r.sats_used} satellites used of ${r.sats_heard} heard`}));
}
function sky(r) {
  const s = sv("svg", {viewBox: "0 0 210 210", class: "sky", role: "img", "aria-label": `Sky view: ${r.sats_used} satellites used of ${r.sats_heard} heard`});
  for (const q of [88, 58.7, 29.3]) s.append(sv("circle", {cx: 105, cy: 105, r: q, fill: "none", stroke: C.line}));
  s.append(sv("path", {d: "M105 17V193M17 105H193", stroke: C.grid}));
  for (const [t, x, y] of [["N", 105, 12], ["E", 202, 110], ["S", 105, 207], ["W", 8, 110]]) s.append(sv("text", {x, y, "text-anchor": "middle"}, t));
  for (const q of r.satellites) {
    if (!q.heard) continue;
    const a = q.az_deg * Math.PI / 180, d = (90 - q.elev_deg) / 90 * 88, x = 105 + Math.sin(a) * d, y = 105 - Math.cos(a) * d;
    const n = q.constellation === "GPS" ? sv("circle", {cx: x, cy: y, r: 6}) : sv("rect", {x: x - 5.5, y: y - 5.5, width: 11, height: 11});
    n.setAttribute("fill", q.used ? C.blue : "#fff"); n.setAttribute("stroke", q.used ? "#fff" : C.soft); n.setAttribute("stroke-width", 1.6);
    n.addEventListener("pointermove", e => tip(e, [[`${num(q.cn0_dbhz)} dB-Hz`, "signal"], [`${num(q.elev_deg, 0)}°`, "above horizon"]], `${q.constellation} ${q.prn}, ${q.used ? "used" : "too weak to use"}`)); n.addEventListener("pointerleave", untip);
    s.append(n);
  }
  return s;
}

/* ---------- charts ---------- */
function ticks(lo, hi, n = 5) {
  const raw = (hi - lo) / n || 1, p = 10 ** Math.floor(Math.log10(raw)), st = [1, 2, 2.5, 5, 10].map(k => k * p).find(s => s >= raw), out = [];
  for (let v = Math.ceil(lo / st - 1e-9) * st; v <= hi + st * 1e-6; v += st) out.push(+v.toPrecision(12)); return out;
}
function frame(id, title, sub, series) {
  const f = $(id); f.replaceChildren(el("h2", {textContent: title}), el("p", {className: "sub", textContent: sub}));
  if (series && series.length > 1) f.append(el("div", {className: "legend"}, ...series.map(s => { const k = sv("svg", {width: 20, height: 10}); k.append(s.dots ? sv("circle", {cx: 10, cy: 5, r: 4, fill: s.colour}) : sv("line", {x1: 0, x2: 20, y1: 5, y2: 5, stroke: s.colour, "stroke-width": 2.5})); return el("span", {}, k, s.name); })));
  return f;
}
function tableUnder(f, head, rows) {
  f.append(el("details", {}, el("summary", {textContent: "Show as table"}), el("div", {className: "scroll"}, fillTable(el("table"), head, rows))));
}
function fillTable(t, head, rows) {
  t.replaceChildren(el("thead", {}, el("tr", {}, ...head.map(h => el("th", {textContent: h, scope: "col"})))), el("tbody", {}, ...rows.map(r => el("tr", {}, ...r.map(c => el("td", {textContent: c})))))); return t;
}
function lineChart(id, o) {
  const f = frame(id, o.title, o.sub, o.series), w = 640, h = 250, m = {l: 52, r: 16, t: 12, b: 38};
  const xs = o.series.flatMap(s => s.pts.map(p => p[0])), ys = o.series.flatMap(s => s.pts.map(p => p[1]));
  const x0 = Math.min(...xs), x1 = Math.max(...xs); let y0 = o.y0 ?? Math.min(...ys), y1 = o.y1 ?? Math.max(...ys);
  const yt = ticks(y0, y1); if (o.y1 === undefined && yt.length > 1) { const st = yt[1] - yt[0]; if (yt.at(-1) < y1) yt.push(yt.at(-1) + st); if (yt[0] > y0) yt.unshift(yt[0] - st); y0 = Math.min(y0, yt[0]); y1 = yt.at(-1); }
  const X = v => m.l + (v - x0) / (x1 - x0) * (w - m.l - m.r), Y = v => h - m.b - (v - y0) / (y1 - y0 || 1) * (h - m.t - m.b);
  const s = sv("svg", {viewBox: `0 0 ${w} ${h}`, role: "img", "aria-label": o.title});
  for (const b of o.bands || []) { s.append(sv("rect", {x: X(b[0]), width: X(b[1]) - X(b[0]), y: m.t, height: h - m.t - m.b, fill: "#f8e9c4"})); s.append(sv("text", {x: X(b[0]) + 5, y: m.t + 14}, b[2])); }
  for (const v of yt) { s.append(sv("line", {x1: m.l, x2: w - m.r, y1: Y(v), y2: Y(v), stroke: v === 0 ? C.line : C.grid})); s.append(sv("text", {x: m.l - 8, y: Y(v) + 4, "text-anchor": "end"}, o.yf(v))); }
  for (const v of o.xt || ticks(x0, x1, 6)) s.append(sv("text", {x: X(v), y: h - m.b + 18, "text-anchor": "middle"}, o.xf(v)));
  s.append(sv("text", {x: (m.l + w - m.r) / 2, y: h - 3, "text-anchor": "middle"}, o.xl));
  for (const q of o.series) if (q.dots) for (const p of q.pts) s.append(sv("circle", {cx: X(p[0]), cy: Y(p[1]), r: 4, fill: q.colour, stroke: "#fff", "stroke-width": 1.5}));
    else s.append(sv("path", {d: "M" + q.pts.map(p => `${X(p[0]).toFixed(1)} ${Y(p[1]).toFixed(1)}`).join("L"), fill: "none", stroke: q.colour, "stroke-width": 2, "stroke-linejoin": "round"}));
  const hair = sv("line", {y1: m.t, y2: h - m.b, stroke: C.ink, visibility: "hidden"}), hit = sv("rect", {x: m.l, y: m.t, width: w - m.l - m.r, height: h - m.t - m.b, fill: "transparent"}); s.append(hair, hit);
  hit.addEventListener("pointermove", e => {
    const b = s.getBoundingClientRect(), v = x0 + ((e.clientX - b.left) / b.width * w - m.l) / (w - m.l - m.r) * (x1 - x0);
    const near = q => q.pts.reduce((a, p) => Math.abs(p[0] - v) < Math.abs(a[0] - v) ? p : a), at = near(o.series[0])[0];
    hair.setAttribute("x1", X(at)); hair.setAttribute("x2", X(at)); hair.setAttribute("visibility", "visible");
    tip(e, o.series.map(q => [o.vf(q.pts.reduce((a, p) => Math.abs(p[0] - at) < Math.abs(a[0] - at) ? p : a)[1]), q.name, q.colour]), o.hf ? o.hf(at) : o.xf(at));
  });
  hit.addEventListener("pointerleave", () => { hair.setAttribute("visibility", "hidden"); untip(); });
  f.append(s); tableUnder(f, o.table.head, o.table.rows);
}
function barChart(id, o) {
  const f = frame(id, o.title, o.sub), w = 640, h = 250, m = {l: 52, r: 16, t: 22, b: 38}, yt = ticks(0, Math.max(...o.bars.map(b => b.v)));
  const st = yt[1] - yt[0]; if (yt.at(-1) < Math.max(...o.bars.map(b => b.v))) yt.push(yt.at(-1) + st);
  const Y = v => h - m.b - v / yt.at(-1) * (h - m.t - m.b), cell = (w - m.l - m.r) / o.bars.length, bw = Math.min(46, cell * .62), s = sv("svg", {viewBox: `0 0 ${w} ${h}`, role: "img", "aria-label": o.title});
  for (const v of yt) { s.append(sv("line", {x1: m.l, x2: w - m.r, y1: Y(v), y2: Y(v), stroke: v ? C.grid : C.line})); s.append(sv("text", {x: m.l - 8, y: Y(v) + 4, "text-anchor": "end"}, o.yf(v))); }
  o.bars.forEach((b, i) => {
    const x = m.l + cell * (i + .5), y = Y(b.v), y2 = h - m.b, r = Math.min(4, y2 - y);
    const hit = sv("rect", {x: x - cell / 2, y: m.t, width: cell, height: h - m.t - m.b, fill: "transparent", class: "hit"});
    hit.addEventListener("pointermove", e => tip(e, b.tip, b.label)); hit.addEventListener("pointerleave", untip);
    s.append(hit, sv("path", {class: "bar", "pointer-events": "none", fill: C.blue, d: `M${x - bw / 2} ${y2}V${y + r}q0-${r} ${r}-${r}h${bw - 2 * r}q${r} 0 ${r} ${r}V${y2}z`}));
    s.append(sv("text", {x, y: y - 6, "text-anchor": "middle", class: "lab", "pointer-events": "none"}, o.lf(b.v)), sv("text", {x, y: h - m.b + 18, "text-anchor": "middle"}, b.label));
  });
  s.append(sv("text", {x: (m.l + w - m.r) / 2, y: h - 3, "text-anchor": "middle"}, o.xl)); f.append(s); tableUnder(f, o.table.head, o.table.rows);
}
const facts = (id, list) => $(id).replaceChildren(...list.map(([v, t]) => el("div", {}, el("strong", {textContent: v}), el("span", {textContent: t}))));

/* ---------- accuracy ---------- */
const minuteTicks = R => { const end = R.at(-1).t_sec, st = end > 3600 ? 1200 : 300, out = []; for (let t = 0; t <= end; t += st) out.push(t); return out; };
const dopplerPair = m => { const i = m.records.findIndex(r => r.doppler_event); return i > 0 ? [m.records[i - 1].kf_err_m, m.records[i].kf_err_m, m.records[i - 1].kf_r95_m, m.records[i].kf_r95_m] : null; };
function buildAccuracy() {
  const R = M.records, s = M.summary, inside = R.filter(r => r.kf_err_m <= r.kf_r95_m).length / R.length * 100, d = dopplerPair(M);
  const list = [[`${num(s.kf_rmse_m)} m`, "typical position error (RMS), blackouts included"], [`${num(s.raw_gps_rmse_m)} m`, "typical raw GPS error (RMS), while GPS works"],
    [`${num(inside, 0)}%`, "of the time the true position is inside the 95% radius"], [`${s.rejected_outliers}`, "bad GPS fixes rejected"]];
  if (d) list.push([`${dist(d[2])} to ${dist(d[3])}`, `95% radius before and after the satellite fix (real error ${num(d[0], 0)} to ${num(d[1], 0)} m)`]);
  list.push([`${s.forecast_inside_95} of ${s.forecast_checks}`, "forecast search areas that held the true position later on"]);
  facts("acc-facts", list);
  const gaps = M.events.filter(e => e.type === "dropout").map(e => [e.t_start_s, e.t_end_s, "No GPS"]);
  lineChart("c-error", {title: "Position error", sub: "Metres from the true position, against the 95% radius the filter claims", y0: 0, bands: gaps,
    series: [{name: "Actual error", colour: C.blue, pts: R.map(r => [r.t_sec, r.kf_err_m])}, {name: "95% radius", colour: C.magenta, pts: R.map(r => [r.t_sec, r.kf_r95_m])}],
    xl: "Minutes into the mission", xt: minuteTicks(R), xf: v => v / 60, hf: mmss, yf: v => v, vf: v => `${num(v)} m`,
    table: {head: ["Time", "Error (m)", "95% radius (m)"], rows: R.filter((_, i) => i % 6 === 0).map(r => [mmss(r.t_sec), num(r.kf_err_m), num(r.kf_r95_m)])}});
  const S = M.drift.snapshots;
  lineChart("c-area", {title: "Search area growth", sub: `Square kilometres after the last fix, ${M.drift.object_label}`, y0: 0,
    series: [{name: "95% area", colour: C.magenta, pts: S.map(x => [x.elapsed_h, x.area_95_km2])}, {name: "50% area", colour: C.blue, pts: S.map(x => [x.elapsed_h, x.area_50_km2])}],
    xl: "Hours since last fix", xf: v => v, hf: span, yf: v => v.toLocaleString("en"), vf: v => `${area(v)} km²`,
    table: {head: ["After", "95% (km²)", "50% (km²)", "Drift (km)"], rows: S.map(x => [span(x.elapsed_h), area(x.area_95_km2), area(x.area_50_km2), num(x.drift_distance_km, 2)])}});
  const V = M.validations_5m;
  barChart("c-drift", {title: "Drift forecast checks", sub: "Metres between the forecast and actual position, about every 5 minutes", xl: "Time of check", yf: v => v, lf: v => num(v, 0),
    bars: V.map(v => ({v: v.error_m, label: mmss(v.t_end_s), tip: [[`${num(v.error_m)} m`, "error"], [`${num(v.pred_disp_m, 0)} m`, "forecast drift"], [`${num(v.actual_disp_m, 0)} m`, "actual drift"]]})),
    table: {head: ["Time", "Error (m)", "Forecast (m)", "Actual (m)"], rows: V.map(v => [mmss(v.t_end_s), num(v.error_m), num(v.pred_disp_m), num(v.actual_disp_m)])}});
  lineChart("c-batt", {title: "Beacon battery", sub: "Percent remaining. The beacon sends less often as it drops", y0: 0, y1: 100, series: [{name: "Battery", colour: C.blue, pts: R.map(r => [r.t_sec, r.battery_pct])}],
    xl: "Minutes into the mission", xt: minuteTicks(R), xf: v => v / 60, hf: v => { const r = R.find(q => q.t_sec === v); return `${mmss(v)}, sends every ${r.tx_interval_s} s`; }, yf: v => v + "%", vf: v => num(v) + "%",
    table: {head: ["Time", "Battery", "Sends every"], rows: R.filter((_, i) => i % 12 === 0).map(r => [mmss(r.t_sec), num(r.battery_pct) + "%", r.tx_interval_s + " s"])}});
}
async function loadCompare() {
  const q = settings(), key = JSON.stringify({...q, scenario: ""}); if (key === compareKey) return; compareKey = key;
  try {
    const ms = await Promise.all([...$("f-scenario").options].map(o => o.value === M.scenario.id ? M : getJSON("/api/mission?" + new URLSearchParams({...q, scenario: o.value}))));
    if (compareKey !== key) return;
    fillTable($("compare"), ["Scenario", "Without GPS", "Position error", "95% radius before satellite fix", "95% radius after satellite fix", "Drift check error", `Search area, ${span(M.drift.horizon_hours)}`], ms.map(m => { const d = dopplerPair(m) || [0, 0, 0, 0], s = m.summary;
      return [m.scenario.name, mmss(s.seconds_without_gps) + " min", `${num(s.kf_rmse_m)} m`, dist(d[2]), dist(d[3]), `${num(s.drift_5m_rms_m)} m`, `${area(s.search_area_95_km2)} km²`]; }));
  } catch (e) { compareKey = ""; $("compare").replaceChildren(el("caption", {className: "err", textContent: `Could not compare the scenarios. ${e.message}.`})); }
}

/* ---------- satellite pass ---------- */
async function loadPass() {
  passLoaded = true; $("p-status").className = ""; $("p-status").textContent = "Calculating…";
  try {
    const D = await getJSON("/api/doppler?" + new URLSearchParams({max_elev: $("p-elev").value, carrier_mhz: $("p-carrier").value, crystal_ppm: $("p-ppm").value, mc_trials: $("p-trials").value}));
    $("p-status").textContent = "";
    const p = D.solution.primary, t = D.stft, c = D.monte_carlo, tw = D.solution.mirror_twin;
    facts("pass-facts", [[`${num(p.error_km * 1000, 0)} m`, "position error on this pass"], [`${num(c.rmse_km, 2)} km`, `typical error (RMS) over ${c.trials} passes`], [`${num(t.peak_doppler_hz / 1000, 1)} kHz`, "largest frequency shift"],
      [`${num(tw.separation_km, 0)} km`, "to the mirror-image answer on the other side of the track, which one pass cannot rule out"]]);
    lineChart("c-curve", {title: "Frequency shift during the pass", sub: "Kilohertz. The steepest point is when the satellite is closest",
      series: [{name: "Expected", colour: C.blue, pts: t.t_dense_s.map((x, i) => [x, t.f_dense_hz[i] / 1000])}, {name: "Measured", colour: C.amber, dots: true, pts: t.t_bursts_s.map((x, i) => [x, t.f_meas_hz[i] / 1000])}],
      xl: "Seconds from closest approach", xf: v => +v.toFixed(0), yf: v => v, vf: v => `${num(v, 2)} kHz`,
      table: {head: ["Seconds", "Measured (Hz)", "True (Hz)", "Error (Hz)"], rows: t.t_bursts_s.map((x, i) => [num(x, 0), num(t.f_meas_hz[i]), num(t.f_true_hz[i]), num(t.pitch_errors_hz[i], 2)])}});
    const E = D.sweeps.by_elevation;
    barChart("c-elev", {title: "Error by pass height", sub: "Kilometres (RMS). Nearly overhead passes locate the beacon worst", xl: "Highest point of the pass above the horizon", yf: v => v, lf: v => num(v, 2),
      bars: E.map(x => ({v: x.total_rmse_km, label: x.max_elev_deg + "°", tip: [[`${num(x.total_rmse_km, 2)} km`, "total"], [`${num(x.along_rmse_km, 2)} km`, "along the track"], [`${num(x.cross_rmse_km, 2)} km`, "across the track"]]})),
      table: {head: ["Height", "Total (km)", "Along (km)", "Across (km)"], rows: E.map(x => [x.max_elev_deg + "°", num(x.total_rmse_km, 3), num(x.along_rmse_km, 3), num(x.cross_rmse_km, 3)])}});
    scatter(c);
  } catch (e) { passLoaded = false; $("p-status").className = "err"; $("p-status").textContent = `Could not run the pass. ${e.message}.`; }
}
function scatter(c) {
  const f = frame("c-scatter", "Where repeated passes put the beacon", "Kilometres from the true position, one dot per simulated pass"), w = 620, h = 400, k = [...c.scatter_km.flat().map(Math.abs)].reduce((a, b) => Math.max(a, b), .1) * 1.08;
  const s = sv("svg", {viewBox: `0 0 ${w} ${h}`, role: "img", "aria-label": "Scatter of position errors"}), cx = w / 2, cy = 180, u = 160 / k, X = v => cx + v * u, Y = v => cy - v * u;
  for (const v of ticks(-k, k, 6)) { s.append(sv("line", {x1: X(v), x2: X(v), y1: Y(k), y2: Y(-k), stroke: v ? C.grid : C.line}), sv("line", {x1: X(-k), x2: X(k), y1: Y(v), y2: Y(v), stroke: v ? C.grid : C.line}), sv("text", {x: X(v), y: Y(-k) + 18, "text-anchor": "middle"}, v), sv("text", {x: X(-k) - 8, y: Y(v) + 4, "text-anchor": "end"}, v)); }
  s.append(sv("text", {x: cx, y: h - 12, "text-anchor": "middle"}, "Across the satellite track (km)"), sv("text", {transform: `translate(${X(-k) - 50} ${cy}) rotate(-90)`, "text-anchor": "middle"}, "Along the track (km)"));
  for (const [a, x] of c.scatter_km) { const n = sv("circle", {cx: X(x), cy: Y(a), r: 4.5, fill: C.blue, stroke: "#fff", "stroke-width": 1.2}); n.addEventListener("pointermove", e => tip(e, [[`${num(Math.hypot(a, x), 2)} km`, "error"], [`${num(a, 2)} km`, "along"], [`${num(x, 2)} km`, "across"]])); n.addEventListener("pointerleave", untip); s.append(n); }
  s.append(sv("path", {d: `M${cx - 8} ${cy}H${cx + 8}M${cx} ${cy - 8}V${cy + 8}`, stroke: C.magenta, "stroke-width": 3, "pointer-events": "none"}), sv("text", {x: X(k) + 12, y: cy + 4, class: "lab"}, "True position at centre"));
  f.append(s); tableUnder(f, ["Pass", "Along (km)", "Across (km)"], c.scatter_km.map((p, i) => [i + 1, num(p[0], 3), num(p[1], 3)]));
}
$("p-elev").oninput = e => { $("p-elev-out").textContent = e.target.value + "°"; };
$("pass-form").onsubmit = e => { e.preventDefault(); loadPass(); };

/* ---------- packets ---------- */
function buildPackets() {
  const keep = {all: () => true, dark: r => !r.has_gps_fix, bad: r => r.rejected, crc: r => !r.crc_ok}[$("d-filter").value], sent = M.records.filter(r => r.sent), rows = sent.filter(keep);
  $("d-count").textContent = `${rows.length} of ${sent.length} packets`;
  fillTable($("packets"), ["Time", "Packet", "GPS", "Latitude", "Longitude", "95% radius", "Error", "Battery", "Signal", "Checksum"],
    rows.map(r => [mmss(r.t_sec), r.seq, r.rejected ? "Rejected" : r.has_gps_fix ? `${r.sats_used} sats` : "None", latText(r.kf_lat), lonText(r.kf_lon), `${num(r.kf_r95_m, 0)} m`, `${num(r.kf_err_m)} m`, `${num(r.battery_pct, 0)}%`, `${num(r.rssi_dbm, 0)} dBm`, r.crc_ok ? "OK" : "Failed"]));
  const body = $("packets").tBodies[0];
  const pick = (tr, r) => { for (const q of body.rows) q.removeAttribute("aria-selected"); if (!r) { $("nmea-title").textContent = "No packets match this choice."; $("nmea").textContent = ""; return; }
    tr.setAttribute("aria-selected", "true"); $("nmea-title").textContent = `Packet ${r.seq} at ${mmss(r.t_sec)}`; $("nmea").textContent = r.nmea.join("\n"); };
  [...body.rows].forEach((tr, i) => { tr.tabIndex = 0; tr.onclick = () => pick(tr, rows[i]); tr.onkeydown = e => { if (e.key === "Enter") pick(tr, rows[i]); }; });
  pick(body.rows[0], rows[0]);
}
$("d-filter").onchange = buildPackets;

/* ---------- navigation and start ---------- */
const tabs = ["mission", "accuracy", "pass", "data"];
function show(name) {
  untip(); for (const t of tabs) { $("view-" + t).hidden = t !== name; $("tab-" + t).setAttribute("aria-selected", t === name); $("tab-" + t).tabIndex = t === name ? 0 : -1; }
  $("filters").hidden = name === "pass"; if (name !== "mission") stop();
  if (name === "pass" && !passLoaded) loadPass(); if (name === "accuracy" && M) loadCompare();
}
tabs.forEach((t, i) => { $("tab-" + t).onclick = () => show(t); $("tab-" + t).onkeydown = e => { const d = {ArrowRight: 1, ArrowLeft: -1}[e.key]; if (d) { const n = tabs[(i + d + 4) % 4]; show(n); $("tab-" + n).focus(); } }; });
document.addEventListener("click", e => { for (const d of document.querySelectorAll(".pop[open]")) if (!d.contains(e.target)) d.open = false; });
document.addEventListener("keydown", e => { if (e.key === "Escape") for (const d of document.querySelectorAll(".pop[open]")) { d.open = false; d.querySelector("summary").focus(); } });
$("filters").onsubmit = e => { e.preventDefault(); $("tuning").open = false; load(true); };
$("f-scenario").onchange = () => load(false); $("f-object").onchange = $("f-hours").onchange = () => load(true);
$("f-reset").onclick = () => { $("f-model").value = "cv"; $("f-q").value = .004; $("f-uere").value = 5; $("f-inflate").value = 2; $("f-gate").value = 13.8; $("tuning").open = false; load(true); };

const alive = new EventSource("/api/alive"); let wasOpen = false, gone = 0;
alive.onopen = () => { wasOpen = true; clearTimeout(gone); gone = 0; $("stopped").hidden = true; };
alive.onerror = () => { if (wasOpen && !gone) gone = setTimeout(() => { $("stopped").hidden = false; }, 5000); };

(async () => {
  try {
    const s = await getJSON("/api/scenarios"), list = Array.isArray(s.scenarios) ? s.scenarios : Object.values(s.scenarios);
    $("f-scenario").append(...list.map(x => el("option", {value: x.id, textContent: x.name})));
    $("f-object").append(...Object.entries(s.object_categories).map(([k, v]) => el("option", {value: k, textContent: v.label})));
    await document.fonts.ready; await load(false);
  } catch (e) { $("status").className = "err"; $("status").textContent = `Could not start. ${e.message}. Close the window and open the program again.`; }
})();
