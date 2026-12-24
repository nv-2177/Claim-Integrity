"use strict";
// Every value from the server goes in through textContent, never innerHTML.
const $ = (id) => document.getElementById(id);
let token = sessionStorage.getItem("precept-token");
let me = null;
let picked = null;   // {id, version, body} of the rule shown in the detail pane

function el(tag, attrs = {}, ...kids) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") node.className = v;
    else if (k === "onclick") node.addEventListener("click", v);
    else node.setAttribute(k, v);
  }
  for (const kid of kids) node.append(kid instanceof Node ? kid : document.createTextNode(String(kid ?? "")));
  return node;
}
const clear = (node) => { while (node.firstChild) node.removeChild(node.firstChild); return node; };
const pretty = (value) => JSON.stringify(value, null, 2);

function say(text, kind = "") {
  const s = $("status"); s.textContent = text; s.className = "";
  void s.offsetWidth; s.className = kind;               // the same words twice still show again
}
// a table row that opens something, by pointer or by keyboard
const pickRow = (attrs, open, ...cells) => {
  const row = el("tr", { ...attrs, class: "pick", tabindex: "0", onclick: open }, ...cells);
  row.addEventListener("keydown", (e) => { if (e.key === "Enter" && e.target === row) open(); });
  return row;
};

async function call(method, url, body, extra = {}) {
  const headers = { ...extra };
  if (token) headers.Authorization = "Bearer " + token;
  if (body !== undefined) headers["Content-Type"] = "application/json";
  const reply = await fetch(url, { method, headers, body: body === undefined ? undefined : JSON.stringify(body) });
  let data = null;
  try { data = await reply.json(); } catch (_) { /* no body */ }
  if (reply.status === 401 && token) { signOut(); throw new Error("Your session ended. Sign in again."); }
  if (!reply.ok) {
    const detail = data && data.detail;
    throw new Error(typeof detail === "string" ? detail : detail ? pretty(detail) : "HTTP " + reply.status);
  }
  return data;
}
const act = async (job, done) => {
  try { const r = await job(); if (done) say(done, "good"); return r; }
  catch (e) { say(e.message, "error"); return null; }
};

// the claim on the sign-in page: the same line on two dates, as the made-up tables decide it (test_frontend.py checks it)
const ART = [{ date: "09/15/2026", quarter: "2026Q3", limit: 1, stamp: "DENY" }, { date: "10/15/2026", quarter: "2026Q4", limit: 4, stamp: "PAY" }];
let artAt = 0;
function drawArt() {
  const a = ART[artAt % ART.length], stamp = $("artStamp").cloneNode();
  $("artDate").textContent = a.date; $("artQuarter").textContent = a.quarter; $("artLimit").textContent = a.limit;
  stamp.className = "stamp " + a.stamp; stamp.textContent = a.stamp; $("artStamp").replaceWith(stamp);      // a new node, so it lands again
}
drawArt();
setInterval(() => { if (!$("login").hidden && !matchMedia("(prefers-reduced-motion: reduce)").matches) { artAt++; drawArt(); } }, 3200);

// sign in -----------------------------------------------------------------------
function signOut() {
  clearTimeout(liveTimer); stopLoad(); clearTimeout(dayTimer); clearTimeout(previewTimer); dayTurn++; previewTurn++;   // nothing is asked after signing out
  token = null; me = null; sessionStorage.removeItem("precept-token");
  $("tabs").hidden = $("goTo").hidden = true; $("who").textContent = ""; $("menu").close();
  history.replaceState(null, "", location.pathname);
  document.querySelectorAll(".tab").forEach((t) => (t.hidden = true));
  $("login").hidden = false;
}
async function enter() {
  me = await call("GET", "/auth/me");
  $("login").hidden = true; $("tabs").hidden = $("goTo").hidden = false;
  clear($("who")).append(me.user, el("span", { class: "roles" }, ` (${me.roles.join(", ")})`), " ", el("button", { onclick: async () => {
    const bye = call("POST", "/auth/logout"); signOut(); await act(() => bye); } }, "Sign out"));
  show(screenInAddress(), false); say("");
  return true;                                          // a reload stays signed in
}
$("loginForm").addEventListener("submit", async (event) => {
  event.preventDefault();
  const f = new FormData(event.target);
  const r = await act(() => call("POST", "/auth/login", { user: f.get("user"), password: f.get("password") }));
  event.target.reset();
  if (r) { token = r.token; sessionStorage.setItem("precept-token", token); await act(enter); }
});
const screens = [...document.querySelectorAll("#tabs button")].map((b) => b.dataset.tab);
const screenInAddress = () => screens.includes(location.hash.slice(1)) ? location.hash.slice(1) : "command";
function show(name, remember = true) {
  if (remember && screenInAddress() !== name) history.pushState(null, "", "#" + name);
  if ($(name).hidden) scrollTo(0, 0);
  document.querySelectorAll(".tab").forEach((t) => (t.hidden = t.id !== name));
  document.querySelectorAll("#tabs button").forEach((b) => { b.classList.toggle("on", b.dataset.tab === name); if (b.dataset.tab === name) b.setAttribute("aria-current", "page"); else b.removeAttribute("aria-current"); });
  ({ command: loadCommand, claims: loadLines, rules: loadRules, releases: loadReleases, evidence: loadAudit, proof: loadSnaps }[name] || (() => {}))();
}
document.querySelectorAll("#tabs button").forEach((b) => b.addEventListener("click", () => show(b.dataset.tab)));
addEventListener("popstate", () => { if (me) show(screenInAddress(), false); });
const can = (role) => me && me.roles.includes(role);

// command center ------------------------------------------------------------------
$("ccRefresh").addEventListener("click", loadCommand);
function stat(label, value, cls = "") { return el("div", { class: "card" }, el("div", { class: "note" }, label), el("b", { class: cls }, value)); }
async function loadCommand() {
  const c = await act(() => call("GET", "/command"));
  if (!c) return;
  loadScorecard(); loadDay(); drawLive();
  clear($("meta")).append(el("span", { class: "good" }, "Running"), el("span", {}, "Quarters: ", el("b", {}, c.snapshot.quarters.join(", "))), el("span", {}, "Data: ", el("b", {}, c.snapshot.synthetic ? "made-up" : "real CMS")),
    el("span", {}, "Audit log: ", el("b", {}, c.audit.intact ? "intact" : "BROKEN")));
  $("testLoad").hidden = !c.snapshot.synthetic; loadQuarters = c.snapshot.quarters;
  $("dataHere").textContent = c.snapshot.synthetic ? "This server decides on made-up tables." : "This server decides on real CMS tables.";
  const cards = clear($("ccCards"));
  cards.append(stat("Lines received", c.lines_received.toLocaleString("en-US")),
    stat("Active snapshot", c.snapshot.id + (c.snapshot.synthetic ? " (made-up data)" : "")),
    stat("Quarters held", c.snapshot.quarters.join(", ")),
    stat("Audit chain", c.audit.intact ? `intact, ${c.audit.entries} entries` : "BROKEN at " + c.audit.first_bad_seq, c.audit.intact ? "ok" : "bad"),
    stat("Rules", `${c.rules.total} (` + (Object.entries(c.rules.by_state).map(([k, v]) => `${v} ${k}`).join(", ") || "none") + ")"),
    stat("Releases / snapshots", `${c.snapshot.releases} / ${c.snapshot.snapshots}`));
  const out = clear($("ccOutcomes"));
  const kinds = ["PAY", "DENY", "NOT_EVALUABLE", "QUARANTINED"], total = kinds.reduce((n, k) => n + (c.outcomes[k] || 0), 0);
  const bar = el("div", { class: "stack", "aria-hidden": "true" });
  for (const k of kinds) if (c.outcomes[k]) { const part = el("i", { class: "fill " + k, title: `${k}: ${c.outcomes[k]}` }); part.style.flexGrow = c.outcomes[k]; bar.append(part); }
  if (total) out.append(bar);
  out.append(el("div", { class: "chips" }, ...kinds.map((k) => el("span", {}, outcome(k), " ", el("b", {}, (c.outcomes[k] || 0).toLocaleString("en-US")), total ? ` ${Math.round(100 * (c.outcomes[k] || 0) / total)}%` : ""))));
  const body = clear($("ccEdits").tBodies[0]);
  if (!c.top_edits.length) body.append(el("tr", {}, el("td", { colspan: "3", class: "note" }, "None yet. Decide a line on the Claims screen.")));
  for (const e of c.top_edits) body.append(el("tr", {}, el("td", {}, e.rule_id), el("td", {}, e.kind), el("td", {}, e.lines)));
  const w = clear($("ccWaiting"));
  for (const r of c.rules.waiting_for_approval) w.append(el("li", {}, `${r.rule_id} v${r.version}, written by ${r.author}`));
  if (!c.rules.waiting_for_approval.length) w.append(el("li", { class: "note" }, "nothing is waiting"));
  const recent = clear($("ccRecent"));
  for (const e of c.audit.recent) recent.append(el("li", { title: e.at }, el("span", { class: "note" }, e.at.slice(5, 16).replace("T", " ")), ` ${e.action.replaceAll("_", " ")}, ${e.actor}`));
}

// the four views of the overview
let view = "live";
function showView(name) {
  view = name;
  document.querySelectorAll("#views button").forEach((b) => b.setAttribute("aria-selected", b.dataset.view === name));
  document.querySelectorAll(".view").forEach((v) => (v.hidden = v.id !== "view-" + name));
  if (name === "live" && live) drawCharts();             // drawn to the width it has now
}
document.querySelectorAll("#views button").forEach((b, i, all) => {
  b.addEventListener("click", () => showView(b.dataset.view));
  b.addEventListener("keydown", (e) => { const step = { ArrowRight: 1, ArrowLeft: -1 }[e.key]; if (step) { const to = all[(i + step + all.length) % all.length]; to.focus(); showView(to.dataset.view); } });
});

// live charts: every point is a number the service measured about itself (meter.py)
let live = null, liveTimer = null, hoverAt = null, loadQuarters = [], loadRun = 0;
let range = 60;                                          // seconds shown
const ms = (v) => v === 0 ? "0 ms" : v === null || v === undefined ? "none" : v < 10 ? v.toFixed(1) + " ms" : v < 1000 ? Math.round(v) + " ms" : (v / 1000).toFixed(1) + " s";
const whole = (v) => Math.round(v).toLocaleString("en-US");
const CHARTS = [
  { id: "chTime", show: ms, series: [["p50_ms", "Typical", "blue"], ["p95_ms", "Slowest 5%", "amber"]], head: (d) => ms(d.totals.p50_ms), dots: true },
  { id: "chLines", show: whole, series: [["lines", "Lines", "blue"], ["denied", "Denied", "red"]], head: (d) => whole(d.totals.lines) + " lines", fill: 0 },
  { id: "chMemory", show: (v) => whole(v) + " MB", series: [["memory_mb", "Memory", "violet"]], head: (d) => last(d, "memory_mb", (v) => whole(v) + " MB") },
  { id: "chCpu", show: (v) => whole(v) + "%", series: [["cpu", "Processor", "teal"]], head: (d) => last(d, "cpu", (v) => whole(v) + "%") }];
