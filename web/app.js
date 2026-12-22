// Chartwise web app. No framework and no build step. Everything from a document or a person is inserted as text
// (never as HTML), so a malicious document cannot run code here.

const S = { me: null, patients: [], pid: null, rec: null, tab: "overview", chat: { id: null, items: [] }, busy: false };
const $app = document.getElementById("app");

// ------------------------------------------------------------------------------------------------ helpers
function h(tag, attrs = {}, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k === "class") el.className = v;
    else el.setAttribute(k, v === true ? "" : String(v));
  }
  for (const kid of kids.flat()) if (kid !== null && kid !== undefined && kid !== false) el.append(kid instanceof Node ? kid : String(kid));
  return el;
}
async function api(path, opts = {}) {
  const init = { credentials: "same-origin", headers: { "X-Chartwise": "1" }, ...opts };
  if (opts.json !== undefined) { init.method = init.method || "POST"; init.body = JSON.stringify(opts.json); init.headers["Content-Type"] = "application/json"; }
  const r = await fetch(path, init);
  if (r.status === 401 && path !== "/api/auth/login") { S.me = null; renderLogin(); throw new Error("Signed out"); }
  const body = r.headers.get("content-type")?.includes("json") ? await r.json() : null;
  if (!r.ok) throw new Error(typeof body?.detail === "string" ? body.detail : `Request failed (${r.status})`);
  return body;
}
const fmtDate = (iso) => { if (!iso) return "unknown date"; const d = new Date(iso + "T00:00:00"); return isNaN(d) ? iso : d.toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric" }); };
const age = (dob) => { if (!dob) return ""; const d = new Date(dob), n = new Date(); let a = n.getFullYear() - d.getFullYear(); if (n < new Date(n.getFullYear(), d.getMonth(), d.getDate())) a--; return a; };
const KIND = { fhir_bundle: "pharmacy list (FHIR)", progress_note: "progress note", lab_report: "lab report", discharge_summary: "discharge summary",
  referral_letter: "referral letter", radiology_report: "radiology report", prescription: "prescription" };
const kindName = (k) => KIND[k] || (k || "document").replace(/_/g, " ");
const LAB = { egfr: "eGFR", "hemoglobin a1c": "HbA1c", tsh: "TSH", inr: "INR", alt: "ALT", wbc: "WBC", "ldl cholesterol": "LDL cholesterol" };
const labName = (n) => LAB[n] || n.charAt(0).toUpperCase() + n.slice(1);
const first = (name) => (name || "").split(" ")[0];
function toast(text) { const t = h("div", { class: "toast", role: "status" }, text); document.body.append(t); setTimeout(() => t.remove(), 3200); }

// Nora: an original character (curly bun, round glasses, teal scrubs). Static markup only.
const NORA_SVG = `<svg viewBox="0 0 120 120" aria-hidden="true"><g class="head">
<circle cx="60" cy="24" r="15" fill="#2b1d16"/><circle cx="49" cy="20" r="7" fill="#3a2820"/><circle cx="70" cy="19" r="6" fill="#3a2820"/>
<path d="M22 118c2-24 18-36 38-36s36 12 38 36z" fill="#0f766e"/><path d="M47 83l13 15 13-15" fill="#0b5d57"/>
<path d="M44 88c-3 8-2 17 4 21" fill="none" stroke="#cbd5e1" stroke-width="3" stroke-linecap="round"/><circle cx="48" cy="110" r="4" fill="#94a3b8"/>
<rect x="74" y="96" width="16" height="8" rx="2" fill="#ccfbf1"/><text x="82" y="102.5" font-size="5.2" text-anchor="middle" fill="#134e4a" font-family="Arial" font-weight="700">NORA</text>
<rect x="52" y="68" width="16" height="16" rx="6" fill="#8d5a3b"/>
<ellipse cx="60" cy="52" rx="25" ry="27" fill="#a26a47"/>
<path d="M35 50c0-20 12-29 25-29s25 9 25 29c-5-9-13-14-25-14s-20 5-25 14z" fill="#2b1d16"/>
<circle cx="36" cy="56" r="4" fill="#a26a47"/><circle cx="84" cy="56" r="4" fill="#a26a47"/>
<circle cx="50" cy="54" r="2.9" fill="#1b1b1b"/><circle cx="70" cy="54" r="2.9" fill="#1b1b1b"/>
<g class="lids"><rect x="44" y="49" width="12" height="10" rx="5" fill="#a26a47"/><rect x="64" y="49" width="12" height="10" rx="5" fill="#a26a47"/></g>
<circle cx="50" cy="54" r="8" fill="none" stroke="#0f766e" stroke-width="2.2"/><circle cx="70" cy="54" r="8" fill="none" stroke="#0f766e" stroke-width="2.2"/>
<path d="M58 54h4" stroke="#0f766e" stroke-width="2.2"/>
<path class="mouth" d="M52 67q8 6 16 0" fill="none" stroke="#5b2c1c" stroke-width="2.4" stroke-linecap="round"/>
<circle cx="43" cy="63" r="3" fill="#c97b5a" opacity=".45"/><circle cx="77" cy="63" r="3" fill="#c97b5a" opacity=".45"/></g></svg>`;
function avatar(big = false) { const d = h("div", { class: "avatar" + (big ? " big" : "") }); d.innerHTML = NORA_SVG; return d; }
const LOGO = `<svg viewBox="0 0 32 32" aria-hidden="true"><rect width="32" height="32" rx="7" fill="#1b2a41"/><path d="M5 18h6l2.5-7 4 12 3-9 1.5 4H27" fill="none" stroke="#5eead4" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/></svg>`;

// ------------------------------------------------------------------------------------------------ sign in
const DEMO = [
  ["dr.raman", "Dr. Priya Raman", "Clinician", "Half of the patient panel; can use emergency access"],
  ["dr.ellery", "Dr. Marcus Ellery", "Clinician", "The other half of the panel"],
  ["nurse.okoye", "Nurse Adaeze Okoye", "Nurse", "Six assigned patients; no emergency access or export"],
  ["patient.p001", "Patient portal", "Patient", "Sees only their own record"],
  ["admin", "Records administrator", "Admin", "Audit log and filing queue; no clinical content"],
];
function renderLogin(msg = "") {
  const err = h("p", { class: "error", role: "alert" }, msg);
  const user = h("input", { name: "username", autocomplete: "username", required: true, value: "dr.raman" });
  const pass = h("input", { name: "password", type: "password", autocomplete: "current-password", required: true, value: "chartwise-demo" });
  const form = h("form", { class: "form", onsubmit: async (e) => {
    e.preventDefault(); err.textContent = "";
    try { S.me = await api("/api/auth/login", { json: { username: user.value, password: pass.value } }); await boot(); }
    catch (x) { err.textContent = x.message; }
  } }, h("label", {}, "Username", user), h("label", {}, "Password", pass), err, h("button", { class: "btn primary", type: "submit" }, "Sign in"));
  $app.replaceChildren(h("div", { class: "signin" },
    h("div", {}, avatar(true),
      h("h1", {}, "Meet Nora, your clinical records assistant."),
      h("p", { class: "lede" }, "Chartwise reads prescriptions, lab reports, discharge summaries, referral letters and health-record files, builds one record per patient, and lets you ask questions in plain language."),
      h("ul", { class: "promise" },
        h("li", {}, "Every answer cites the page and passage it came from. If the record doesn't say, Nora says so."),
        h("li", {}, "Medication changes, allergy conflicts, interactions and out-of-date lists are flagged for review."),
        h("li", {}, "Names and identifiers are removed before any AI model sees a question."))),
    h("div", { class: "card" }, h("h2", { style: "margin:0 0 12px;font-size:19px" }, "Sign in"), form,
      h("div", { class: "demo-accounts" }, h("p", { class: "muted", style: "margin:6px 0 0;font-size:13px" }, "Demo accounts (password chartwise-demo):"),
        DEMO.map(([u, name, role, what]) => h("button", { class: "demo", type: "button", onclick: () => { user.value = u; pass.value = "chartwise-demo"; form.requestSubmit(); } },
          h("b", {}, name), h("span", { class: "role" }, role), h("small", {}, what)))),
      h("p", { class: "notice" }, "Synthetic patients only. Every name, number and record in this demo is invented."))));
}

// ------------------------------------------------------------------------------------------------ shell
async function boot() {
  try { S.me = await api("/api/me"); } catch { return renderLogin(); }
  if (S.me.role === "admin") return renderAdmin();
  S.patients = await api("/api/patients");
  S.pid = S.pid && S.patients.some((p) => p.id === S.pid) ? S.pid : S.me.patient_id || S.patients[0]?.id || null;
  renderShell();
  if (S.pid) await openPatient(S.pid);
}
function renderShell() {
  const list = h("ul", { class: "plist", "aria-label": "Patients" });
  const filter = h("input", { type: "search", placeholder: "Filter patients", "aria-label": "Filter patients", oninput: () => fillList(list, filter.value) });
  const side = h("aside", { class: "side" },
    h("div", { class: "brand" }, (() => { const s = h("span"); s.innerHTML = LOGO; return s.firstChild; })(), "Chartwise"),
    h("div", { class: "who" }, "Signed in as ", h("b", {}, S.me.display), ` · ${S.me.role}`),
    S.patients.length > 6 ? h("div", { class: "filter" }, filter) : null, list,
    h("div", { class: "side-foot" },
      S.me.role === "clinician" ? h("button", { class: "btn quiet", onclick: breakGlassDialog }, "Emergency access…") : null,
      ["clinician", "nurse"].includes(S.me.role) ? h("button", { class: "btn quiet", onclick: reviewsDialog }, "Review queue") : null,
      ["clinician", "nurse"].includes(S.me.role) && !S.me.demo ? h("button", { class: "btn quiet", onclick: tokensDialog }, "AI assistants (MCP)") : null,
      h("button", { class: "btn quiet", onclick: async () => { await api("/api/auth/logout", { method: "POST" }); S.me = null; S.chat = { id: null, items: [] }; renderLogin(); } }, "Sign out")));
  fillList(list, "");
  const main = h("main", { id: "main", tabindex: "-1" }, S.patients.length ? h("div", { class: "empty" }, "Loading…") :
    h("div", { class: "empty" }, h("h1", {}, "No patients yet"), h("p", {}, "You aren't assigned to any patients. Ask an administrator, or use emergency access with a reason.")));
  const nora = renderNora();
  const fab = h("button", { class: "btn nora nora-fab", onclick: () => { nora.hidden = false; nora.querySelector("textarea")?.focus(); } }, "Ask Nora");
  nora.hidden = window.matchMedia("(max-width: 1180px)").matches;
  $app.replaceChildren(h("div", { class: "shell" }, side, main, nora), fab);
}
function fillList(list, q) {
  const ql = q.trim().toLowerCase();
  list.replaceChildren(...S.patients.filter((p) => !ql || p.name.toLowerCase().includes(ql) || (p.mrn || "").includes(ql)).map((p) =>
    h("li", {}, h("button", { "aria-current": p.id === S.pid ? "true" : "false", onclick: () => openPatient(p.id) },
      h("span", {}, p.name),
      p.access === "break_glass" ? h("span", { class: "badge glass", title: "Emergency access" }, "emergency") :
        p.major ? h("span", { class: "badge major", title: `${p.major} major alert(s)` }, `${p.alerts} alert${p.alerts > 1 ? "s" : ""}`) :
          p.alerts ? h("span", { class: "badge moderate" }, `${p.alerts} alert${p.alerts > 1 ? "s" : ""}`) : null,
      h("span", { class: "meta" }, `${age(p.dob)} y · ${p.sex || ""} · ${p.documents} docs`)))));
}

// ------------------------------------------------------------------------------------------------ record
async function openPatient(pid) {
  S.pid = pid;
  document.querySelectorAll(".plist button").forEach((b) => b.setAttribute("aria-current", "false"));
  const main = document.getElementById("main");
  main.replaceChildren(h("div", { class: "empty" }, "Opening record…"));
  try { S.rec = await api(`/api/patients/${encodeURIComponent(pid)}`); } catch (e) { main.replaceChildren(h("div", { class: "empty" }, e.message)); return; }
  const idx = S.patients.findIndex((p) => p.id === pid);
  document.querySelectorAll(".plist button")[idx]?.setAttribute("aria-current", "true");
  if (S.chat.pid !== pid) { S.chat = { id: null, items: [], pid }; drawThread(); }
  drawSuggestions();
  renderRecord();
}
function renderRecord() {
  const r = S.rec, p = r.patient, main = document.getElementById("main");
  const access = S.patients.find((x) => x.id === p.id)?.access;
  const tabs = [["overview", "Overview"], ["timeline", "Timeline"], ["documents", `Documents (${r.documents.length})`]];
  const body = h("div");
  const tabBar = h("div", { class: "tabs", role: "tablist" }, tabs.map(([k, label]) => h("button", { role: "tab", "aria-selected": S.tab === k ? "true" : "false", onclick: () => { S.tab = k; renderRecord(); } }, label)));
  main.replaceChildren(h("div", { class: "record" },
    h("div", { class: "phead" },
      h("div", {}, h("h1", {}, p.name), h("div", { class: "facts-line" },
        h("span", {}, h("b", {}, "Born"), `${fmtDate(p.dob)} (${age(p.dob)})`), h("span", {}, h("b", {}, "Sex"), p.sex || "unknown"),
        h("span", {}, h("b", {}, "MRN"), p.mrn || "none"))),
      h("div", { class: "actions" },
        ["clinician", "nurse"].includes(S.me.role) && !S.me.demo ? h("button", { class: "btn", onclick: uploadDialog }, "Add document") : null,
        S.me.role === "clinician" ? h("a", { class: "btn", href: `/api/patients/${encodeURIComponent(p.id)}/fhir`, download: `${p.id}-fhir.json` }, "Export FHIR") : null)),
    access === "break_glass" ? h("div", { class: "glass-banner", role: "note" }, "Emergency access: this record isn't assigned to you. Every view is recorded in the audit log with your reason.") : null,
    tabBar, body));
  if (S.tab === "overview") overview(body); else if (S.tab === "timeline") timelineView(body); else documentsView(body);
}
const srcBtn = (ev, label = "source") => ev ? h("button", { class: "src-link", onclick: () => openDocument(ev.doc_id, ev) }, label) : null;

function overview(body) {
  const r = S.rec;
  if (r.alerts.length) body.append(h("section", { class: "block", "aria-label": "Safety alerts" }, h("h2", {}, "Safety alerts", h("span", { class: "count" }, r.alerts.length)),
    h("div", { class: "alerts" }, r.alerts.map((a) => h("div", { class: `alert ${a.severity}` },
      h("span", { class: "sev" }, `${a.severity.toUpperCase()} · ${a.kind.replace(/_/g, " ")}`), h("span", {}, a.message),
      h("span", { class: "src" }, `Rule: ${a.source} · `, a.evidence.map((e, i) => srcBtn(e, `source ${i + 1}`)).reduce((acc, x, i) => (i ? [...acc, " ", x] : [x]), [])))))));
  if (r.discrepancies.length) body.append(h("section", { class: "block" }, h("h2", {}, "Medication list discrepancies", h("span", { class: "count" }, r.discrepancies.length)),
    h("div", { class: "alerts" }, r.discrepancies.map((d) => h("div", { class: "alert caution" }, h("span", { class: "sev" }, d.kind.replace(/_/g, " ").toUpperCase()), h("span", {}, d.message),
      h("span", { class: "src" }, d.evidence.map((e, i) => srcBtn(e, `source ${i + 1}`)).reduce((acc, x, i) => (i ? [...acc, " ", x] : [x]), [])))))));
  body.append(h("section", { class: "block" }, h("h2", {}, "Current medicines", h("span", { class: "count" }, r.medications.length)),
    r.medications.length ? h("table", { class: "grid" }, h("thead", {}, h("tr", {}, h("th", {}, "Medicine"), h("th", {}, "How it's taken"), h("th", {}, "Since"), h("th", {}, "Prescriber"), h("th", {}, h("span", { class: "sr" }, "Source")))),
      h("tbody", {}, r.medications.map((m) => h("tr", {}, h("td", { class: "drug" }, h("b", {}, m.drug), " ", m.strength || ""),
        h("td", {}, [m.dose, m.route === "oral" ? "by mouth" : m.route, m.frequency].filter(Boolean).join(", ") || "not stated"),
        h("td", { class: "num" }, fmtDate(m.since)), h("td", {}, m.prescriber || h("span", { class: "muted" }, "not stated")),
        h("td", {}, srcBtn(m.evidence[0])))))) : h("p", { class: "muted" }, "No current medicines found.")));
  body.append(h("section", { class: "block" }, h("h2", {}, "Allergies"),
    r.allergies.length ? h("div", { class: "chips" }, r.allergies.map((a) => h("span", { class: "chip allergy" }, a.substance, a.reaction ? ` (${a.reaction})` : "")))
      : h("p", { class: "muted" }, r.no_known_allergies ? "No known drug allergies recorded." : "No allergy information found.")));
  body.append(h("section", { class: "block" }, h("h2", {}, "Problems"),
    h("div", { class: "chips" }, r.conditions.map((c) => h("span", { class: "chip" }, c.name, h("span", { class: "code" }, c.icd10))))));
  const labs = Object.entries(r.labs);
  if (labs.length) body.append(h("section", { class: "block" }, h("h2", {}, "Latest results"),
    h("table", { class: "grid" }, h("thead", {}, h("tr", {}, h("th", {}, "Test"), h("th", {}, "Latest"), h("th", {}, "Date"), h("th", {}, "Range"), h("th", {}, "Trend"))),
      h("tbody", {}, labs.map(([name, l]) => h("tr", {}, h("td", {}, labName(name)), h("td", { class: "num" }, `${l.latest.value} ${l.latest.unit}`, l.latest.flag ? h("span", { class: l.latest.flag === "H" ? "flag-h" : "flag-l" }, ` ${l.latest.flag}`) : null),
        h("td", { class: "num" }, fmtDate(l.latest.date)), h("td", { class: "muted" }, l.range), h("td", {}, sparkCell(name, l))))))));
  if (r.admissions.length) body.append(h("section", { class: "block" }, h("h2", {}, "Admissions"),
    h("ul", {}, r.admissions.map((a) => h("li", {}, `${a.reason}, admitted ${fmtDate(a.admitted)} `, srcBtn({ doc_id: a.doc_id }, "discharge summary"))))));
}
function sparkCell(name, lab) {
  const pts = lab.series || [];
  const word = lab.trend === "up" ? "rising" : lab.trend === "down" ? "falling" : lab.trend === "flat" ? "steady" : "one result";
  if (pts.length < 2) return h("span", { class: "muted" }, word);
  const W = 120, H = 34, pad = 5, vals = pts.map((x) => Number(x.value)), lo = Math.min(...vals), hi = Math.max(...vals);
  const xy = vals.map((v, i) => [pad + (i * (W - 2 * pad)) / (vals.length - 1), hi === lo ? H / 2 : H - pad - ((v - lo) * (H - 2 * pad)) / (hi - lo)]);
  const ns = "http://www.w3.org/2000/svg", svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", `0 0 ${W} ${H}`); svg.setAttribute("class", "spark"); svg.setAttribute("role", "img");
  svg.setAttribute("aria-label", `${name}: ${pts.map((x) => `${x.value} on ${fmtDate(x.date)}`).join(", ")}`);
  const line = document.createElementNS(ns, "polyline");
  line.setAttribute("points", xy.map((p) => p.join(",")).join(" ")); line.setAttribute("fill", "none"); line.setAttribute("stroke", "#1b2a41"); line.setAttribute("stroke-width", "2"); line.setAttribute("stroke-linejoin", "round");
  svg.append(line);
  xy.forEach(([x, y], i) => { const c = document.createElementNS(ns, "circle"); c.setAttribute("cx", x); c.setAttribute("cy", y); c.setAttribute("r", i === xy.length - 1 ? 3.5 : 2.5); c.setAttribute("fill", i === xy.length - 1 ? "#0f766e" : "#1b2a41");
    const t = document.createElementNS(ns, "title"); t.textContent = `${pts[i].value} on ${fmtDate(pts[i].date)}`; c.append(t); svg.append(c); });
  return h("span", { style: "display:flex;gap:8px;align-items:center" }, svg, h("span", { class: "muted", style: "font-size:13px" }, word));
}
async function timelineView(body) {
  body.append(h("p", { class: "muted" }, "Loading timeline…"));
  const ev = await api(`/api/patients/${encodeURIComponent(S.pid)}/timeline`);
  const items = ev.map((e) => {
    let text;
    if (e.type === "document") text = [kindName(e.kind), " ", srcBtn({ doc_id: e.doc_id }, "open")];
    else if (e.type === "admission") text = [`Admitted with ${e.reason} `, srcBtn({ doc_id: e.doc_id }, "source")];
    else text = [`${e.drug} ${e.event}`, e.event === "changed" ? ` from ${e.from} to ${e.strength}` : e.strength ? ` (${e.strength})` : "", " ", srcBtn({ doc_id: e.doc_id }, "source")];
    return h("li", { class: e.type }, h("div", { class: "when" }, fmtDate(e.date)), h("div", {}, text));
  });
  body.replaceChildren(h("section", { class: "block" }, h("h2", {}, "Everything in date order"), h("ol", { class: "timeline" }, items)));
}
function documentsView(body) {
  body.append(h("section", { class: "block" }, h("h2", {}, "Documents"), h("div", { class: "docs" }, S.rec.documents.slice().reverse().map((d) =>
    h("button", { class: "doc-row", onclick: () => openDocument(d.id) }, h("span", { class: "when" }, fmtDate(d.date)), h("span", {}, h("b", {}, kindName(d.kind)), " ", h("span", { class: "muted" }, d.filename)),
      d.ocr_confidence != null ? h("span", { class: "ocr", title: "Read with OCR" }, `OCR ${Math.round(d.ocr_confidence * 100)}%`) : h("span", { class: "ocr" }, d.media))))));
}

// document viewer: the text exactly as read, extracted facts highlighted, the cited passage outlined
async function openDocument(docId, cite = null) {
  let d;
  try { d = await api(`/api/documents/${encodeURIComponent(docId)}`); } catch (e) { return toast(e.message); }
  const dlg = h("dialog", { class: "viewer", "aria-label": `${kindName(d.kind)} ${d.date || ""}` });
  const pages = d.pages.map((p) => {
    const spans = d.facts.filter((f) => f.page === p.number && f.end > f.start).map((f) => ({ s: f.start, e: f.end, cited: false }));
    if (cite && (cite.page ?? 1) === p.number) {
      let s = cite.start, e = cite.end;
      if (!(e > s) || p.text.slice(s, e) !== cite.quote) { const i = p.text.indexOf(cite.quote); if (i >= 0) { s = i; e = i + cite.quote.length; } }
      if (e > s) spans.push({ s, e, cited: true });
    }
    spans.sort((a, b) => a.s - b.s || (b.cited - a.cited));
    const pre = h("pre", { class: "sheet-text" });
    let pos = 0;
    for (const sp of spans) {
      if (sp.s < pos) { if (sp.cited) { /* overlapping citation: mark from current position */ sp.s = pos; } else continue; }
      if (sp.e <= sp.s) continue;
      pre.append(p.text.slice(pos, sp.s));
      pre.append(h("mark", { class: sp.cited ? "cited" : "" }, p.text.slice(sp.s, sp.e)));
      pos = sp.e;
    }
    pre.append(p.text.slice(pos));
    return h("div", {}, d.pages.length > 1 ? h("p", { class: "muted", style: "margin:12px 22px 0" }, `Page ${p.number}`) : null, pre);
  });
  dlg.append(h("header", {}, h("div", {}, h("h2", {}, `${kindName(d.kind)} · ${fmtDate(d.date)}`),
      h("span", { class: "muted", style: "font-size:13px" }, `${d.filename} · ${d.media}`, d.ocr_confidence != null ? ` · OCR confidence ${Math.round(d.ocr_confidence * 100)}%` : "")),
    h("div", { class: "actions" }, h("a", { class: "btn", href: `/api/documents/${encodeURIComponent(docId)}/file`, target: "_blank", rel: "noopener" }, "Original"),
      h("button", { class: "btn", onclick: () => dlg.close(), autofocus: true }, "Close"))),
  ...pages, h("p", { class: "muted", style: "margin:0 22px 18px;font-size:13px" }, "Highlighted: facts Chartwise extracted. Outlined: the passage Nora cited."));
  dlg.addEventListener("close", () => dlg.remove());
  document.body.append(dlg);
  dlg.showModal();
  dlg.querySelector("mark.cited")?.scrollIntoView({ block: "center" });
}

// ------------------------------------------------------------------------------------------------ Nora panel
function renderNora() {
  const box = h("aside", { class: "nora", "aria-label": "Nora, the records assistant" });
  const head = h("div", { class: "nora-head" }, avatar(), h("div", { style: "flex:1" }, h("div", { class: "name" }, "Nora"),
    h("div", { class: "mode", id: "nora-mode" }, S.me.assistant.mode === "offline" ? "Answers from the record (offline mode)" : `Answers from the record · writing help: ${S.me.assistant.mode.split(":")[1]?.split("/").pop() || S.me.assistant.mode}`)),
    h("button", { class: "btn quiet close", onclick: () => { box.hidden = true; }, "aria-label": "Close Nora" }, "Close"));
  const thread = h("div", { class: "thread", id: "thread", "aria-live": "polite" });
  const suggest = h("div", { class: "suggest", id: "suggest" });
  const input = h("textarea", { rows: 1, placeholder: "Ask about this patient…", "aria-label": "Message Nora", maxlength: 2000,
    onkeydown: (e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(input.value); } } });
  const sendBtn = h("button", { class: "btn nora", onclick: () => send(input.value) }, "Ask");
  box.append(head, thread, suggest, h("div", { class: "composer" }, input, sendBtn));
  setTimeout(drawThread);
  return box;
}
function drawThread() {
  const t = document.getElementById("thread");
  if (!t) return;
  const p = S.rec?.patient;
  const intro = h("div", { class: "msg bot intro" }, p ? `Hi, I'm Nora. Ask me anything about ${p.name}'s records: medicines and doses, allergies, results, admissions, or whether the lists agree. I'll show you where every answer comes from.`
    : "Hi, I'm Nora. Pick a patient and ask me about their records.");
  t.replaceChildren(intro, ...S.chat.items.map(renderMsg));
  t.scrollTop = t.scrollHeight;
}
function drawSuggestions() {
  const box = document.getElementById("suggest");
  if (!box || !S.rec) return;
  const r = S.rec, name = first(r.patient.name);
  const med = r.medications.find((m) => (m.history || []).some((x) => x.event === "changed")) || r.medications[0];
  const lab = Object.keys(r.labs)[0];
  const qs = [med && `What is ${name}'s current ${med.drug} dose?`, "Any safety concerns with the current medicines?", "Do the medication lists agree?",
    lab && `What was the most recent ${lab}?`, `Summarise ${name}'s record`].filter(Boolean);
  box.replaceChildren(...qs.slice(0, 4).map((q) => h("button", { onclick: () => send(q) }, q)));
}
function renderMsg(m) {
  if (m.role === "user") return h("div", { class: "msg user" }, m.text);
  if (m.pending) { const d = h("div", { class: "msg bot" }, h("span", { class: "typing", "aria-label": "Nora is thinking" }, h("i"), h("i"), h("i"))); return d; }
  const el = h("div", { class: "msg bot" });
  const parts = m.text.split(/(\[\d+\])/g);
  for (const part of parts) {
    const mm = part.match(/^\[(\d+)\]$/);
    if (mm) { const c = (m.citations || []).find((x) => x.n === Number(mm[1])); el.append(c ? h("button", { class: "cite", title: `${kindName(c.kind)}, ${fmtDate(c.date)}`, onclick: () => openDocument(c.doc_id, c) }, mm[1]) : part); }
    else el.append(part);
  }
  if (m.citations?.length) el.append(h("div", { class: "sources" }, m.citations.map((c) => h("button", { class: "source", onclick: () => openDocument(c.doc_id, c) }, `[${c.n}] ${kindName(c.kind)}, ${fmtDate(c.date)}: “${c.quote.slice(0, 90)}${c.quote.length > 90 ? "…" : ""}”`))));
  if (m.action?.status === "proposed") el.append(h("div", { class: "confirm" }, h("button", { class: "btn nora", onclick: () => send("yes") }, "Yes, go ahead"), h("button", { class: "btn", onclick: () => send("no") }, "No")));
  if (m.action?.status === "done" && m.action.href) el.append(h("div", { class: "confirm" }, h("a", { class: "btn", href: m.action.href, download: "" }, "Download FHIR bundle")));
  if (m.mode) el.append(h("div", { class: "msg-foot" }, m.mode.startsWith("llm")
    ? [m.verified ? h("span", { class: "verified" }, "Checked against sources") : null, h("span", {}, "Worded by a free model; facts from the record")]
    : h("span", { class: "verified" }, "Built only from the cited record")));
  return el;
}
async function send(text) {
  text = (text || "").trim();
  if (!text || S.busy) return;
  const input = document.querySelector(".composer textarea");
  if (input) input.value = "";
  S.busy = true;
  S.chat.items.push({ role: "user", text }, { role: "nora", pending: true });
  drawThread();
  document.querySelector(".nora .avatar")?.classList.add("thinking");
  try {
    const r = await api("/api/chat", { json: { message: text, chat_id: S.chat.id, patient_id: S.chat.id ? null : S.pid } });
    S.chat.id = r.chat_id;
    S.chat.items.pop();
    S.chat.items.push({ role: "nora", text: r.answer, citations: r.citations, mode: r.mode, verified: r.verified, action: r.action });
    if (r.patient_id && r.patient_id !== S.pid && S.patients.some((p) => p.id === r.patient_id)) { S.chat.pid = r.patient_id; openPatient(r.patient_id); }
  } catch (e) {
    S.chat.items.pop();
    S.chat.items.push({ role: "nora", text: `Sorry, that didn't work: ${e.message}` });
  } finally {
    S.busy = false;
    document.querySelector(".nora .avatar")?.classList.remove("thinking");
    drawThread();
  }
}

