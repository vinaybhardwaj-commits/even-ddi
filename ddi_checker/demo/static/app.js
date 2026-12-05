"use strict";
const $ = (id) => document.getElementById(id);
const ROUTES = ["", "oral", "iv", "parenteral", "topical", "inhalation", "rectal"];
const REASONS = {
  no_match: "name not recognised", ambiguous: "the name fits more than one drug", empty: "nothing usable on the line",
  non_drug: "not a drug item", sources_disagree: "the item code and the name point to different drugs", brand_without_ingredients: "brand known, ingredients not listed",
  not_checkable_component: "this part of the combination cannot be checked", no_table_rows: "no interaction data for this drug",
  not_in_every_product: "only some products of this brand name hold it"
};
const SUPP = { local_route: "local use", form_condition_not_met: "form does not apply", insufficient: "insufficient data", same_line: "same product" };
let formulary = [], examples = null, pendingMajors = [], fromExample = false;
function startNew() { fromExample = false; setRows($("rxrows"), []); setRows($("iprows"), []); setRows($("iprow-new"), []); $("exnote").textContent = ""; $("results").innerHTML = ""; $("rxnew").hidden = true; }
function markEx(on) { fromExample = on; $("rxnew").hidden = !on; document.querySelectorAll("#rxrows .row").forEach((r) => r.classList.toggle("fromex", on)); }
function freshIfExample(box) { if (fromExample) { setRows(box, []); markEx(false); } }

function el(tag, cls, text) { const e = document.createElement(tag); if (cls) e.className = cls; if (text !== undefined) e.textContent = text; return e; }

/* ---------- line rows ---------- */
function addRow(box, o) {
  o = o || {};
  const r = el("div", "row"); r.dataset.code = o.code || "";
  const t = el("input", "t"); t.type = "text"; t.value = o.text || ""; t.placeholder = "e.g. Tab Warfarin 5mg"; t.setAttribute("aria-label", "medicine");
  const s = el("select"); s.setAttribute("aria-label", "route");
  ROUTES.forEach((v) => { const op = el("option", "", v || "route: not set"); op.value = v; s.appendChild(op); });
  if (o.route && !ROUTES.includes(o.route)) { const op = el("option", "", o.route); op.value = o.route; s.appendChild(op); }
  s.value = o.route || "";
  const x = el("button", "ghost", "×"); x.title = "remove line"; x.setAttribute("aria-label", "remove line");
  x.onclick = () => { if (box.children.length > 1) r.remove(); else { t.value = ""; r.dataset.code = ""; s.value = ""; } };
  t.addEventListener("input", () => { r.dataset.code = ""; });
  t.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); if (fromExample && box.id === "rxrows") { freshIfExample(box); box.querySelector("input").focus(); return; } const n = addRow(box); r.after(n); n.querySelector("input").focus(); } });
  t.addEventListener("paste", (e) => {
    const txt = (e.clipboardData || window.clipboardData).getData("text");
    if (txt.includes("\n")) { e.preventDefault(); let prev = r, first = true;
      txt.split(/\r?\n/).map((z) => z.trim()).filter(Boolean).forEach((z) => { if (first) { t.value = z; first = false; } else { const n = addRow(box, { text: z }); prev.after(n); prev = n; } }); }
  });
  r.append(t, s, x);
  if (o.code) r.append(el("span", "code", o.code));
  box.appendChild(r); return r;
}
function setRows(box, list) { box.innerHTML = ""; (list.length ? list : [{}]).forEach((o) => addRow(box, o)); }
function readRows(box) {
  const out = [];
  box.querySelectorAll(".row").forEach((r) => {
    const text = r.querySelector("input").value.trim(); if (!text) return;
    const it = { text }; if (r.dataset.code) it.code = r.dataset.code;
    const rt = r.querySelector("select").value; if (rt) it.route = rt;
    out.push(it);
  });
  return out;
}