const last = (d, key, show) => { const s = d.seconds.filter((x) => x[key] !== null).pop(); return s ? show(s[key]) : ""; };
const ASKED = { "/claims/stream": "Decide and store claims", "/challenge": "Check lines with both engines", "/command": "Overview numbers", "/scorecard": "Judged criteria", "/releases": "Quarters: list or load", "/incoming": "Quarters waiting to load",
  "/lines": "Recent lines", "/results/{sequence_id}": "One stored result", "/results/{sequence_id}/certificate": "Decision certificate", "/rules": "Rules: list or save", "/replay": "Decide a stored line again", "/auth/login": "Sign in", "/auth/me": "Who is signed in", "/auth/logout": "Sign out", "/audit": "Audit log", "/snapshots": "Snapshots" };
const sv = (tag, attrs = {}, text = "") => { const n = document.createElementNS("http://www.w3.org/2000/svg", tag); for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, v); n.textContent = text; return n; };
const roundUp = (v) => { const p = 10 ** Math.floor(Math.log10(v)); return [1, 2, 4, 5, 10].find((m) => m * p >= v) * p; };
const clock = (t) => new Date(t * 1000).toLocaleTimeString("en-GB");
async function drawLive() {
  clearTimeout(liveTimer);
  if (!me || $("command").hidden) return;
  if (!document.hidden) {
    const d = await call("GET", "/metrics?seconds=" + range).catch(() => null);
    if (!me) return;
    if (d) { live = d; $("kpiLive").textContent = d.totals.p50_ms === null ? "no requests" : ms(d.totals.p50_ms); if (view === "live") drawCharts(); }
  }
  clearTimeout(liveTimer); liveTimer = setTimeout(drawLive, 2000);
}
function drawCharts() {
  for (const c of CHARTS) drawChart(c, live);
  const body = clear($("endpointTable").tBodies[0]);
  for (const e of live.endpoints) body.append(el("tr", {}, el("td", {}, ASKED[e.route] || (e.route.startsWith("/rules") ? "Work on a rule" : e.route.startsWith("/demo") ? "Demo" : e.route)), el("td", {}, el("code", {}, `${e.method} ${e.route}`)),
    el("td", {}, ms(e.p50_ms)), el("td", {}, ms(e.p95_ms)), el("td", {}, ms(e.p99_ms)), el("td", {}, whole(e.count)), el("td", {}, whole(e.refused)), el("td", { class: e.errors ? "bad" : "" }, whole(e.errors))));
  if ($("asNumbers").open) {
    const rows = clear($("secondTable").tBodies[0]), or = (v, show) => v === null ? "" : show(v);
    for (const s of [...live.seconds].reverse()) rows.append(el("tr", {}, el("td", {}, clock(s.t)), el("td", {}, s.requests), el("td", {}, or(s.p50_ms, ms)), el("td", {}, or(s.p95_ms, ms)), el("td", {}, s.lines), el("td", {}, s.denied), el("td", {}, or(s.memory_mb, (v) => v + " MB")), el("td", {}, or(s.cpu, (v) => v + "%"))));
  }
}
$("asNumbers").addEventListener("toggle", () => { if (live) drawCharts(); });
function drawChart(c, d) {
  const box = $(c.id).querySelector(".plot"), W = box.clientWidth, H = 170, L = 48, B = 22, T = 8, R = 6, from = d.now - d.window_s;
  if (!W) return;
  $(c.id).querySelector("figcaption b").textContent = c.head(d);
  // counts are 0 in a quiet second; an answer time or a memory reading that was not taken stays a gap
  const at = new Map(d.seconds.map((s) => [s.t, s])), begins = d.now - d.running_s;
  const value = (t, key) => { const v = at.get(t)?.[key]; return v ?? (c.fill !== undefined && t >= begins ? c.fill : null); };
  const top = roundUp(Math.max(1, ...d.seconds.flatMap((s) => c.series.map(([k]) => s[k] ?? 0))) * 1.05);
  const x = (t) => L + (t - from) / d.window_s * (W - L - R), y = (v) => T + (1 - v / top) * (H - T - B);
  const svg = sv("svg", { width: W, height: H, viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": `${$(c.id).querySelector("figcaption").textContent}, last ${d.window_s === 60 ? "minute" : "5 minutes"}` });
  for (const share of [0, .25, .5, .75, 1]) {
    svg.append(sv("line", { class: "grid", x1: L, x2: W - R, y1: y(top * share), y2: y(top * share) }));
    if (share * 4 % 2 === 0) svg.append(sv("text", { x: L - 7, y: y(top * share) + 4, "text-anchor": "end" }, c.show(top * share)));
  }
  const unit = d.window_s / 5;                             // five steps of a minute, or of 12 seconds
  for (const m of [5, 4, 3, 2, 1, 0]) if (W > 420 || m % 5 === 0) svg.append(sv("text", { x: x(d.now - m * unit), y: H - 5, "text-anchor": m === 5 ? "start" : m ? "middle" : "end" }, m ? (unit === 60 ? `${m} min ago` : `${m * unit} s ago`) : "now"));
  let any = false;
  for (const [key, , colour] of c.series) {
    let path = "", open = false;
    for (let t = from + 1; t <= d.now; t++) {
      const v = value(t, key);
      if (v === null) { if (!c.dots) open = false; continue; }
      any = true; path += `${open ? "L" : "M"}${x(t).toFixed(1)} ${y(v).toFixed(1)}`; open = !c.dots || at.get(t + 1)?.[key] != null;
      if (c.dots) svg.append(sv("circle", { class: "dot " + colour, cx: x(t), cy: y(v), r: 2.5 }));
    }
    svg.append(sv("path", { class: "line " + colour, d: path || "M0 0" }));
  }
  if (!any) svg.append(sv("text", { x: (L + W) / 2, y: H / 2, "text-anchor": "middle" }, "Nothing measured yet"));
  const old = box.querySelector("svg");
  if (old) old.replaceWith(svg); else box.append(svg);
  if (!box.querySelector(".tip")) box.append(el("div", { class: "tip", hidden: "" }));
  if (c.series.length > 1 && !$(c.id).querySelector(".legend")) $(c.id).append(el("div", { class: "legend" }, ...c.series.map(([, name, colour]) => el("span", {}, el("i", { class: "key " + colour }), name))));
  c.point = { x, y, value, L, W, R, H, T, B, from, svg, tip: box.querySelector(".tip") };
  drawHover(c);
}
document.querySelectorAll("#range button").forEach((b) => b.addEventListener("click", () => {
  range = Number(b.dataset.s); hoverAt = null; document.querySelectorAll("#range button").forEach((x) => x.setAttribute("aria-pressed", x === b)); drawLive();
}));
// one line through all four charts, and what each measured at that second
function drawHover(c) {
  const p = c.point;
  if (!p) return;
  p.svg.querySelectorAll(".hover").forEach((n) => n.remove());
  if (hoverAt === null || hoverAt <= p.from) { p.tip.hidden = true; return; }
  p.svg.append(sv("line", { class: "hover", x1: p.x(hoverAt), x2: p.x(hoverAt), y1: p.T, y2: p.H - p.B }));
  const rows = c.series.map(([key, name, colour]) => { const v = p.value(hoverAt, key);
    if (v !== null) p.svg.append(sv("circle", { class: "hover mark " + colour, cx: p.x(hoverAt), cy: p.y(v), r: 4 }));
    return el("div", {}, el("i", { class: "key " + colour }), name + " ", el("b", {}, v === null ? (c.dots ? "no request" : "not measured") : c.show(v))); });
  clear(p.tip).append(el("div", { class: "note" }, clock(hoverAt)), ...rows); p.tip.hidden = false; p.tip.dataset.t = hoverAt;
  const right = p.x(hoverAt) > p.W / 2;
  p.tip.style.left = right ? "auto" : p.x(hoverAt) + 10 + "px"; p.tip.style.right = right ? p.W - p.x(hoverAt) + 10 + "px" : "auto";
}
for (const c of CHARTS) {
  const box = $(c.id).querySelector(".plot");
  box.addEventListener("pointermove", (e) => {
    if (!c.point) return;
    const share = (e.clientX - box.getBoundingClientRect().left - c.point.L) / (c.point.W - c.point.L - c.point.R);
    let t = c.point.from + Math.round(Math.min(1, Math.max(0, share)) * live.window_s);
    // answer times exist only for seconds with a request: take the nearest one close by
    if (c.dots && c.point.value(t, "p50_ms") === null) { const near = live.seconds.filter((s) => s.p50_ms !== null && Math.abs(s.t - t) <= live.window_s / 30).sort((a, b) => Math.abs(a.t - t) - Math.abs(b.t - t))[0]; if (near) t = near.t; }
    hoverAt = Math.max(c.point.from + 1, t); CHARTS.forEach(drawHover);
  });
  box.addEventListener("pointerleave", () => { hoverAt = null; CHARTS.forEach(drawHover); });
}
addEventListener("resize", () => { if (live && view === "live" && !$("command").hidden) drawCharts(); });

showView(view);

// made-up claims through the normal claim address, so the charts have something to show
function stopLoad() { loadRun++; $("testLoad").textContent = "Run a 15-second test"; }
$("testLoad").addEventListener("click", async () => {
  if ($("testLoad").textContent.startsWith("Stop")) { stopLoad(); return; }
  showView("live");
  const run = ++loadRun, start = performance.now(), codes = ["Z4001", "Z4005", "Z1001", "Z1002", "Z1003", "Z1004"], name = "test" + Date.now() % 1e8;
  let sent = 0, answered = 0, batch = 0;
  while (run === loadRun && performance.now() - start < 15000) {
    $("testLoad").textContent = `Stop (${Math.ceil(15 - (performance.now() - start) / 1000)} s left)`;
    const size = 40 + 20 * (batch % 5);
    const lines = Array.from({ length: size }, (_, i) => ({ claim_id: name, line_id: `${batch}-${i}`, beneficiary: `${name}-${batch}-${i >> 1}`, provider: "p1", dos: midQuarter(loadQuarters[i % loadQuarters.length]), source: "practitioner", code: codes[i % codes.length], modifiers: "", units: String(1 + (i >> 2) % 4) }));
    const r = await act(() => call("POST", "/claims/stream", { lines }));
    if (!r) break;
    sent += size; answered += r.results.length; batch += 1;
    if (run === loadRun) $("loadNote").textContent = `Test running: ${whole(answered)} made-up lines decided and stored.`;
    await new Promise((f) => setTimeout(f, 120));
  }
  if (!me) return;
  if (run === loadRun) stopLoad();
  $("loadNote").textContent = `Test finished: ${whole(sent)} made-up lines sent, ${whole(answered)} answered. They are stored like any other line.`;
  loadCommand();
});

// which real tables were loaded and run, and which are missing: the counts recorded in DATA.md
const SHEET_SOURCES = { PRA: "practitioner", OPH: "hospital outpatient", DME: "medical equipment" };
function drawData(d) {
  $("data").hidden = !d.tables.length;
  const quarters = [...new Set(d.tables.map((t) => t.quarter))], kinds = [...new Set(d.tables.map((t) => t.table + " " + t.source))];
  $("dataHead").textContent = `${d.rows.toLocaleString("en-US")} rows of real CMS tables loaded, ${d.refused.toLocaleString("en-US")} refused`;
  clear($("dataTable").tHead).append(el("tr", {}, el("th", {}, "Table"), ...quarters.map((q) => el("th", {}, q))));
  const body = clear($("dataTable").tBodies[0]);
  for (const kind of kinds) {
    const [table, source] = kind.split(" ");
    body.append(el("tr", {}, el("th", {}, table === "PTP" ? "Code pairs (PTP), " : "Unit limits (MUE), ", SHEET_SOURCES[source]), ...quarters.map((q) => {
      const t = d.tables.find((x) => x.quarter === q && x.table === table && x.source === source);
      return t.rows === null ? el("td", { class: "gap", "data-table": kind }, el("b", {}, "not loaded"), el("span", { class: "note" }, "a file is missing"))
        : el("td", { "data-table": kind }, el("b", {}, t.rows.toLocaleString("en-US")), el("span", { class: "note" }, t.benchmarked ? "used in the timed run" : "loaded and checked only"));
    })));
  }
  $("dataClaims").textContent = `Claims in the timed run: ${d.claim_lines.toLocaleString("en-US")} lines drawn from CMS synthetic claims (DE-SynPUF carrier samples 1A and 1B), with dates, units and modifiers generated. CMS files are never published with this project.`;
}

async function loadScorecard() {
  const r = await act(() => call("GET", "/scorecard"));
  if (!r) return;
  stopRace();
  const top = Math.max(r.speed.limit_s, ...r.speed.runs.map((x) => x.seconds)) * 1.02, chart = clear($("speed"));
  for (const [i, x] of r.speed.runs.entries()) {
    const over = x.seconds > r.speed.limit_s, fill = el("i", { class: "bar" }), limit = el("i", { class: "limit" });
    fill.style.width = 100 * x.seconds / top + "%"; fill.dataset.full = fill.style.width; limit.style.left = 100 * r.speed.limit_s / top + "%";
    chart.append(el("div", { class: "run" + (over ? " over" : ""), "data-s": x.seconds, "data-top": top, tabindex: "0", role: "button", onclick: () => pickRun(chart.children[i]), title: `${x.name}: ${x.seconds} s (${x.file})` },
      el("div", {}, el("b", {}, x.name), el("div", { class: "note" }, x.machine)),
      el("div", { class: "track" }, fill, limit),
      el("div", { class: "secs" }, el("b", {}, x.seconds.toFixed(x.seconds < 10 ? 2 : 1) + " s"), over ? el("div", { class: "bad" }, `over the ${r.speed.limit_s} s limit`) : "")));
    chart.lastChild.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); pickRun(e.currentTarget); } });
  }
  if (chart.firstChild) pickRun(chart.firstChild);
  drawData(r.data);
  const real = r.speed.runs[0]; $("kpiSpeed").textContent = real ? real.seconds.toFixed(2) + " s" : "not measured";
  $("kpiScore").textContent = `${r.criteria.filter((c) => c.state === "measured").length} of ${r.criteria.length}`;
  const box = clear($("scCards"));
  for (const c of r.criteria) box.append(el("article", { class: "criterion", "data-key": c.key },
    el("div", { class: "weight" }, c.weight + "%"),
    el("div", {}, el("h3", {}, c.name),
      el("p", { class: "headline" + (c.state === "measured" ? "" : " warn") }, c.headline + (c.state === "stale" ? " (stale: made from other cases)" : "")),
      el("details", {}, el("summary", {}, "Evidence"), el("ul", {}, ...c.evidence.map((x) => el("li", {}, x))), el("p", { class: "note" }, "Source: " + c.files.join(", ")))),
    el("p", { class: "open" }, el("b", {}, "Not proven: "), c.not_proven),
    c.tab === "command" ? el("button", { onclick: () => showView("speed") }, "Open") : el("button", { onclick: () => show(c.tab) }, "Open")));
}