// ------------------------------------------------------------------------------------------------ dialogs
function modal(title, ...content) {
  const d = h("dialog", { class: "modal" }, h("h2", {}, title), ...content);
  d.addEventListener("close", () => d.remove());
  document.body.append(d);
  d.showModal();
  return d;
}
function uploadDialog() {
  const status = h("p", { class: "error", role: "status" });
  const input = h("input", { type: "file", accept: ".pdf,.docx,.png,.jpg,.jpeg,.tif,.tiff,.txt,.json" });
  const drop = h("div", { class: "drop" }, "Drop a PDF, Word file, scan or photo, text note or FHIR file here, or choose one below.");
  const go = async (file) => {
    if (!file) return;
    status.textContent = "Reading the document…";
    const fd = new FormData(); fd.append("file", file); fd.append("patient_id", S.pid);
    try {
      const r = await fetch("/api/documents", { method: "POST", body: fd, credentials: "same-origin", headers: { "X-Chartwise": "1" } });
      const b = await r.json();
      if (!r.ok) throw new Error(b.detail || "Upload failed");
      d.close();
      toast(b.status === "ready" ? `Added a ${kindName(b.kind)} with ${b.facts} facts.` : b.status === "identity_conflict" ? "The document names a different patient. It's in the review queue." : "Saved for review.");
      S.patients = await api("/api/patients"); await openPatient(S.pid);
    } catch (e) { status.textContent = e.message; }
  };
  drop.addEventListener("dragover", (e) => { e.preventDefault(); drop.classList.add("over"); });
  drop.addEventListener("dragleave", () => drop.classList.remove("over"));
  drop.addEventListener("drop", (e) => { e.preventDefault(); drop.classList.remove("over"); go(e.dataTransfer.files[0]); });
  input.addEventListener("change", () => go(input.files[0]));
  const d = modal(`Add a document to ${S.rec.patient.name}'s record`, drop, h("p", {}, input), status,
    h("p", { class: "muted", style: "font-size:13px" }, "If the document names a different patient, it goes to the review queue instead of this record."),
    h("div", { class: "actions" }, h("button", { class: "btn", onclick: () => d.close() }, "Close")));
}
function breakGlassDialog() {
  const q = h("input", { placeholder: "Full name or MRN", "aria-label": "Full name or MRN" });
  const results = h("div", { class: "docs" });
  const reason = h("textarea", { rows: 3, placeholder: "Why you need this record now (at least 15 characters)", "aria-label": "Reason" });
  const err = h("p", { class: "error", role: "alert" });
  let chosen = null;
  const find = async () => {
    const rows = await api(`/api/directory?q=${encodeURIComponent(q.value)}`);
    results.replaceChildren(...(rows.length ? rows.map((p) => h("button", { class: "doc-row", onclick: () => { chosen = p; results.replaceChildren(h("p", {}, `Selected: ${p.name} (MRN ${p.mrn})`)); } }, h("span", { class: "when" }, p.mrn), h("span", {}, p.name), h("span"))) : [h("p", { class: "muted" }, "No exact match. Enter the full name or MRN.")]));
  };
  const d = modal("Emergency access", h("p", { class: "muted" }, "Open a record you aren't assigned to. Access lasts 4 hours and is recorded with your reason in the audit log."),
    h("div", { class: "form" }, h("div", { style: "display:flex;gap:8px" }, q, h("button", { class: "btn", onclick: find }, "Find")), results, reason, err,
      h("div", { class: "actions" }, h("button", { class: "btn danger", onclick: async () => {
        if (!chosen) { err.textContent = "Find and select the patient first."; return; }
        try { await api(`/api/patients/${encodeURIComponent(chosen.id)}/break-glass`, { json: { reason: reason.value } }); d.close(); S.pid = chosen.id; await boot(); toast("Emergency access granted for 4 hours."); }
        catch (e) { err.textContent = e.message; }
      } }, "Open with emergency access"), h("button", { class: "btn", onclick: () => d.close() }, "Cancel"))));
}
async function reviewsDialog() {
  const rows = await api("/api/reviews");
  const names = Object.fromEntries(S.patients.map((p) => [p.id, p.name]));
  const d = modal("Review queue", rows.length ? h("div", { class: "docs" }, rows.map((r) => h("div", { class: "doc-row", style: "cursor:default" },
    h("span", { class: "when" }, (r.created_at || "").slice(0, 10)),
    h("span", {}, h("b", {}, r.kind.replace(/_/g, " ")), ` · ${names[r.patient_id] || "unfiled"}`, r.detail?.note ? ` · “${r.detail.note}”` : r.detail?.text ? ` · “${r.detail.text}”` : ""),
    h("span", { style: "display:flex;gap:6px" }, r.doc_id ? h("button", { class: "btn", onclick: () => openDocument(r.doc_id) }, "Open") : null,
      h("button", { class: "btn", onclick: async () => { await api(`/api/reviews/${r.id}/resolve`, { method: "POST" }); d.close(); reviewsDialog(); } }, "Resolve")))))
    : h("p", { class: "muted" }, "Nothing to review."), h("div", { class: "actions", style: "margin-top:12px" }, h("button", { class: "btn", onclick: () => d.close() }, "Close")));
}
async function tokensDialog() {
  const list = h("div", { class: "docs" });
  const out = h("div");
  const label = h("input", { placeholder: "e.g. Claude Code on my laptop", "aria-label": "Token label", maxlength: 60 });
  const load = async () => {
    const rows = await api("/api/tokens");
    list.replaceChildren(...rows.map((t) => h("div", { class: "doc-row", style: "cursor:default" }, h("span", { class: "when" }, t.expires_at.slice(0, 10)),
      h("span", {}, t.label, t.revoked ? h("span", { class: "muted" }, " (revoked)") : ""),
      t.revoked ? h("span") : h("button", { class: "btn danger", onclick: async () => { await api(`/api/tokens/${t.id}`, { method: "DELETE" }); load(); } }, "Revoke"))));
  };
  const d = modal("Connect an AI assistant (MCP)",
    h("p", { class: "muted" }, "Create a token for Claude Code, Cursor or VS Code. It can read and ask about your patients only (no uploads, flags or exports), expires in 30 days, and every use is audited."),
    h("div", { class: "form" }, h("div", { style: "display:flex;gap:8px" }, label, h("button", { class: "btn primary", onclick: async () => {
      if (!label.value.trim()) return;
      const t = await api("/api/tokens", { json: { label: label.value.trim(), days: 30 } });
      out.replaceChildren(h("p", {}, "Copy it now; it won't be shown again:"), h("pre", { class: "token" }, t.token),
        h("p", { class: "muted", style: "font-size:13px" }, "Claude Code:"), h("pre", { class: "token" }, `claude mcp add --transport http chartwise ${location.origin}/mcp --header "Authorization: Bearer ${t.token}"`));
      label.value = ""; load();
    } }, "Create"))), out, list, h("div", { class: "actions", style: "margin-top:12px" }, h("button", { class: "btn", onclick: () => d.close() }, "Close")));
  load();
}