/* ---------- formulary search ---------- */
function fsearch() {
  const q = $("fsearch").value.trim().toLowerCase(), ul = $("fresults"); ul.innerHTML = "";
  if (q.length < 2) { ul.hidden = true; return; }
  const hits = formulary.filter((f) => f.t.toLowerCase().includes(q)).slice(0, 40);
  hits.forEach((f) => {
    const li = el("li", "", f.t + (f.r ? "  (" + f.r + ")" : "")); li.tabIndex = 0;
    const pick = () => { const rows = $("rxrows"); freshIfExample(rows); const last = rows.lastElementChild;
      if (last && !last.querySelector("input").value.trim()) last.remove();
      addRow(rows, { text: f.t, code: f.c, route: ROUTES.includes(f.r) ? f.r : "" });
      $("fsearch").value = ""; ul.hidden = true; };
    li.onclick = pick; li.onkeydown = (e) => { if (e.key === "Enter") pick(); };
    ul.appendChild(li);
  });
  if (!hits.length) ul.appendChild(el("li", "", "no formulary match"));
  ul.hidden = false;
}

/* ---------- calling the checker ---------- */
function setBlocked(on) { $("blocked").hidden = !on; }
function setNotice(msg) { const n = $("notice"); n.textContent = msg || ""; n.hidden = !msg; }
async function healthOk() {
  try {
    const r = await fetch("/v1/health", { cache: "no-store" }); if (!r.ok) return false;
    const j = await r.json(); return j.status === "ok" && !j.blocked && !j.blocked_reason;
  } catch (e) { return false; }
}
async function pollHealth() { setBlocked(!(await healthOk())); }
async function runCheck(items) {
  const body = { items: items.map((it, n) => Object.assign({ line_id: "L" + n }, it)), options: { include_minor: true } };
  const t0 = performance.now();
  let res;
  try {
    const r = await fetch("/api/check", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    let j = null; try { j = await r.json(); } catch (e) { j = null; }
    res = { status: r.status, json: j };
  } catch (e) { setBlocked(true); return null; }
  if (res.status >= 400 && res.status < 500 && res.json && !res.json.blocked) {
    const m = res.json.error || res.json.message || res.json.detail || "rejected";
    setNotice("request not valid: " + (typeof m === "string" ? m : JSON.stringify(m))); return null;
  }
  setNotice("");
  if (res.status !== 200 || !res.json || res.json.blocked) { setBlocked(true); return null; }
  setBlocked(false);
  const ans = res.json; ans.raw = JSON.parse(JSON.stringify(res.json)); ans._ms = Math.round(performance.now() - t0); ans._items = body.items; return ans;
}

/* ---------- rendering ---------- */
function nameOf(ans, id) { const it = ans._items.find((i) => i.line_id === id); return it ? it.text : id; }
function filterNew(ans, newIds) {
  if (!newIds) return ans;
  const keep = (ids) => ids.some((i) => newIds.includes(i)), c = Object.assign({}, ans);
  c.alerts = ans.alerts.filter((a) => keep([a.line_a, a.line_b]));
  c.information = ans.information.filter((a) => keep([a.line_a, a.line_b]));
  c.duplications = ans.duplications.filter((d) => keep(d.line_ids));
  c.suppressed_pairs = ans.suppressed_pairs.filter((s) => keep([s.line_a, s.line_b]));
  c.ungraded_pairs = (ans.ungraded_pairs || []).filter((s) => keep([s.line_a, s.line_b]));
  return c;
}
function alertBox(a, ans, cls, withReason) {
  const b = el("div", "card " + cls);
  const h = el("h3"); const g = el("span", "g", a.grade); h.append(g, document.createTextNode(": " + a.name_a + " + " + a.name_b));
  b.appendChild(h);
  b.appendChild(el("div", "", "Lines: " + nameOf(ans, a.line_a) + "  /  " + nameOf(ans, a.line_b)));
  if (a.action_text) b.appendChild(el("div", "", "Action: " + a.action_text));
  else if (a.action_missing) b.appendChild(el("div", "", "Action not stated in the table: needs pharmacist review."));
  else b.appendChild(el("div", "quiet", "No specific action text for this pair."));
  if (a.form_note) b.appendChild(el("div", "quiet", a.form_note));
  (a.composition_note || []).forEach((c) => b.appendChild(el("div", "quiet", nameOf(ans, c.line_id) + ": " + c.note + " " + c.urls.join(" "))));
  if (a.condition_evaluated === false) b.appendChild(el("div", "", "Condition not confirmed. " + a.condition_text));
  return b;
}
function renderOne(ans, view, into) {
  const box = el("div");
  const contra = view.alerts.filter((a) => a.grade === "contraindicated"), major = view.alerts.filter((a) => a.grade === "major"),
        mod = view.alerts.filter((a) => a.grade === "moderate");
  const cont = el("button", "primary", "Continue"); cont.disabled = false;
  const ok = el("span", "ok"); ok.hidden = true;
  contra.forEach((a, n) => {
    const b = alertBox(a, ans, "red"); b.insertBefore(el("div", "banner", "CONTRAINDICATED: do not give together"), b.firstChild);
    const ta = el("textarea"); ta.rows = 2; ta.placeholder = "Reason for overriding (required to continue)"; ta.setAttribute("aria-label", "override reason"); ta.dataset.reason = "1";
    ta.addEventListener("input", () => { cont.disabled = !allReasons(box); ok.hidden = true; });
    b.appendChild(ta); box.appendChild(b);
  });
  major.forEach((a) => { const b = alertBox(a, ans, "amber"); b.dataset.major = "1"; box.appendChild(b); });
  mod.forEach((a) => { const b = alertBox(a, ans, "mod"); b.querySelector("h3").prepend(el("span", "quiet", "Notice  ")); box.appendChild(b); });
  view.duplications.forEach((d) => {
    const b = el("div", "card " + (d.level === "warning" ? "amber" : ""));
    b.appendChild(el("h3", "", (d.level === "warning" ? "Duplicate therapy: " : "Note, same ingredient: ") + d.name));
    b.appendChild(el("div", "", d.message + " (" + d.line_ids.map((i) => nameOf(ans, i)).join(" / ") + ")")); box.appendChild(b);
  });
  const nres = (ans.resolved || []).reduce((k, r) => k + ((r.ingredients || []).length || 1), 0), nlines = (ans.resolved || []).length;
  if (!view.alerts.length && !view.duplications.length) box.appendChild(el("div", "quiet", (nlines < 2 && nres < 2) || ans._items.length < 2 ? "Add a second medicine: an interaction needs two" : "No alerts for the lines that could be checked."));
  // could not check: a non-interrupting notice; never a modal, never gates Continue
  const cnc = el("div", "card mod cnc");
  cnc.appendChild(el("h3", "", "Notice: could not check"));
  cnc.appendChild(el("div", "quiet", "No alert does not mean safe. These lines were not checked against anything."));
  let n = 0;
  const cands = (u) => {
    const d = u.detail || u.reason_detail || {};
    const c = u.did_you_mean || u.candidates || d.did_you_mean || d.candidates || (u.reason && u.reason.candidates) || null;
    return Array.isArray(c) ? c.map((x) => (x && typeof x === "object") ? (x.name || x.text || "") : String(x)).filter(Boolean) : [];
  };
  ans.unresolved.forEach((u) => { n++;
    cnc.appendChild(el("div", "", (u.part_of_line ? "Part of a line not checked: " : "Not checked: ") + u.text + "  (" + (REASONS[u.reason] || u.reason) + ")"));
    const c = cands(u); if (c.length) cnc.appendChild(el("div", "quiet", "Did you mean: " + c.join(", ")));
  });
  ans.no_interaction_data.forEach((d) => { n++; cnc.appendChild(el("div", "", "No interaction data: " + d.name + " (" + nameOf(ans, d.line_id) + ")")); });
  if (!n) box.appendChild(el("div", "ok", "Every line was recognised and has interaction data."));
  else { cnc.appendChild(el("div", "quiet", "The prescription can be submitted; this line is recorded as not checked.")); box.appendChild(cnc); }
  // read as (fuzzy) and sources_disagree
  ans.resolved.forEach((r) => {
    (r.ingredients || []).forEach((i) => { if (i.match === "fuzzy") box.appendChild(el("div", "card amber", "Read as: " + i.name + " (from \"" + r.input + "\"). Confirm; this line is not counted as checked.")); });
    (r.spelling_assumed || []).forEach((a) => { box.appendChild(el("div", "card amber", a.note)); });
    if (r.also_close_to) box.appendChild(el("div", "card amber", "\"" + r.input + "\": " + r.also_close_to.note));
    if (r.composition_source) box.appendChild(el("div", "quiet", "\"" + r.input + "\": " + r.composition_source.note + " " + r.composition_source.urls.join(" ")));
    if (r.sources_disagree && r.status !== "unresolved") box.appendChild(el("div", "quiet", "\"" + r.input + "\": the brand and the formulary item list different ingredients; the union of both was checked."));
  });
  // set aside
  view.suppressed_pairs.forEach((s) => box.appendChild(el("div", "quiet", "set aside: " + (SUPP[s.reason] || s.reason) + " (" + nameOf(ans, s.line_a) + " / " + nameOf(ans, s.line_b) + ", would be " + s.grade + ")")));
  (view.ungraded_pairs || []).filter((u) => u.state === "flagged_ungraded").forEach((u) => box.appendChild(el("div", "card mod", u.statement + " (" + nameOf(ans, u.line_a) + " / " + nameOf(ans, u.line_b) + ")")));
  const same = (ans.suppressed && ans.suppressed.same_line) || 0;
  if (same > 0) box.appendChild(el("div", "quiet", same + " pair" + (same === 1 ? "" : "s") + " inside one combination product not alerted (" + SUPP.same_line + ")"));
  // minor behind a toggle
  if (view.information.length) {
    const d = el("details"); d.appendChild(el("summary", "", "show minor (information) (" + view.information.length + ")"));
    view.information.forEach((a) => { const c = el("div", "quiet", "minor: " + a.name_a + " + " + a.name_b + (a.action_text ? ": " + a.action_text : "")); d.appendChild(c); });
    box.appendChild(d);
  }
  // continue
  cont.onclick = () => { ok.textContent = "Reason recorded (demo: nothing is stored). Continuing."; ok.hidden = false; cont.disabled = true; };
  if (contra.length) cont.disabled = true;
  const act = el("div", "actions"); act.append(cont, document.createTextNode(" "), ok);
  box.appendChild(act);
  into.appendChild(box);
  return major;
}
function allReasons(box) { return [...box.querySelectorAll("textarea[data-reason]")].every((t) => t.value.trim().length > 0); }

function showMajors(list, ans) {
  if (!list.length) { $("modal").hidden = true; return; }
  const mb = $("mbody"); mb.innerHTML = "";
  list.forEach((a) => { const b = el("div", "card amber"); b.appendChild(el("h3", "", a.name_a + " + " + a.name_b));
    if (a.action_text) b.appendChild(el("div", "", "Action: " + a.action_text)); mb.appendChild(b); });
  $("modal").hidden = false; $("mack").focus();
}
$("mack").onclick = () => { $("modal").hidden = true; document.querySelectorAll("[data-major]").forEach((b) => { if (!b.querySelector(".ackd")) b.appendChild(el("div", "ok ackd", "Acknowledged")); }); };

function setFooter(ans) {
  $("f-table").textContent = ans.table_version || "-"; $("f-engine").textContent = ans.engine_version || "-";
  $("f-ms").textContent = ans._ms + " ms round trip" + (ans.timing_ms !== undefined ? " (" + ans.timing_ms + " ms in the checker)" : "");
}

/* ---------- v2 preview (off by default; patient fields go only to /api/v2/advise) ---------- */
let v2runs = [];
function patient() {
  const p = {}, num = (id, f) => { const v = $(id).value.trim(); if (v !== "" && isFinite(Number(v))) p[f] = Number(v); };
  num("p-age", "age"); num("p-egfr", "egfr"); num("p-k", "potassium"); num("p-qtc", "qtc_ms");
  if (Number.isInteger(p.age) === false) delete p.age; if (Number.isInteger(p.qtc_ms) === false) delete p.qtc_ms;
  if ($("p-preg").checked) p.pregnant = true; if ($("p-bleed").checked) p.bleeding_risk = true;
  return Object.keys(p).length ? p : null;
}
async function fillAdvice(r) {
  const h = r.holder; h.innerHTML = "";
  if (!$("v2on").checked) return;
  const box = el("div", "v2box"); box.appendChild(el("h3", "", "v2 advice (preview, not validated, advice only)"));
  const body = el("div", "", "Asking the v2 advisor..."); box.appendChild(body); h.appendChild(box);
  const req = { items: r.ans._items.map((i) => Object.assign({}, i)), options: { include_minor: true }, v1_answer: r.ans.raw };
  const pt = patient(); if (pt) req.patient = pt;
  let j = null;
  try {
    const x = await fetch("/api/v2/advise", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(req) });
    if (x.status === 200) j = await x.json();
  } catch (e) { j = null; }
  body.innerHTML = "";
  if (!j || !Array.isArray(j.advice)) { body.className = "v2off"; body.textContent = "v2 preview unavailable. The v1 result above is unchanged."; return; }
  if (!j.advice.length) body.appendChild(el("div", "quiet", "The advisor looks for three things: patient details that change the risk (age, kidney function, potassium, QTc), three or more medicines whose effects add up (bleeding, sedation, QT, serotonin, kidney), and pairs the table has no entry for. It found none of these here."));
  j.advice.forEach((a) => {
    const d = el("div", "v2item"); const t = el("div");
    t.append(el("span", "v2lvl", (a.level || "info") + " "), document.createTextNode("(" + String(a.kind || "").replace(/_/g, " ") + ") " + (a.molecules || []).join(" + ")));
    d.appendChild(t); d.appendChild(el("div", "", a.text || ""));
    const ev = Array.isArray(a.evidence) ? a.evidence : [];
    if (!ev.length) d.appendChild(el("div", "quiet", "Source: no source"));
    ev.forEach((e) => d.appendChild(el("div", "quiet", "Source: " + (e.source || "") + (e.where ? " (" + e.where + ")" : "") + (e.quote ? ': "' + e.quote + '"' : ""))));
    box.appendChild(d); });
  (j.notes || []).forEach((n) => box.appendChild(el("div", "quiet", n)));
  box.appendChild(el("div", "quiet", "Advisor " + (j.advisor_version || "?") + (j.reader ? ", reader " + j.reader : "") + (j.elapsed_ms !== undefined ? ", " + j.elapsed_ms + " ms" : "") + ". Preview only: it never changes or lowers a v1 alert."));
}