function setGauge(s) {
  $("gauge").dataset.s = s; $("gauge").textContent = s.toFixed(s < 10 ? 2 : 1) + " s"; $("gauge").classList.toggle("bad", s > 60);
}
function pickRun(run) {
  if (raceFrame) stopRace();
  document.querySelectorAll("#speed .run").forEach((x) => { x.classList.toggle("on", x === run); x.setAttribute("aria-pressed", x === run); });
  showRun(run);
}
function showRun(run) {
  setGauge(Number(run.dataset.s));
  const s = Number(run.dataset.s);
  $("gaugeText").textContent = `${run.querySelector("b").textContent}: ` + (run.classList.contains("over") ? "over the 60 s limit" : s > 30 ? "under the 60 s limit" : `about ${Math.round(60 / s)} times faster than the 60 s limit`);
}

// the recorded runs again, one recorded second per second: every bar grows with the clock and stops at its own time
let raceFrame = 0;
const RACE_NOTE = "Worst recorded run of each, on one scale. The dashed line is the 60-second limit.";
function stopRace() {
  cancelAnimationFrame(raceFrame); raceFrame = 0; $("race").textContent = "Replay at real speed"; $("raceNote").textContent = RACE_NOTE;
  for (const run of document.querySelectorAll("#speed .run")) paintRun(run, Infinity);
  const on = document.querySelector("#speed .run.on"); if (on) showRun(on);
}
function paintRun(run, now) {
  const s = Number(run.dataset.s), bar = run.querySelector(".bar"), t = Math.min(now, s);
  run.classList.toggle("going", now < s); run.classList.toggle("late", t > 60);
  bar.style.width = now < s ? 100 * t / run.dataset.top + "%" : bar.dataset.full;
  run.querySelector(".secs b").textContent = t.toFixed(s < 10 ? 2 : 1) + " s";
}
$("race").addEventListener("click", () => {
  if (raceFrame) return stopRace();
  const start = performance.now(), runs = [...document.querySelectorAll("#speed .run")];
  $("race").textContent = "Stop"; $("raceNote").textContent = "Playing back the recorded times, second for second. Nothing is being measured now.";
  $("gaugeText").textContent = "on the clock, all four recorded runs side by side";
  const tick = () => {
    const now = (performance.now() - start) / 1000;
    for (const run of runs) paintRun(run, now);
    setGauge(Math.min(now, Math.max(...runs.map((run) => Number(run.dataset.s)))));
    if (runs.some((run) => run.classList.contains("going"))) raceFrame = requestAnimationFrame(tick); else stopRace();
  };
  tick();
});