// ------------------------------------------------------------------------------------------------ admin
async function renderAdmin() {
  const [audit, reviews] = await Promise.all([api("/api/admin/audit?limit=150"), api("/api/reviews")]);
  $app.replaceChildren(h("div", { class: "record", style: "max-width:1100px" },
    h("div", { class: "phead" }, h("div", {}, h("h1", {}, "Records administration"), h("div", { class: "facts-line" }, `Signed in as ${S.me.display}. Administrators see the audit trail and filing queue, never clinical content.`)),
      h("div", { class: "actions" }, h("button", { class: "btn", onclick: async () => { await api("/api/auth/logout", { method: "POST" }); renderLogin(); } }, "Sign out"))),
    h("section", { class: "block", style: "margin-top:18px" }, h("h2", {}, "Filing queue", h("span", { class: "count" }, reviews.length)),
      reviews.length ? h("table", { class: "grid" }, h("tbody", {}, reviews.map((r) => h("tr", {}, h("td", {}, r.kind.replace(/_/g, " ")), h("td", {}, r.doc_id || ""), h("td", { class: "num" }, (r.created_at || "").slice(0, 16)))))) : h("p", { class: "muted" }, "Empty.")),
    h("section", { class: "block" }, h("h2", {}, "Audit log ", audit.intact ? h("span", { class: "ok-chip" }, "hash chain intact") : h("span", { class: "bad-chip" }, `chain broken at entry ${audit.first_broken}`)),
      h("table", { class: "grid audit" }, h("thead", {}, h("tr", {}, h("th", {}, "#"), h("th", {}, "Time"), h("th", {}, "User"), h("th", {}, "Action"), h("th", {}, "Patient"), h("th", {}, "Hash"))),
        h("tbody", {}, audit.entries.map((e) => h("tr", {}, h("td", { class: "num" }, e.id), h("td", { class: "num" }, e.ts.replace("T", " ").slice(0, 19)), h("td", {}, e.user_id), h("td", {}, e.action), h("td", {}, e.patient_id || ""), h("td", { class: "hash" }, e.hash.slice(0, 12)))))))));
}

boot();
