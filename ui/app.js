"use strict";
// Every value from the server goes in through textContent, never innerHTML.
const $ = (id) => document.getElementById(id);
let token = sessionStorage.getItem("precept-token");
let me = null;
let picked = null;   // {id, version} of the rule shown in the detail pane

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

function say(text, kind = "") { const s = $("status"); s.textContent = text; s.className = kind; }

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

// sign in -----------------------------------------------------------------------
function signOut() {
  token = null; me = null; sessionStorage.removeItem("precept-token");
  $("tabs").hidden = true; $("who").textContent = "";
  document.querySelectorAll(".tab").forEach((t) => (t.hidden = true));
  $("login").hidden = false;
}
async function enter() {
  me = await call("GET", "/auth/me");
  $("login").hidden = true; $("tabs").hidden = false;
  clear($("who")).append(`${me.user} (${me.roles.join(", ")}) `, el("button", { onclick: async () => {
    await act(() => call("POST", "/auth/logout")); signOut(); } }, "Sign out"));
  show("claims"); say("");
}
$("loginForm").addEventListener("submit", async (event) => {
  event.preventDefault();
  const f = new FormData(event.target);
  const r = await act(() => call("POST", "/auth/login", { user: f.get("user"), password: f.get("password") }));
  event.target.reset();
  if (r) { token = r.token; sessionStorage.setItem("precept-token", token); await act(enter); }
});
function show(name) {
  document.querySelectorAll(".tab").forEach((t) => (t.hidden = t.id !== name));
  document.querySelectorAll("#tabs button").forEach((b) => b.classList.toggle("on", b.dataset.tab === name));
  ({ claims: loadLines, rules: loadRules, releases: loadReleases, evidence: loadAudit }[name] || (() => {}))();
}
document.querySelectorAll("#tabs button").forEach((b) => b.addEventListener("click", () => show(b.dataset.tab)));
const can = (role) => me && me.roles.includes(role);

// claims ------------------------------------------------------------------------
const FIELDS = ["claim_id", "line_id", "beneficiary", "provider", "dos", "source", "code", "modifiers", "units"];
function parseLines(text) {
  return text.split("\n").map((l) => l.trim()).filter(Boolean).map((l) => {
    const parts = l.split(",").map((p) => p.trim());
    return Object.fromEntries(FIELDS.map((f, i) => [f, parts[i] ?? ""]));
  });
}
const outcome = (d) => el("span", { class: d }, d);
$("sendClaims").addEventListener("click", async () => {
  const lines = parseLines($("claimText").value);
  const key = crypto.randomUUID();
  const r = await act(() => call("POST", "/claims/stream", { lines }, { "Idempotency-Key": key }), "Decided " + lines.length + " line(s)");
  if (r) { await loadLines(); if (r.results[0]) trace(r.results[0].sequence_id); }
});
async function loadLines() {
  const r = await act(() => call("GET", "/lines?limit=30"));
  if (!r) return;
  const body = clear($("lineTable").tBodies[0]);
  for (const l of r.lines) {
    const c = l.current || {};
    body.append(el("tr", { class: "pick", onclick: () => trace(l.seq) },
      el("td", {}, l.seq), el("td", {}, l.code), el("td", {}, l.dos), el("td", {}, l.units),
      el("td", {}, outcome(c.disposition || "?")), el("td", {}, c.reason || "")));
  }
}
function kv(obj) {
  const box = el("div", { class: "card" });
  for (const [k, v] of Object.entries(obj)) if (v !== null && v !== "" && v !== undefined) box.append(el("div", {}, el("b", {}, k + ": "), typeof v === "object" ? pretty(v) : v));
  return box;
}
async function trace(seq) {
  const r = await act(() => call("GET", "/results/" + seq));
  if (!r) return;
  $("trace").hidden = false; $("traceSeq").textContent = seq;
  const body = clear($("traceBody"));
  const now = r.current;
  body.append(el("p", {}, "Outcome: ", outcome(now.disposition), now.reason ? " — " + now.reason : "",
    "  Snapshot: ", el("code", {}, now.snapshot_id || "")));
  for (const note of now.notes || []) body.append(el("p", { class: "note" }, note));
  if (!(now.edits || []).length) body.append(el("p", { class: "note" }, "No edit fired on this line."));
  for (const e of now.edits || []) body.append(kv(e));
  if (r.superseded.length) {
    body.append(el("h3", {}, "Earlier decisions of this line (a later line changed them)"));
    for (const old of r.superseded) body.append(el("div", { class: "card" }, outcome(old.disposition), " under ", el("code", {}, old.snapshot_id || "")));
  }
}