// the claim map: dates across, units up, every held quarter plus the next one, which nobody holds yet
const DAY = 864e5, iso = (t) => new Date(t).toISOString().slice(0, 10);
const quarterStart = (q) => Date.UTC(Number(q.slice(0, 4)), 3 * (Number(q[5]) - 1), 1);
const nextQuarter = (q) => q[5] === "4" ? `${Number(q.slice(0, 4)) + 1}Q1` : q.slice(0, 5) + (Number(q[5]) + 1);
const ROWS = 6;                                          // units shown on the map; the number box goes higher
$("dayMap").dataset.rows = ROWS;
const tryLine = (dos, units) => ({ claim_id: "day", line_id: dos, beneficiary: `day${dos}u${units}`, provider: "p1", dos, source: "practitioner", code: dayCode(), modifiers: "", units: String(units) });
const dayCode = () => $("dayCode").value.trim().toUpperCase(), codeReady = () => /^[A-Z\d]\d{3}[A-Z\d]$/.test(dayCode());
const SAMPLE_CODES = ["Z4001", "Z4002", "Z4003", "Z4004", "Z4005", "Z4006", "Z4007"];   // the made-up practitioner limits
$("dayCodes").append(...SAMPLE_CODES.map((c) => el("option", { value: c })));
let waitingQuarters = [];                                  // [{folder, quarters}] in the incoming area
const askWaiting = async () => (await act(() => call("GET", "/incoming")))?.folders || [];
const folderWith = (q) => waitingQuarters.find((f) => f.quarters.includes(q));
let drawTurn = 0, dayTimer = null, dayTurn = 0, dayList = [];
async function loadDay() {
  const r = await act(() => call("GET", "/releases"));
  if (!r || !r.held.length) { $("day").hidden = true; return; }
  if (!r.synthetic) clear($("dayCodes"));                  // real tables: start from the code of the latest line, or let one be typed
  if (!$("dayCode").value) $("dayCode").value = r.synthetic ? "Z4005" : ((await act(() => call("GET", "/lines?limit=1")))?.lines[0]?.code || "");
  const held = [...new Set(r.held.map((x) => x.quarter))].sort();
  waitingQuarters = await askWaiting();
  dayList = [];                                            // every quarter from the first held to one past the last, gaps included
  for (let q = held[0]; q <= nextQuarter(held[held.length - 1]); q = nextQuarter(q)) dayList.push({ q, held: held.includes(q) });
  const first = quarterStart(held[0]), last = quarterStart(nextQuarter(dayList[dayList.length - 1].q)) - DAY, pick = $("dayPick");
  const fresh = pick.dataset.start !== iso(first) || pick.max !== String((last - first) / DAY);
  pick.max = (last - first) / DAY; pick.dataset.start = iso(first);
  if (fresh) pick.value = Math.round((quarterStart(held[held.length - 1]) - first) / DAY) + 45;
  $("day").hidden = false;
  drawQuarters(); dayChanged();
}
async function drawQuarters() {
  const ups = Array.from({ length: ROWS }, (_, i) => i + 1), turn = ++drawTurn, code = dayCode();
  if (!codeReady()) return;
  const r = await act(() => call("POST", "/challenge", { lines: dayList.flatMap((x) => ups.map((u) => tryLine(midQuarter(x.q), u))) }));
  if (!r || turn !== drawTurn) return;                    // another code was typed meanwhile
  const box = $("dayQuarters"), had = new Map([...box.children].map((b) => [b.dataset.q, b])), days = $("dayPick").max * 1 + 1;
  box.replaceChildren(...dayList.map((x, i) => {
    const says = r.rows.slice(i * ROWS, (i + 1) * ROWS).map((row) => row.fast.disposition), pays = says.findIndex((d) => d !== "PAY");
    const block = had.get(x.q) || el("div", { class: "quarter", "data-q": x.q }, ...ups.map(() => el("i", {})), el("b", {}, x.q), el("span", {}));
    block.classList.toggle("empty", !x.held); block.dataset.code = code; block.dataset.pays = pays < 0 ? ROWS : pays;
    ups.forEach((u) => { block.children[ROWS - u].className = "cell " + says[u - 1] + (says[u - 1] === "DENY" && says[u - 2] !== "DENY" ? " edge" : ""); });    // top row first; an older block changes colour in place
    block.lastChild.textContent = !x.held ? (folderWith(x.q) ? "not loaded yet" : "no table yet") : pays < 0 ? `${ROWS} and more pay` : pays ? `up to ${pays} pay` : "none pays";
    block.style.flexGrow = (quarterStart(nextQuarter(x.q)) - quarterStart(x.q)) / DAY;
    return block;
  }));
  const months = clear($("dayMonths")), from = Date.parse($("dayPick").dataset.start);
  for (let t = from; t < from + days * DAY;) {
    const d = new Date(t), next = Date.UTC(d.getUTCFullYear(), d.getUTCMonth() + 1, 1), m = el("span", {}, d.toLocaleDateString("en-US", { timeZone: "UTC", month: "short" }));
    m.style.flexGrow = (next - t) / DAY; months.append(m); t = next;
  }
  clear($("dayUnitsAxis")).append(...ups.map((u) => el("span", {}, ROWS + 1 - u === ROWS ? `${ROWS} units` : ROWS + 1 - u)));
  markQuarter();
}
const quarterOf = (d) => `${d.slice(0, 4)}Q${Math.ceil(Number(d.slice(5, 7)) / 3)}`;
const pickedDay = () => iso(Date.parse($("dayPick").dataset.start) + $("dayPick").value * DAY);
const claimAt = () => ($("dayPick").value * 1 + .5) / ($("dayPick").max * 1 + 1);
function markQuarter() {
  const q = quarterOf(pickedDay());
  document.querySelectorAll("#dayQuarters .quarter").forEach((b) => b.classList.toggle("on", b.dataset.q === q));
  const units = Math.min(ROWS, Math.max(1, $("dayUnits").value || 1)), slip = $("dayClaim"), at = claimAt();
  slip.textContent = `${$("dayUnits").value} \u00d7 ${dayCode()}`;
  slip.style.left = 100 * at + "%"; slip.style.bottom = 100 * (units - .5) / ROWS + "%"; slip.style.setProperty("--at", at);   // the slip stays inside; its pin marks the date
}
function dayChanged() {
  const d = pickedDay();
  $("dayText").textContent = `${d.slice(5, 7)}/${d.slice(8)}/${d.slice(0, 4)}`;
  $("dayPick").setAttribute("aria-valuetext", d); markQuarter();
  clearTimeout(dayTimer); dayTurn++;   // an answer on its way is for another date: drop it, and take the old one down now
  delete $("dayResult").dataset.key; $("dayCode").classList.toggle("odd", !codeReady());
  if (!codeReady()) { clear($("dayResult")).append(el("div", { class: "note" }, "A code has five characters, like Z4005.")); return; }
  clear($("dayResult")).append(el("span", { class: "wait" }, "\u2026"));
  dayTimer = setTimeout(async () => {
    const turn = ++dayTurn, units = $("dayUnits").value, r = await act(() => call("POST", "/challenge", { lines: [tryLine(d, units)] }));
    if (!r || turn !== dayTurn) return;
    $("kpiClaim").textContent = r.rows[0].fast.reason_code === "NO_QUARTER" ? "NO TABLE" : r.rows[0].fast.disposition;
    $("kpiClaimText").textContent = `${$("dayUnits").value} × ${dayCode()} on ${$("dayText").textContent}`;
    const { fast, agree } = r.rows[0], e = fast.edits[0], out = clear($("dayResult")), q = quarterOf(d), folder = folderWith(q);
    if (fast.reason_code === "NO_QUARTER" && agree) {     // say it in words: the engine's own name is NOT_EVALUABLE
      out.append(el("span", { class: "outcome NOT_EVALUABLE" }, "NO TABLE"), el("div", {}, `${q} is not loaded, so there is no decision; no other quarter is used instead.`),
        folder ? el("button", { onclick: () => { chosenFolder = folder.folder; show("releases"); } }, `Load ${q} while claims run`) : el("div", { class: "note" }, `No ${q} table is waiting to be loaded.`));
      out.dataset.key = `${d} ${units}`;
      return;
    }
    out.append(outcome(fast.disposition), el("div", {}, e ? el("span", {}, el("code", {}, e.rule_id), `, ${version(e)}`) : "No edit fires on this line."),
      el("div", { class: agree ? "note" : "bad" }, agree ? "Both engines agree" : "The two engines DISAGREE"));
    out.dataset.key = `${d} ${units}`;
  }, 80);
}
$("dayPick").addEventListener("input", dayChanged);
const setUnits = (n) => { $("dayUnits").value = Math.min(99, Math.max(1, n)); dayChanged(); };
$("dayUnits").addEventListener("input", () => { if ($("dayUnits").value) dayChanged(); });
$("dayCode").addEventListener("input", () => { drawQuarters(); dayChanged(); });
$("dayCode").addEventListener("focus", () => $("dayCode").select());
$("unitsLess").addEventListener("click", () => setUnits($("dayUnits").value - 1));
$("unitsMore").addEventListener("click", () => setUnits($("dayUnits").value * 1 + 1));
$("dayPick").addEventListener("keydown", (e) => {          // left and right move the date, up and down the units
  const step = { ArrowUp: 1, ArrowDown: -1 }[e.key];
  if (step) { e.preventDefault(); setUnits($("dayUnits").value * 1 + step); }
});
let grip = [0, 0];                                         // where on the slip it was taken hold of
function placeClaim(e) {
  const area = $("dayMap").getBoundingClientRect(), within = (x, top) => Math.min(top, Math.max(0, Math.floor(x)));
  const day = within((e.clientX - grip[0] - area.left) / area.width * ($("dayPick").max * 1 + 1), $("dayPick").max * 1);
  const units = ROWS - within((e.clientY - grip[1] - area.top) / area.height * ROWS, ROWS - 1);
  if (String(day) === $("dayPick").value && String(units) === $("dayUnits").value) return;
  $("dayPick").value = day; setUnits(units);
}
$("dayMap").addEventListener("pointerdown", (e) => {
  if (e.button) return;
  $("dayMap").setPointerCapture(e.pointerId); $("dayStage").classList.add("held"); grip = [0, 0];
  if (e.target !== $("dayClaim")) return placeClaim(e);
  const area = $("dayMap").getBoundingClientRect(), slip = $("dayClaim").getBoundingClientRect();
  grip = [e.clientX - area.left - claimAt() * area.width, e.clientY - slip.top - slip.height / 2];
});
$("dayMap").addEventListener("pointermove", (e) => { if ($("dayStage").classList.contains("held")) placeClaim(e); });
for (const over of ["pointerup", "pointercancel"]) $("dayMap").addEventListener(over, () => $("dayStage").classList.remove("held"));

// claims ------------------------------------------------------------------------
const FIELDS = ["claim_id", "line_id", "beneficiary", "provider", "dos", "source", "code", "modifiers", "units"];
function parseLines(text) {
  return text.split("\n").map((l) => l.trim()).filter(Boolean).map((l) => {
    const parts = l.split(",").map((p) => p.trim());
    return Object.fromEntries(FIELDS.map((f, i) => [f, parts[i] ?? ""]));
  });
}
const outcome = (d) => el("span", { class: "outcome " + d }, d);
const version = (e) => e.release ? `${e.quarter} release ${e.release}` : `rule version ${e.rule_version}`;
const line = (ben, dos, code, units, mods = "", id = "1") => ["ex", id, ben, "p1", dos, "practitioner", code, mods, units].join(",");
const EXAMPLES = [
  ["Over the unit limit", (b) => [line(b, "2027-02-01", "Z4001", 9)]],
  ["Pair that can't be billed together", (b) => [line(b, "2027-02-01", "Z1001", 1), line(b, "2027-02-01", "Z1002", 1, "", "2")]],
  ["Pair allowed by modifier 59", (b) => [line(b, "2027-02-01", "Z1003", 1), line(b, "2027-02-01", "Z1004", 1, "59", "2")]],
  ["One claim, four service dates", (b) => ["2026-08-15", "2026-11-15", "2027-02-15", "2027-05-15"].map((d, i) => line(b, d, "Z4001", 3, "", i + 1))],
];
for (const [label, make] of EXAMPLES) $("examples").append(el("button", { onclick: () => {
  $("claimText").value = make("ex" + Date.now() % 1e8).join("\n"); drawGrid(); }, class: "chip" }, label));   // a new patient each time, so days never mix