async function doRun(runs, newIds, noScroll) {
  $("modal").hidden = true; const res = $("results"); res.innerHTML = ""; let majors = [], last = null, advs = []; v2runs = [];
  for (const r of runs) {
    const ans = await runCheck(r.items); if (!ans) { res.innerHTML = ""; return; }
    if (r.label) res.appendChild(el("div", "runlabel", r.label));
    const view = filterNew(ans, newIds); majors = majors.concat(renderOne(ans, view, res)); last = ans;
    const holder = el("div"); res.appendChild(holder); const vr = { ans, holder }; v2runs.push(vr); advs.push(fillAdvice(vr));
  }
  await Promise.all(advs);
  if (last) setFooter(last);
  showMajors(majors, last);
  if (!noScroll) res.scrollIntoView({ behavior: "smooth" });
}
async function checkRx() { const items = readRows($("rxrows")); if (!items.length) return; await doRun([{ items }]); }
async function checkIp() {
  const nw = readRows($("iprow-new")); if (!nw.length) return;
  await doRun([{ items: nw.concat(readRows($("iprows"))) }], ["L0"]);
}

/* ---------- tabs, examples ---------- */
const V2MAP = { age_years: "p-age", egfr_ml_min: "p-egfr", k_mmol_l: "p-k", qtc_ms: "p-qtc" };
async function loadV2Example(e) {
  tab("rx"); markEx(true);
  setRows($("rxrows"), e.items.map((t) => ({ text: t })));
  markEx(true);
  Object.values(V2MAP).forEach((id) => { $(id).value = ""; });
  Object.keys(V2MAP).forEach((k) => { if (e.context && e.context[k] !== undefined) $(V2MAP[k]).value = e.context[k]; });
  if (Object.keys(e.context || {}).length) $("v2ctx").open = true;
  $("v2on").checked = true;
  $("exnote").textContent = "Version 2 example: " + e.title + ". Expected from v2: " + e.what_v2_should_add;
  await doRun([{ items: readRows($("rxrows")) }], null, true);
  const b = document.querySelector(".v2box"); if (b) b.scrollIntoView({ behavior: "smooth", block: "center" });
}
function tab(name) {
  ["rx", "ip"].forEach((t) => { $("pane-" + t).hidden = t !== name; $("tab-" + t).classList.toggle("on", t === name); });
  $("results").innerHTML = "";
}
function loadExample(e) {
  tab(e.tab);
  $("exnote").textContent = e.id + ". " + e.title + ": " + e.shows;
  markEx(false);
  if (e.tab === "ip") {
    setRows($("iprow-new"), [e.new]); setRows($("iprows"), e.active);
    doRun([{ items: [e.new].concat(e.active) }], ["L0"]);
  } else {
    setRows($("rxrows"), e.variants[0].items); markEx(true);
    doRun(e.variants.map((v) => ({ label: v.label, items: v.items })));
  }
}
async function init() {
  $("tab-rx").onclick = () => tab("rx"); $("tab-ip").onclick = () => tab("ip");
  $("rxnew").onclick = startNew; $("rxnew").hidden = true;
  $("rxadd").onclick = () => { if (fromExample) { freshIfExample($("rxrows")); $("rxrows").querySelector("input").focus(); } else addRow($("rxrows")).querySelector("input").focus(); };
  $("ipadd").onclick = () => addRow($("iprows")).querySelector("input").focus();
  $("rxcheck").onclick = checkRx; $("ipcheck").onclick = checkIp;
  $("rxclear").onclick = () => { markEx(false); setRows($("rxrows"), []); $("results").innerHTML = ""; };
  $("ipclear").onclick = () => { setRows($("iprow-new"), []); setRows($("iprows"), []); $("results").innerHTML = ""; };
  $("fsearch").addEventListener("input", fsearch);
  $("v2on").checked = false; $("v2on").onchange = () => v2runs.forEach(fillAdvice);
  setRows($("rxrows"), []); setRows($("iprow-new"), []); setRows($("iprows"), []);
  try {
    const vr = await fetch("/v1/version"); if (!vr.ok) throw new Error("version");
    const v = await vr.json(); if (v.blocked) throw new Error("blocked");
    $("f-table").textContent = v.table_version; $("f-engine").textContent = v.engine_version; $("f-service").textContent = v.service_version;
  } catch (e) { setBlocked(true); }
  await pollHealth(); setInterval(pollHealth, 15000);
  try { formulary = await (await fetch("/api/formulary")).json(); } catch (e) { formulary = []; }
  try {
    examples = (await (await fetch("/examples.json")).json()).examples;
    examples.forEach((e) => { const b = el("button", "ex"); b.appendChild(el("b", "", e.id + ". " + e.title)); b.appendChild(el("span", "small", e.shows)); b.onclick = () => loadExample(e); $("exlist").appendChild(b); });
  } catch (e) { /* examples are optional */ }
  try {
    (await (await fetch("/v2examples.json")).json()).examples.forEach((e) => { const b = el("button", "ex"); b.appendChild(el("b", "", e.title)); b.onclick = () => loadV2Example(e); $("v2exlist").appendChild(b); });
  } catch (e) { /* optional */ }
}
init();