// rule studio --------------------------------------------------------------------
$("draftBtn").addEventListener("click", async () => {
  const r = await act(() => call("POST", "/rules/draft", { text: $("sentence").value }));
  if (!r) return;
  $("draftOut").hidden = false;
  $("draftHow").textContent = r.how === "llm" ? "Drafted by a model. Read every field." : "Drafted from fixed templates. Read every field.";
  const q = clear($("draftQuestions"));
  for (const t of r.questions) q.append(el("li", {}, t));
  if (r.unused.length) q.append(el("li", {}, "Not understood: " + r.unused.join(", ")));
  for (const t of r.problems) q.append(el("li", { class: "bad" }, t));
  $("draftJson").value = pretty(r.rule);
  $("draftOut").dataset.from = $("sentence").value;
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
    body.append(el("tr", { class: "pick", onclick: () => openRule(x.rule_id, x.version) },
      el("td", {}, x.rule_id), el("td", {}, x.version), el("td", {}, el("span", { class: "tag" }, x.state)),
      el("td", {}, x.author), el("td", {}, x.approver || ""), el("td", {}, x.tested ? "yes" : "no"),
      el("td", {}, x.simulated ? "yes" : "no"), el("td", {}, x.description)));
  }
}
async function openRule(id, version) {
  picked = { id, version };
  const h = await act(() => call("GET", "/rules/" + encodeURIComponent(id)));
  if (!h) return;
  $("ruleDetail").hidden = false; $("rdName").textContent = id; $("rdVer").textContent = version;
  clear($("rdResult"));
  const v = h.versions.find((x) => x.version === version);
  const base = `/rules/${encodeURIComponent(id)}/versions/${version}`;
  const actions = clear($("rdActions"));
  const button = (label, role, fn) => { const b = el("button", { onclick: fn }, label); b.disabled = !can(role); actions.append(b); };
  button("Check for conflicts", "author", async () => showFindings(await act(() => call("GET", base + "/check"))));
  button("Run generated tests", "author", async () => showTests(await act(() => call("POST", base + "/test", {}))));
  button("Simulate…", "author", () => { $("simRule").value = id; $("simVer").value = version; show("sim"); });
  button("Approve", "approver", () => change(base + "/approve", "Approved", id, version));
  button("Shadow", "approver", () => change(base + "/shadow", "Now in shadow mode", id, version));
  button("Activate", "approver", () => change(base + "/activate", "Activated", id, version));
  button("Retire", "approver", () => change(base + "/retire", "Retired", id, version));
  button("Roll back to the earlier active version", "approver", () => change(`/rules/${encodeURIComponent(id)}/rollback`, "Rolled back", id, version));
  const hist = clear($("rdHistory"));
  hist.append(kv({ state: v.state, author: v.author, approver: v.approver, says: v.description, citation: v.citation, body: v.body }));
  hist.append(el("h3", {}, "Events"));
  for (const e of h.events) hist.append(el("div", { class: "card" }, `v${e.version} ${e.at} ${e.actor}: ${e.event}`, e.detail && Object.keys(e.detail).length ? " " + JSON.stringify(e.detail) : ""));
}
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
  out.append(el("h3", {}, "Outcome changes"), el("pre", {}, pretty(r.transitions)));
  out.append(el("h3", {}, "Hits by rule"), el("pre", {}, pretty(r.hits_by_rule)));
  out.append(el("h3", {}, "Examples"), el("pre", {}, pretty(r.examples)));
});

// releases ------------------------------------------------------------------------
$("loadReleases").addEventListener("click", loadReleases);
async function loadReleases() {
  const r = await act(() => call("GET", "/releases"));
  if (!r) return;
  $("activeSnap").textContent = r.active_snapshot || "none";
  $("synthFlag").textContent = r.synthetic ? "(made-up data)" : r.synthetic === false ? "(real CMS data)" : "";
  const body = clear($("relTable").tBodies[0]);
  for (const x of r.releases) body.append(el("tr", {}, el("td", {}, x.quarter), el("td", {}, x.table_type), el("td", {}, x.kind),
    el("td", {}, x.release), el("td", {}, x.rows ?? ""), el("td", {}, (x.content_hash || "").slice(0, 12))));
  const list = clear($("snapRules"));
  for (const x of r.rules_in_snapshot) list.append(el("li", {}, `${x.rule_id} v${x.version} (${x.mode})`));
  if (!r.rules_in_snapshot.length) list.append(el("li", { class: "note" }, "none"));
}
$("loadFolder").addEventListener("click", async () => {
  const r = await act(() => call("POST", "/releases", { folder: $("folder").value }));
  if (r) { say("Switched to " + r.active_snapshot, "good"); loadReleases(); }
});
$("rollbackSnap").addEventListener("click", async () => {
  const r = await act(() => call("POST", "/snapshots/rollback", {}));
  if (r) { say("Rolled back to " + r.active_snapshot, "good"); loadReleases(); }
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
      el("pre", {}, pretty(v.edits))));
  }
});

if (token) act(enter).then((r) => { if (!r) signOut(); });