function editCard(e) {
  const main = ["kind", "rule_id", "quarter", "release", "rule_version", "reason", "sequence_id", "version"];
  const rest = Object.entries(e).filter(([k, v]) => !main.includes(k) && v !== null && v !== "");
  return el("div", { class: "card edit" },
    el("div", { class: "row" }, el("span", { class: "tag" }, e.kind), el("code", {}, e.rule_id), el("span", { class: "tag" }, version(e))),
    el("p", {}, e.reason || ""),
    rest.length ? el("details", {}, el("summary", {}, "More about this edit"), ...rest.map(([k, v]) => el("div", { class: "note" }, `${k.replaceAll("_", " ")}: ${v}`))) : "");
}
// The grid and the text are one list of lines: editing either updates the other.
const GRID = [["beneficiary", "text"], ["dos", "date"], ["source", ["practitioner", "outpatient", "dme"]], ["code", "text"], ["modifiers", "text"], ["units", "text"]];
const LABELS = { beneficiary: "Patient", dos: "Date of service", source: "Claim from", code: "Code", modifiers: "Modifiers", units: "Units" };
const writeLines = (lines) => { $("claimText").value = lines.map((l) => FIELDS.map((f) => l[f]).join(",")).join("\n"); };
function drawGrid() {
  const lines = parseLines($("claimText").value), body = clear($("claimGrid").tBodies[0]);
  lines.slice(0, 50).forEach((l, i) => {
    const row = el("tr");
    for (const [f, kind] of GRID) {
      const input = Array.isArray(kind) ? el("select", {}, ...kind.map((k) => el("option", {}, k))) : el("input", { type: kind });
      input.dataset.f = f; input.setAttribute("aria-label", `${f}, line ${i + 1}`); input.value = l[f];
      if (input.value !== l[f]) { input.classList.add("odd"); input.title = `The text says "${l[f]}"`; }   // a bad date or source stays in the text
      input.addEventListener("input", () => { const now = parseLines($("claimText").value); now[i][f] = input.value.trim(); writeLines(now); preview(); });
      row.append(el("td", { "data-l": LABELS[f] }, input));
    }
    row.append(el("td", { class: "verdict", "data-l": "Preview", "aria-live": "polite" }), el("td", {}, el("button", { class: "quiet", "aria-label": `Remove line ${i + 1}`, onclick: () => { const now = parseLines($("claimText").value); now.splice(i, 1); writeLines(now); drawGrid(); } }, "\u00d7")));
    body.append(row);
  });
  preview();
}
// Every change is decided at once by both engines; an answer to an older version of the lines is dropped.
let previewTimer = null, previewTurn = 0;
function preview() {
  const cells = [...document.querySelectorAll("#claimGrid .verdict")], lines = parseLines($("claimText").value), turn = ++previewTurn;
  cells.forEach(clear); clearTimeout(previewTimer);
  if (!me || !lines.length || lines.length > 200) return;                      // both engines take up to 200 lines
  previewTimer = setTimeout(async () => {
    const r = await call("POST", "/challenge", { lines }).catch(() => null);   // a half-typed line is not worth a message
    if (!r || turn !== previewTurn) return;
    cells.forEach((cell, i) => { const d = r.rows[i].fast; cell.append(outcome(d.disposition), ...d.edits.slice(0, 1).map((e) => el("code", { title: e.reason || "" }, e.rule_id))); });
  }, 180);
}
$("claimText").addEventListener("input", drawGrid);
$("addLine").addEventListener("click", () => {
  const lines = parseLines($("claimText").value), last = lines[lines.length - 1];
  lines.push(last ? { ...last, line_id: String((Number(last.line_id) || lines.length) + 1), modifiers: "" }
    : { claim_id: "c1", line_id: "1", beneficiary: "b" + Date.now() % 1e6, provider: "p1", dos: "2027-02-01", source: "practitioner", code: "Z4001", modifiers: "", units: "1" });
  writeLines(lines); drawGrid();
});
drawGrid();
$("sendClaims").addEventListener("click", async () => {
  const lines = parseLines($("claimText").value);
  const key = crypto.randomUUID();
  const r = await act(() => call("POST", "/claims/stream", { lines }, { "Idempotency-Key": key }), "Decided " + lines.length + " line(s)");
  if (r) clear($("decided")).append(...r.results.slice(0, 50).map((x, i) => el("div", { class: "decision" }, outcome(x.disposition),
    el("div", {}, el("b", {}, `${lines[i].code}, ${lines[i].units} unit(s), ${lines[i].dos}`), ...(x.edits.length ? x.edits.map((e) => el("div", {}, e.reason)) : [el("div", { class: "note" }, x.reason || "No edit fired.")])))));
  if (r) { await loadLines(); if (r.results[0]) trace(r.results[0].sequence_id); }
});
async function loadLines() {
  const r = await act(() => call("GET", "/lines?limit=30"));
  if (!r) return;
  if (!$("claimGrid").querySelector(".outcome")) preview();
  const body = clear($("lineTable").tBodies[0]);
  if (!r.lines.length) body.append(el("tr", {}, el("td", { colspan: "7", class: "note" }, "No line has been stored yet. Pick an example above and press Decide.")));
  for (const l of r.lines) {
    const c = l.current || {};
    body.append(pickRow({ "data-seq": l.seq }, () => openTrace(l.seq),
      el("td", {}, l.seq), el("td", {}, l.code), el("td", {}, l.dos), el("td", {}, l.units),
      el("td", {}, outcome(c.disposition || "?")),
      el("td", {}, ...(c.edits || []).map((e) => el("div", {}, el("code", {}, e.rule_id), " " + version(e)))), el("td", {}, c.reason || "")));
  }
}
function kv(obj) {
  const box = el("div", { class: "card" });
  for (const [k, v] of Object.entries(obj)) if (v !== null && v !== "" && v !== undefined) box.append(el("div", {}, el("b", {}, k + ": "), typeof v === "object" ? pretty(v) : v));
  return box;
}
const markLine = (seq) => document.querySelectorAll("#lineTable tr.pick").forEach((row) => row.classList.toggle("on", row.dataset.seq === String(seq)));
const openTrace = async (seq) => { await trace(seq); if (!$("trace").hidden) $("trace").scrollIntoView({ block: "nearest" }); };
$("closeTrace").addEventListener("click", () => { $("trace").hidden = true; markLine(""); });
async function trace(seq) {
  const r = await act(() => call("GET", "/results/" + seq));
  if (!r) return;
  $("trace").hidden = false; markLine(seq); $("traceSeq").textContent = seq; $("getCert").dataset.seq = seq;
  const body = clear($("traceBody"));
  const now = r.current;
  body.append(el("p", {}, "Outcome: ", outcome(now.disposition), now.reason ? " — " + now.reason : "",
    "  Snapshot: ", el("code", {}, now.snapshot_id || "")));
  for (const note of now.notes || []) body.append(el("p", { class: "note" }, note));
  if (!(now.edits || []).length) body.append(el("p", { class: "note" }, "No edit fired on this line."));
  for (const e of now.edits || []) body.append(editCard(e));
  if (r.superseded.length) {
    body.append(el("h3", {}, "Earlier decisions of this line (a later line changed them)"));
    for (const old of r.superseded) body.append(el("div", { class: "card" }, outcome(old.disposition), " under ", el("code", {}, old.snapshot_id || "")));
  }
}

$("getCert").addEventListener("click", async () => {
  const seq = $("getCert").dataset.seq;
  const c = await act(() => call("GET", `/results/${seq}/certificate`));
  if (!c) return;
  const link = el("a", { href: URL.createObjectURL(new Blob([JSON.stringify(c)], { type: "application/json" })), download: `certificate-${seq}.json` });
  document.body.append(link); link.click(); link.remove();
  say(`Certificate ${c.certificate_id.slice(0, 12)} saved. Check it with: python verify.py certificate-${seq}.json`, "good");
});

// rule studio --------------------------------------------------------------------
for (const t of ["Deny Z4001 over 3 units on practitioner claims", "Review Z1001 with modifier 59", "Deny Z4001-Z4009 on outpatient claims from 2027-01-01"])
  $("sayExamples").append(el("button", { class: "chip", onclick: () => { $("sentence").value = t; $("draftBtn").click(); } }, t));
$("sentence").addEventListener("keydown", (e) => { if (e.key === "Enter") $("draftBtn").click(); });
$("draftBtn").addEventListener("click", async () => {
  const r = await act(() => call("POST", "/rules/draft", { text: $("sentence").value }));
  if (!r) return;
  openDraft(r.rule, "", $("sentence").value);
  $("draftHow").textContent = r.how === "llm" ? "Drafted by a model. Read every field." : "Drafted from fixed templates. Read every field.";
  const q = clear($("draftQuestions"));
  for (const t of r.questions) q.append(el("li", {}, t));
  if (r.unused.length) q.append(el("li", {}, "Not understood: " + r.unused.join(", ")));
  for (const t of r.problems) q.append(el("li", { class: "bad" }, t));
});
// The form and the JSON box are one draft: editing either updates the other, and the server says it back in words.
const LISTS = ["codes", "modifiers_any", "modifiers_none", "providers"];
const NUMBERS = ["min_units", "max_units"];
const TEXTS = ["rule_id", "action", "effective_from", "effective_to", "citation", "message"];
const SOURCES = ["practitioner", "outpatient", "dme"];
const draftRule = () => { try { const r = JSON.parse($("draftJson").value || "{}"); return r && typeof r === "object" ? r : null; } catch (_) { return null; } };
function fillForm(rule) {
  for (const f of LISTS) $("f_" + f).value = (Array.isArray(rule[f]) ? rule[f] : []).join(", ");
  for (const f of [...NUMBERS, ...TEXTS]) $("f_" + f).value = rule[f] ?? "";
  for (const s of SOURCES) $("f_src_" + s).checked = (rule.sources || []).includes(s);
}
function readForm() {
  const rule = draftRule() || {};
  const put = (key, value, empty) => { if (empty) delete rule[key]; else rule[key] = value; };
  for (const f of LISTS) { const v = $("f_" + f).value.split(/[\s,]+/).filter(Boolean); put(f, v, !v.length); }
  for (const f of NUMBERS) { const v = $("f_" + f).value.trim(); put(f, /^\d+$/.test(v) ? Number(v) : v, !v); }
  for (const f of TEXTS) { const v = $("f_" + f).value.trim(); put(f, v, !v); }
  const from = SOURCES.filter((s) => $("f_src_" + s).checked); put("sources", from, !from.length);
  $("draftJson").value = pretty(rule);
}
let sayTimer = null, sayTurn = 0;
function sayRule() {
  clearTimeout(sayTimer);
  sayTimer = setTimeout(async () => {
    const turn = ++sayTurn, rule = draftRule();
    let r = { says: null, problems: ["That is not valid JSON."] };
    if (rule) { r = await act(() => call("POST", "/rules/describe", { rule })); if (!r) return; }
    if (turn !== sayTurn) return;                       // a newer edit is already on its way
    $("ruleSays").textContent = r.says || ""; $("ruleProblems").textContent = r.problems.join("; ");
  }, 200);
}
function openDraft(rule, how, from = "") {
  $("draftOut").hidden = false; $("draftOut").dataset.from = from;
  $("draftHow").textContent = how; clear($("draftQuestions"));
  $("draftJson").value = pretty(rule); fillForm(rule); sayRule();
}
$("ruleForm").addEventListener("input", () => { readForm(); sayRule(); });
$("draftJson").addEventListener("input", () => { const r = draftRule(); if (r) fillForm(r); sayRule(); });
$("blankRule").addEventListener("click", () => openDraft({}, "Fill in what the rule should look at. Anything left empty means any."));
$("editRule").addEventListener("click", () => {
  if (!picked || !picked.body) return;
  // A saved version never changes, so the copy on screen is used: a second request could answer after typing began and undo it.
  const body = Object.fromEntries(Object.entries(picked.body)
    .filter(([k, v]) => k !== "drafted_from" && v !== null && v !== "" && !(Array.isArray(v) && !v.length)));
  openDraft(body, `Editing ${picked.id} version ${picked.version}. Saving makes a new version; the old one never changes.`);
  $("draftOut").scrollIntoView();
});
$("saveDraft").addEventListener("click", async () => {
  let rule;
  try { rule = JSON.parse($("draftJson").value); } catch (e) { return say("That is not valid JSON: " + e.message, "error"); }
  const r = await act(() => call("POST", "/rules", { rule, drafted_from: $("draftOut").dataset.from || "" }));
  if (r) { say(`Saved ${r.rule_id} version ${r.version}. Next: run its tests.`, "good"); await loadRules(); openRule(r.rule_id, r.version); }
});
$("loadRules").addEventListener("click", loadRules);
async function loadRules() {
  const r = await act(() => call("GET", "/rules"));
  if (!r) return;
  const body = clear($("ruleTable").tBodies[0]);
  for (const x of r) {
    body.append(pickRow({}, () => openRule(x.rule_id, x.version),
      el("td", {}, x.rule_id), el("td", {}, x.version), el("td", {}, el("span", { class: "tag" }, x.state)),
      el("td", {}, x.author), el("td", {}, x.approver || ""), el("td", {}, x.tested ? "yes" : "no"),
      el("td", {}, x.simulated ? "yes" : "no"), el("td", {}, x.description)));
  }
}
async function openRule(id, version) {
  const mine = picked = { id, version };
  $("editRule").disabled = true;                        // until this rule is on screen
  const h = await act(() => call("GET", "/rules/" + encodeURIComponent(id)));
  if (!h || picked !== mine) return;                    // failed, or another rule was opened meanwhile
  $("ruleDetail").hidden = false; $("rdName").textContent = id; $("rdVer").textContent = version;
  clear($("rdResult"));
  const v = h.versions.find((x) => x.version === version);
  mine.body = v.body;
  const base = `/rules/${encodeURIComponent(id)}/versions/${version}`;
  const steps = clear($("rdSteps"));
  for (const [label, done] of [["Tested on both engines", v.tested], ["Impact simulated", v.simulated],
    ["Cleared by a second person", Boolean(v.approver)], ["Live", v.state === "active"]])
    steps.append(el("li", { class: done ? "done" : "" }, label, el("span", { class: "note" }, done ? " done" : " to do")));
  $("editRule").disabled = !can("author");
  const actions = clear($("rdActions"));
  const next = !v.tested ? "Run generated tests" : !v.simulated ? "Simulate…" : !v.approver ? "Approve" : v.state !== "active" ? "Activate" : "";
  const button = (label, role, fn) => { const b = el("button", { onclick: fn, class: label === next && v.state !== "retired" ? "primary" : "" }, label); b.disabled = !can(role); actions.append(b); };
  button("Check for conflicts", "author", async () => showFindings(await act(() => call("GET", base + "/check"))));
  button("Run generated tests", "author", async () => { const r = await act(() => call("POST", base + "/test", {})); if (r) { await loadRules(); await openRule(id, version); showTests(r); } });
  button("Simulate…", "author", () => { $("simRule").value = id; $("simVer").value = version; show("sim"); });
  button("Approve", "approver", () => change(base + "/approve", "Approved", id, version));
  button("Shadow", "approver", () => change(base + "/shadow", "Now in shadow mode", id, version));
  button("Activate", "approver", () => change(base + "/activate", "Activated", id, version));
  button("Retire", "approver", () => change(base + "/retire", "Retired", id, version));
  button("Roll back to the earlier active version", "approver", () => change(`/rules/${encodeURIComponent(id)}/rollback`, "Rolled back", id, version));
  for (const id of ["diffA", "diffB"]) {
    const sel = clear($(id));
    for (const x of h.versions) sel.append(el("option", { value: x.version }, "v" + x.version + " (" + x.state + ")"));
  }
  $("diffA").value = h.versions.length > 1 ? h.versions[h.versions.length - 2].version : version; $("diffB").value = version;
  clear($("diffOut"));
  const hist = clear($("rdHistory"));
  hist.append(kv({ state: v.state, author: v.author, approver: v.approver, says: v.description, citation: v.citation }), el("details", {}, el("summary", {}, "The saved rule as JSON"), el("pre", {}, pretty(v.body))));
  hist.append(el("h3", {}, "Events"));
  for (const e of h.events) hist.append(el("div", { class: "event", title: e.detail && Object.keys(e.detail).length ? JSON.stringify(e.detail) : "" },
    el("span", { class: "note" }, e.at.slice(0, 16).replace("T", " ")), ` version ${e.version} ${e.event.replaceAll("_", " ")}, ${e.actor}`));
}
$("diffGo").addEventListener("click", async () => {
  if (!picked) return;
  const r = await act(() => call("GET", `/rules/${encodeURIComponent(picked.id)}/diff?a=${$("diffA").value}&b=${$("diffB").value}`));
  if (!r) return;
  const out = clear($("diffOut"));
  out.append(el("p", {}, el("b", {}, `v${r.a.version}: `), r.a.says), el("p", {}, el("b", {}, `v${r.b.version}: `), r.b.says));
  const table = el("table", {}, el("thead", {}, el("tr", {}, el("th", {}, "Field"), el("th", {}, "Version " + r.a.version), el("th", {}, "Version " + r.b.version))));
  const body = el("tbody");
  for (const f of r.fields) body.append(el("tr", { class: f.changed ? "changed" : "same" }, el("td", {}, f.field), el("td", {}, JSON.stringify(f.a)), el("td", {}, JSON.stringify(f.b))));
  table.append(body); out.append(table);
  out.append(el("p", { class: "note" }, r.changed_fields.length ? `${r.changed_fields.length} field(s) differ.` : "The two versions are identical."));
});
async function change(url, msg, id, version) {
  const r = await act(() => call("POST", url, {}), msg);
  await loadRules(); openRule(id, version);
  return r;
}
function showFindings(list) {
  if (!list) return;
  const out = clear($("rdResult")).appendChild(el("div", {}, el("h3", {}, "Conflict check")));
  if (!list.length) out.append(el("p", { class: "ok" }, "No findings."));
  for (const f of list) out.append(el("div", { class: "card" }, el("b", { class: f.severity === "block" ? "bad" : "warn" }, `${f.kind} (${f.severity}) `), f.message,
    f.example ? el("pre", {}, pretty(f.example)) : ""));
}
function showTests(r) {
  if (!r) return;
  const out = clear($("rdResult")).appendChild(el("div", {}, el("h3", {}, "Generated tests")));
  out.append(el("p", { class: r.passed ? "ok" : "bad" }, `${r.passed ? "Passed" : "Failed"}: ${r.tests} tests, ${r.failures.length} failure(s)`));
  for (const f of r.failures) out.append(el("p", { class: "bad" }, f));
  for (const n of r.notes) out.append(el("p", { class: "note" }, n));
  out.append(el("details", {}, el("summary", {}, "Show the test lines"), el("pre", {}, pretty(r.cases))));
}

// simulator -----------------------------------------------------------------------
$("simRecent").addEventListener("click", async () => {
  const r = await act(() => call("GET", "/lines?limit=200"));
  if (r) $("simText").value = r.lines.map((l) => FIELDS.map((f) => l[f]).join(",")).join("\n");
});
$("simRun").addEventListener("click", async () => {
  const lines = parseLines($("simText").value);
  if (!lines.length) return say("Add some lines first.", "error");
  const url = `/rules/${encodeURIComponent($("simRule").value)}/versions/${encodeURIComponent($("simVer").value)}/simulate`;
  const r = await act(() => call("POST", url, { lines }), "Simulated. Nothing went live.");
  if (!r) return;
  const out = clear($("simOut"));
  const head = { lines: r.lines, changed_lines: r.changed_lines, share_changed: r.share_changed,
    cms_edits_identical: r.cms_edits_identical, outcomes_weaker_than_cms: r.outcomes_weaker_than_cms };
  out.append(kv(head));
  const pairs = (title, name, data) => out.append(el("h3", {}, title), Object.keys(data).length ? el("table", {},
    el("thead", {}, el("tr", {}, el("th", {}, name), el("th", {}, "Lines"))),
    el("tbody", {}, ...Object.entries(data).map(([k, n]) => el("tr", {}, el("td", {}, k), el("td", {}, typeof n === "object" ? pretty(n) : n))))) : el("p", { class: "note" }, "none"));
  pairs("Outcome changes", "From and to", r.transitions);
  pairs("Hits by rule", "Rule", r.hits_by_rule);
  out.append(el("details", {}, el("summary", {}, "Example lines"), el("pre", {}, pretty(r.examples))));
});

// releases ------------------------------------------------------------------------
$("loadReleases").addEventListener("click", loadReleases);
async function loadReleases() {
  const r = await act(() => call("GET", "/releases"));
  if (!r) return;
  $("activeSnap").textContent = r.active_snapshot || "none";
  await drawBoard(r);
  $("synthFlag").textContent = r.synthetic ? "(made-up data)" : r.synthetic === false ? "(real CMS data)" : "";
  const body = clear($("relTable").tBodies[0]);
  for (const x of r.releases) body.append(el("tr", {}, el("td", {}, x.quarter), el("td", {}, x.table_type), el("td", {}, x.kind),
    el("td", {}, x.release), el("td", {}, x.rows ?? ""), el("td", {}, (x.content_hash || "").slice(0, 12))));
  const list = clear($("snapRules"));
  for (const x of r.rules_in_snapshot) list.append(el("li", {}, `${x.rule_id} v${x.version} (${x.mode})`));
  if (!r.rules_in_snapshot.length) list.append(el("li", { class: "note" }, "none"));
}
const TABLES = [["ptp", "PRA", "PTP pairs, practitioner"], ["ptp", "OPH", "PTP pairs, outpatient"],
  ["mue", "PRA", "Unit limits, practitioner"], ["mue", "OPH", "Unit limits, outpatient"], ["mue", "DME", "Unit limits, DME"]];
let heldQuarters = [], chosenFolder = null;                // chosenFolder: the one asked for on the overview
async function drawBoard(r) {
  heldQuarters = [...new Set(r.held.map((x) => x.quarter))].sort();
  clear($("quarterBoard").tHead).append(el("tr", {}, el("th", {}, "Table"), ...heldQuarters.map((q) => el("th", {}, q))));
  const body = clear($("quarterBoard").tBodies[0]);
  for (const [kind, table, label] of TABLES) body.append(el("tr", {}, el("td", {}, label), ...heldQuarters.map((q) => {
    const x = r.held.find((h) => h.quarter === q && h.kind === kind && h.table_type === table);
    return x ? el("td", {}, `release ${x.release}`, el("div", { class: "note" }, x.rows.toLocaleString("en-US") + " rows")) : el("td", { class: "warn" }, "not held");
  })));
  const all = await askWaiting(), sel = clear($("incoming")), first = (f) => f.quarters.find((q) => !heldQuarters.includes(q));
  for (const f of all.filter(first).sort((a, b) => first(a) < first(b) ? -1 : 1)) sel.append(el("option", { value: f.folder, "data-quarters": f.quarters.join(",") }, f.folder === f.quarters.join() ? f.folder : `${f.folder} (${f.quarters.join(", ")})`));
  if ([...sel.options].some((o) => o.value === chosenFolder)) sel.value = chosenFolder;
  if (!$("liveOut").firstChild || $("liveOut").firstChild.className === "idle") clear($("liveOut")).append(el("div", { class: "idle" }, trays(heldQuarters, [])));
  const why = !r.synthetic ? "This runs on the made-up tables only." : !can("approver") ? "Loading a quarter needs the approver role."
    : sel.options.length ? "" : all.length ? "Every waiting quarter is in service. Roll back below to see one load again." : "No folder is waiting in the server's incoming area.";
  $("liveNote").textContent = why; $("liveRun").disabled = Boolean(why);
}
// one row per quarter, one column per batch, split by what the engine answered
const trays = (quarters, batches) => el("div", {}, ...quarters.map((q) => el("div", { class: "tray", "data-q": q }, el("b", {}, q),
  el("div", { class: "strip" }, ...batches.map((x) => el("span", { class: "slot" + (x.loading ? " loading" : "") }, ...["DENY", "PAY", "NOT_EVALUABLE"].filter((d) => x.by[q]?.[d]).map((d) => {
    const part = el("i", { class: "fill " + d, "data-d": d }); part.style.flexGrow = x.by[q][d]; return part; })))))));
const midQuarter = (q) => `${q.slice(0, 4)}-${String(3 * Number(q[5]) - 1).padStart(2, "0")}-15`;
$("liveRun").addEventListener("click", async () => {
  const pick = $("incoming").selectedOptions[0], fresh = pick.dataset.quarters.split(",").find((q) => !heldQuarters.includes(q));
  const lastHeld = heldQuarters[heldQuarters.length - 1], quarters = [...heldQuarters, fresh], run = "live" + Date.now() % 1e8;
  const n = { sent: 0, answered: 0, during: 0, slowest: 0 }, ids = new Set(), tally = {}, times = [];
  let phase = "before", batch = 0;
  const claim = (ben, q, units) => ({ claim_id: run, line_id: ben, beneficiary: run + ben, provider: "p1", dos: midQuarter(q), source: "practitioner", code: "Z4001", modifiers: "", units: String(units) });
  const send = async (lines) => {
    const loading = phase === "during", t = performance.now();
    const r = await call("POST", "/claims/stream", { lines });
    n.sent += lines.length; n.answered += r.results.length; n.slowest = Math.max(n.slowest, performance.now() - t);
    const by = {};                                       // this batch, by quarter and outcome
    r.results.forEach((x, i) => { const q = quarters.find((k) => midQuarter(k) === lines[i].dos); (by[q] ||= {})[x.disposition] = (by[q][x.disposition] || 0) + 1; });
    times.push({ ms: performance.now() - t, fresh: r.results[0].snapshot_id !== oldSnap, loading, by });
    if (loading && phase === "during") n.during += 1;
    r.results.forEach((x, i) => {
      ids.add(x.sequence_id);
      const key = lines[i].dos + (x.snapshot_id === oldSnap ? "|old|" : "|new|") + x.disposition;
      tally[key] = (tally[key] || 0) + 1;
    });
    return r.results;
  };
  const many = () => send(Array.from({ length: 40 }, (_, i) => claim(`${batch}-${i}`, quarters[i % quarters.length], 1 + (i >> 2) % 4))).then(() => { batch += 1; draw("Streaming"); });
  const draw = (state) => {
    const fig = (key, label, value, bad) => el("div", { class: "card", "data-n": key, "data-v": Math.round(value) }, el("div", { class: "note" }, label), el("b", { class: bad ? "bad" : "" }, Math.round(value).toLocaleString("en-US")));
    const cell = (q, when) => ["PAY", "DENY", "NOT_EVALUABLE"].filter((d) => tally[`${midQuarter(q)}|${when}|${d}`]).map((d) => el("div", {}, outcome(d), " ", tally[`${midQuarter(q)}|${when}|${d}`]));
    clear($("liveOut")).append(el("p", {}, el("b", {}, state)), el("div", { class: "stats" }, fig("sent", "Lines sent", n.sent), fig("answered", "Lines answered", n.answered),
      fig("lost", "Lost", n.sent - ids.size, n.sent !== ids.size), fig("duplicated", "Duplicated", n.answered - ids.size, n.answered !== ids.size),
      fig("during", "Batches answered while loading", n.during), fig("slowest", "Slowest answer, ms", n.slowest)),
      timeline(), el("details", {}, el("summary", {}, "The same counts as a table"), el("table", {}, el("thead", {}, el("tr", {}, el("th", {}, "Service date in"), el("th", {}, "Before the switch"), el("th", {}, "After the switch"))),
        el("tbody", {}, ...quarters.map((q) => el("tr", {}, el("td", {}, q), el("td", {}, ...cell(q, "old")), el("td", {}, ...cell(q, "new"))))))));
  };
  const timeline = () => {
    const top = Math.max(...times.map((x) => x.ms)), tip = el("p", { class: "note" }, `Each bar is one batch; its height is the time to its answer, up to ${Math.round(top)} ms.`), bars = el("div", { class: "bars" });
    times.forEach((x, i) => {
      const bar = el("i", { class: "bar " + (x.fresh ? "new" : "old") }), slot = el("span", { class: x.loading ? "loading" : "" }, bar);
      bar.style.height = Math.max(3, 100 * x.ms / top) + "%";
      slot.addEventListener("pointerenter", () => { tip.textContent = `Batch ${i + 1}: answered in ${Math.round(x.ms)} ms, decided on the ${x.fresh ? "new" : "old"} tables${x.loading ? ", while the new quarter was loading" : ""}.`; });
      bars.append(slot);
    });
    return el("div", {}, el("h3", {}, "Every batch, by the quarter of its claims"), el("div", { class: "legend" }, el("span", {}, el("i", { class: "key PAY" }), "pays"), el("span", {}, el("i", { class: "key DENY" }), "denied"),
      el("span", {}, el("i", { class: "key NOT_EVALUABLE" }), "no table held yet"), el("span", {}, el("i", { class: "key loading" }), `${fresh} loading`)), trays(quarters, times),
      el("div", { class: "tray" }, el("b", {}, "Answer time"), bars), el("div", { class: "legend" }, el("span", {}, el("i", { class: "key old" }), "old tables"), el("span", {}, el("i", { class: "key new" }), "new tables")), tip);
  };
  const step = (when, d) => el("div", { class: "step" }, el("div", { class: "note" }, when), outcome(d.disposition),
    el("div", {}, d.edits.length ? d.edits.map((e) => `${e.rule_id}, ${e.quarter} release ${e.release}`).join("; ") : d.reason_code === "NO_QUARTER" ? "no table held for this date yet" : "no edit fired"));
  let oldSnap = $("activeSnap").textContent;
  $("liveRun").disabled = true;
  await act(async () => {
    const [oldClaim, newClaim] = await send([claim("old", lastHeld, 3), claim("new", fresh, 3)]);
    for (let i = 0; i < 5; i++) await many();
    let failed = null;
    phase = "during";
    const load = call("POST", "/releases", { folder: pick.value }).catch((e) => { failed = e; }).finally(() => { phase = "after"; });
    while (phase === "during") await many();
    const loaded = await load;
    if (failed) throw failed;
    for (let i = 0; i < 5; i++) await many();
    const again = (id) => call("POST", "/replay", { sequence_id: id, snapshot_id: loaded.active_snapshot });
    const [a, b] = [await again(oldClaim.sequence_id), await again(newClaim.sequence_id)];
    draw(`Finished. ${fresh} went live while claims were running.`);
    $("liveOut").append(el("div", { class: "split" },
      el("div", { class: "story-old" }, el("h3", {}, `A claim dated ${midQuarter(lastHeld)}, 3 units`), step("Before the load", oldClaim), step(`Decided again with ${fresh} loaded`, a.replayed)),
      el("div", { class: "story-new" }, el("h3", {}, `A claim dated ${midQuarter(fresh)}, 3 units`), step("Before the load", newClaim), step(`Decided again with ${fresh} loaded`, b.replayed))));
    return true;
  }, `${fresh} is in service`);
  await loadReleases();
});
$("loadFolder").addEventListener("click", async () => {
  const r = await act(() => call("POST", "/releases", { folder: $("folder").value }));
  if (r) { say("Switched to " + r.active_snapshot, "good"); loadReleases(); }
});
$("rollbackSnap").addEventListener("click", async () => {
  const r = await act(() => call("POST", "/snapshots/rollback", {}));
  if (!r) return;
  say("Rolled back to " + r.active_snapshot, "good"); loadReleases();
  const out = clear($("rollOut")), i = r.impact;
  if (!i) return;
  out.append(el("h3", {}, `Results affected by the bad release ${r.rolled_back_from}`),
    el("p", {}, `${i.results_decided_under_it} result(s) were decided under it; ${i.would_change} would be decided differently now.`),
    el("p", { class: "note" }, i.note));
  for (const c of i.changed) out.append(el("div", { class: "card" }, `line ${c.seq}: `, outcome(c.before), " then ", outcome(c.after)));
});
$("activateSnap").addEventListener("click", async () => {
  const r = await act(() => call("POST", "/snapshots/" + encodeURIComponent($("snapId").value) + "/activate", {}));
  if (r) { say("Active: " + r.active_snapshot, "good"); loadReleases(); }
});

// evidence ------------------------------------------------------------------------
$("loadAudit").addEventListener("click", loadAudit);
async function loadAudit() {
  const r = await act(() => call("GET", "/audit"));
  const state = clear($("auditState"));
  if (!r) { state.append(el("span", { class: "note" }, "The audit log needs the auditor or approver role.")); return; }
  state.append(el("b", { class: r.intact ? "ok" : "bad" }, r.intact ? "Chain intact" : "CHAIN BROKEN at entry " + r.first_bad_seq),
    ` — ${r.total} entries, head ${r.head.slice(0, 12)}. Showing the last ${r.entries.length}.`);
  const body = clear($("auditTable").tBodies[0]);
  for (const e of r.entries.slice().reverse()) body.append(el("tr", {}, el("td", {}, e.seq), el("td", {}, e.at), el("td", {}, e.actor), el("td", {}, e.action), el("td", {}, e.detail)));
}
$("evGo").addEventListener("click", async () => {
  const r = await act(() => call("GET", "/results/" + encodeURIComponent($("evSeq").value)));
  if (!r) return;
  const out = clear($("evOut"));
  for (const v of [r.current, ...r.superseded.slice().reverse()]) {
    out.append(el("div", { class: "card" }, outcome(v.disposition), " snapshot ", el("code", {}, v.snapshot_id || ""),
      ...(v.edits.length ? v.edits.map(editCard) : [el("p", { class: "note" }, "No edit fired on this line.")])));
  }
});

if (token) act(enter).then((r) => { if (!r) signOut(); });

// proof ----------------------------------------------------------------------------
async function loadSnaps() {
  const r = await act(() => call("GET", "/snapshots"));
  if (!r) return;
  for (const id of ["rpSnap", "rdOld", "rdNew", "rrOld", "rrNew"]) {
    const sel = clear($(id));
    for (const s of r.snapshots) sel.append(el("option", { value: s.snapshot_id }, s.snapshot_id + (s.snapshot_id === r.active ? " (active)" : "") + "  " + s.created_at));
    sel.value = (id === "rdOld" || id === "rrOld") && r.snapshots.length > 1 ? r.snapshots[r.snapshots.length - 2].snapshot_id : r.active;
  }
}
const side = (d) => el("div", {}, outcome(d.disposition), d.reason_code ? " " + d.reason_code : "",
  ...d.edits.map((e) => el("div", { class: "note" }, `${e.kind} ${e.rule_id} ${e.quarter}.r${e.release}`)));
$("chRun").addEventListener("click", async () => {
  const lines = parseLines($("chText").value);
  const r = await act(() => call("POST", "/challenge", { lines }));
  if (!r) return;
  clear($("chSummary")).append(el("b", { class: r.disagreements ? "bad" : "ok" }, r.disagreements ? `${r.disagreements} DISAGREEMENT(S)` : `Both engines agree on all ${r.lines} lines`),
    " under snapshot ", el("code", {}, r.snapshot_id), ". ", r.note);
  const body = clear($("chTable").tBodies[0]);
  for (const x of r.rows) body.append(el("tr", {}, el("td", {}, `${x.line.code} units ${x.line.units} ${x.line.modifiers}`.trim()),
    el("td", {}, side(x.fast)), el("td", {}, side(x.reference)), el("td", { class: x.agree ? "ok" : "bad" }, x.agree ? "yes" : "NO")));
});
$("rpRun").addEventListener("click", async () => {
  const r = await act(() => call("POST", "/replay", { sequence_id: Number($("rpSeq").value), snapshot_id: $("rpSnap").value }));
  if (!r) return;
  clear($("rpOut")).append(kv({ line: r.seq, recorded_under: r.recorded.snapshot_id, recorded_outcome: r.recorded.disposition,
    replayed_under: r.snapshot_id, replayed_outcome: r.replayed.disposition, outcome_changed: r.changed ? "YES" : "no" }),
    ...r.replayed.edits.map((e) => kv(e)));
});
$("rdRun").addEventListener("click", async () => {
  const q = new URLSearchParams({ old: $("rdOld").value, new: $("rdNew").value });
  if ($("rdOq").value) q.set("old_quarter", $("rdOq").value);
  if ($("rdNq").value) q.set("new_quarter", $("rdNq").value);
  if ($("rdImpact").checked) q.set("impact", "true");
  const r = await act(() => call("GET", "/radar?" + q));
  if (!r) return;
  const out = clear($("rdOut"));
  out.append(el("p", {}, `${r.changed_tables} of ${r.tables.length} tables differ.`));
  for (const t of r.tables) {
    const card = el("div", { class: "card" }, el("b", {}, `${t.quarter} ${t.table} ${t.kind}: `),
      t.identical ? "identical" : `release ${t.old_release} to ${t.new_release}: ${t.added} added, ${t.removed} removed, ${t.changed} changed` +
        (t.kind === "mue" ? ` (${t.limit_raised} limits raised, ${t.limit_lowered} lowered)` : ` (${t.indicator_changed} indicators changed, ${t.ended_early} ended early)`));
    if (!t.identical) card.append(el("pre", {}, pretty(t.examples)));
    out.append(card);
  }
  if (r.impact_on_recent_lines) out.append(kv({ lines_checked: r.impact_on_recent_lines.lines_checked, would_change: r.impact_on_recent_lines.would_change }),
    el("pre", {}, pretty(r.impact_on_recent_lines.changed)));
});
$("rrRun").addEventListener("click", async () => {
  const body = { original: $("rrOld").value, replacement: $("rrNew").value };
  if ($("rrStored").checked) body.recent = 200; else body.lines = parseLines($("rrText").value);
  const r = await act(() => call("POST", "/replay/releases", body));
  if (!r) return;
  const out = clear($("rrOut"));
  out.append(el("p", {}, el("b", { class: r.engine_disagreements ? "bad" : "ok" },
    r.engine_disagreements ? `${r.engine_disagreements} line(s) where the two engines disagree` : "Both engines agree on every line"),
    ` · ${r.lines} lines (${r.source}): ${r.changed_decisions} decided differently, ${r.same_decision_new_version} decided the same but citing the new release, ${r.unchanged} unchanged.`));
  for (const t of r.tables) out.append(el("div", { class: "note" }, `${t.quarter} ${t.table} ${t.kind}: release ${t.original_release ?? "none"} to ${t.replacement_release ?? "none"}`));
  if (!r.tables.length) out.append(el("div", { class: "note" }, "The two snapshots hold the same table releases."));
  for (const c of r.changed) out.append(el("div", { class: "card" }, el("b", {}, `line ${c.seq}: ${c.line.code} units ${c.line.units} ${c.line.modifiers}`.trim() + "  "),
    outcome(c.before.disposition), " to ", outcome(c.after.disposition), c.engines_agree ? "" : el("b", { class: "bad" }, "  ENGINES DISAGREE"),
    ...c.after.edits.map((e) => el("div", { class: "note" }, `${e.kind} ${e.rule_id} ${e.quarter}.r${e.release}`))));
  if (r.truncated) out.append(el("p", { class: "note" }, "Only the first 200 changed lines are shown."));
});
async function attack(id) {
  const r = await act(() => call("POST", "/demo/attacks/" + id));
  if (!r) return null;
  $("brOut").append(el("div", { class: "card" }, el("b", { class: r.caught ? "ok" : "bad" }, r.caught ? "CAUGHT  " : "NOT CAUGHT  "), r.title, el("br"), r.how,
    el("br"), el("span", { class: "note" }, r.real_store_untouched ? "Your real store was not touched." : "WARNING: the real store changed.")));
  return r;
}
$("brReset").addEventListener("click", async () => { if (await act(() => call("POST", "/demo/reset"), "Demo store rebuilt")) clear($("brOut")); });
async function runAllAttacks() {
  clear($("brOut"));
  const list = await act(() => call("GET", "/demo/attacks"));
  const done = [];
  for (const a of list || []) done.push(await attack(a.id));
  return done;
}
$("brAll").addEventListener("click", runAllAttacks);

// guided demo --------------------------------------------------------------------------
const STEPS = [
  ["Send three lines: one over its unit limit, one pair that cannot be billed together, one clean line.", async () => {
    const lines = parseLines("demo,1,dm1,p,2027-02-01,practitioner,Z4001,,9\ndemo,2,dm2,p,2027-02-01,practitioner,Z1001,,1\ndemo,3,dm2,p,2027-02-01,practitioner,Z1002,,1\ndemo,4,dm3,p,2027-02-01,practitioner,Z4001,,1");
    const r = await call("POST", "/claims/stream", { lines });
    return r.results.map((x) => `line ${x.sequence_id}: ${x.disposition}`).join("; ");
  }],
  ["Open a trace and download its decision certificate, then check it with verify.py.", async () => {
    const seq = (await call("GET", "/lines?limit=3")).lines.map((l) => l.seq).sort((a, b) => a - b)[1];
    await trace(seq); show("claims"); await trace(seq);
    return `Trace of line ${seq} is open on the Claims tab. Click "Download decision certificate", then run: python verify.py certificate-${seq}.json`;
  }],
  ["Challenge: run those lines through both engines.", async () => {
    show("proof"); $("chRun").click();
    return "The Proof tab now shows the fast and reference engines side by side.";
  }],
  ["Draft a rule in plain words and save it.", async () => {
    if (!can("author")) return "Skipped: this step needs the author role. Sign in as a user who has it.";
    const d = await call("POST", "/rules/draft", { text: "Deny Z4001 over 1 units on practitioner claims" });
    d.rule.rule_id = "DEMO-" + Math.floor(Math.random() * 9000 + 1000);
    const r = await call("POST", "/rules", { rule: d.rule, drafted_from: "guided demo" });
    window.demoRule = r;
    return `Saved ${r.rule_id} version ${r.version} as a draft. It is not live.`;
  }],
  ["Run its generated tests, then simulate it on recent lines.", async () => {
    const r = window.demoRule;
    if (!r) return "Skipped: step 4 has not saved a rule."; const base = `/rules/${r.rule_id}/versions/${r.version}`;
    const t = await call("POST", base + "/test", {});
    const lines = (await call("GET", "/lines?limit=50")).lines.map((l) => Object.fromEntries(FIELDS.map((f) => [f, l[f]])));
    const s = await call("POST", base + "/simulate", { lines });
    return `${t.tests} generated tests, passed: ${t.passed}. Simulation: ${s.changed_lines} of ${s.lines} recent lines would change; CMS edits identical: ${s.cms_edits_identical}.`;
  }],
  ["Approval needs a second person: try approving it as yourself.", async () => {
    const r = window.demoRule;
    if (!r) return "Skipped: step 4 has not saved a rule.";
    try { await call("POST", `/rules/${r.rule_id}/versions/${r.version}/approve`, {}); return "Approved (you are not its author, or someone else is signed in)."; }
    catch (e) { return "Refused, as designed: " + e.message; }
  }],
  ["Break it: run every attack on the demo store.", async () => {
    show("proof");
    const done = await runAllAttacks();
    return `${done.filter((x) => x && x.caught).length} of ${done.length} attacks were caught. See the Proof tab.`;
  }],
  ["Reset: the demo store is rebuilt. Your rules and lines from this demo stay in the real store's history.", async () => {
    await call("POST", "/demo/reset"); return "Demo store rebuilt.";
  }],
];
$("dmStart").addEventListener("click", async () => {
  await act(() => call("POST", "/demo/reset"));
  const list = clear($("dmSteps")); clear($("dmOut"));
  STEPS.forEach(([text, run], i) => {
    const note = el("div", { class: "note" });
    const b = el("button", { onclick: async () => { note.textContent = "…"; note.textContent = (await act(run)) ?? "failed: see the message above"; } }, "Do this step");
    list.append(el("li", {}, text, " ", b, note));
  });
  say("Demo ready. Work down the list.", "good");
});

// quick menu: Ctrl K or Cmd K, then a screen, an example or a line number ------------------
const MAC = /Mac|iPhone|iPad/.test(navigator.platform);
$("goKey").textContent = MAC ? "\u2318 K" : "Ctrl K";
let menuItems = [], menuAt = 0;
function drawMenu() {
  const typed = $("menuText").value.trim().toLowerCase(), all = [];
  if (/^[1-9]\d*$/.test(typed)) all.push([`Line ${typed}: why it was decided`, () => { show("claims"); openTrace(typed); }]);
  for (const b of document.querySelectorAll("#tabs button")) all.push([b.textContent, () => show(b.dataset.tab)]);
  for (const b of $("examples").children) all.push(["Try: " + b.textContent, () => { show("claims"); b.click(); }]);
  menuItems = all.filter(([label]) => label.toLowerCase().includes(typed)); menuAt = 0;
  clear($("menuList")).append(...menuItems.map(([label], i) => el("div", { role: "option", id: "menu" + i, onclick: () => runMenu(i) }, label)));
  if (!menuItems.length) $("menuList").append(el("p", { class: "note" }, "Nothing matches."));
  markMenu();
}
function markMenu() {
  [...$("menuList").children].forEach((x, i) => { x.setAttribute("aria-selected", i === menuAt); if (i === menuAt) x.scrollIntoView({ block: "nearest" }); });
  $("menuText").setAttribute("aria-activedescendant", menuItems.length ? "menu" + menuAt : "");
}
const runMenu = (i) => { $("menu").close(); if (menuItems[i]) menuItems[i][1](); };
function openMenu() { if (!me || $("menu").open) return; $("menuText").value = ""; $("menu").showModal(); drawMenu(); }
$("goTo").addEventListener("click", openMenu);
$("menuText").addEventListener("input", drawMenu);
$("menuText").addEventListener("keydown", (e) => {
  const step = { ArrowDown: 1, ArrowUp: -1 }[e.key];
  if (step && menuItems.length) { e.preventDefault(); menuAt = (menuAt + step + menuItems.length) % menuItems.length; markMenu(); }
  if (e.key === "Enter") { e.preventDefault(); runMenu(menuAt); }
});
$("menu").addEventListener("click", (e) => { if (e.target === $("menu")) $("menu").close(); });
addEventListener("keydown", (e) => { if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") { e.preventDefault(); openMenu(); } });
