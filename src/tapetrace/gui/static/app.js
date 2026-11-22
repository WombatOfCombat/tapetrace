// tapetrace app. One page, two modes:
//  - app mode: served by `tapetrace gui` (boards, runs, results over /api)
//  - offline mode: the self-contained file from `tapetrace gui --export-static` (settings, profile/command
//    export, and viewing a results folder; nothing runs).
"use strict";
(function () {
const BOOT = JSON.parse(document.getElementById("boot").textContent);
const OFFLINE = !!BOOT.static;
const $ = id => document.getElementById(id);
const el = (tag, attrs = {}, ...kids) => {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v === undefined || v === null || v === false) continue;
    if (k === "class") e.className = v; else if (k === "text") e.textContent = v;
    else if (k === "style") e.style.cssText = v;   // CSSOM: allowed by the page's CSP
    else if (k.startsWith("on")) e.addEventListener(k.slice(2), v); else e.setAttribute(k, v === true ? "" : v);
  }
  for (const c of kids) if (c !== null && c !== undefined) e.append(c);
  return e;
};
const ascii = s => String(s).replace(/×/g, "x").replace(/[→]/g, "->").replace(/[–—]/g, "-")
  .replace(/·/g, "|").replace(/≥/g, ">=").replace(/≤/g, "<=");
const clone = o => JSON.parse(JSON.stringify(o));
const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);

// ---- state ------------------------------------------------------------------------------------
const S = {
  schema: null, defaults: null, gui: null, values: null,
  board: null,          // summary from the server
  job: null,            // current run view
  results: null,        // {src, report, files, title}
  viewer: null, tab: "board", nEv: 0, nLog: 0, errors: {},
};
const HIDDEN_SECTIONS = new Set(["gui"]);   // app settings, not board settings

// ---- server ------------------------------------------------------------------------------------
async function api(path, opts = {}) {
  const headers = Object.assign({ "X-Tapetrace-Token": BOOT.token }, opts.headers || {});
  const r = await fetch(path, Object.assign({}, opts, { headers, credentials: "same-origin" }));
  let data = null;
  try { data = await r.json(); } catch (e) { data = { error: `HTTP ${r.status}` }; }
  if (!r.ok) { const err = new Error(data.error || `HTTP ${r.status}`); err.data = data; throw err; }
  return data;
}
const post = (path, body, raw) => api(path, { method: "POST", body: raw ? body : JSON.stringify(body || {}),
  headers: raw ? { "Content-Type": "application/octet-stream" } : { "Content-Type": "application/json" } });

// ---- tooltip -----------------------------------------------------------------------------------
const tip = $("tip");
let tipTimer = null, tipFor = null;
function tipContent(t) {
  if (typeof t === "function") t = t();
  tip.replaceChildren();
  if (typeof t === "string") { tip.textContent = t; return; }
  if (t.title) tip.append(el("div", { class: "t", text: t.title }));
  if (t.body) tip.append(el("div", { text: t.body }));
  if (t.meta) tip.append(el("div", { class: "d", text: t.meta }));
}
function showTip(target) {
  const t = target._tip || target.dataset.tip;
  if (!t) return;
  tipContent(t);
  tip.hidden = false;
  target.setAttribute("aria-describedby", "tip");
  const r = target.getBoundingClientRect(), w = tip.offsetWidth, h = tip.offsetHeight;
  let x = Math.min(r.left, innerWidth - w - 8), y = r.bottom + 6;
  if (y + h > innerHeight - 4) y = r.top - h - 6;
  tip.style.left = Math.max(4, x) + "px"; tip.style.top = Math.max(4, y) + "px";
  tipFor = target;
}
function hideTip() {
  clearTimeout(tipTimer);
  if (tipFor) tipFor.removeAttribute("aria-describedby");
  tip.hidden = true; tipFor = null;
}
const tipTarget = e => e.target.closest && e.target.closest("[data-tip], .has-tip");
document.addEventListener("mouseover", e => {
  const t = tipTarget(e);
  if (t === tipFor) return;
  hideTip();
  if (t) tipTimer = setTimeout(() => showTip(t), 300);
});
document.addEventListener("focusin", e => { const t = tipTarget(e); hideTip(); if (t) showTip(t); });
document.addEventListener("focusout", hideTip);
document.addEventListener("keydown", e => { if (e.key === "Escape") hideTip(); });
for (const ev of ["mousedown", "wheel"]) document.addEventListener(ev, hideTip, true);
document.addEventListener("scroll", hideTip, true);
const setTip = (node, t) => { node._tip = t; node.classList.add("has-tip"); return node; };

// ---- buttons -----------------------------------------------------------------------------------
function enable(btn, on, whyNot) {
  btn.setAttribute("aria-disabled", on ? "false" : "true");
  if (!btn._baseTip) btn._baseTip = btn.dataset.tip || "";
  btn.dataset.tip = on || !whyNot ? btn._baseTip : (btn._baseTip ? btn._baseTip + "\n\n" : "") + "Not available: " + whyNot;
}
const usable = btn => btn.getAttribute("aria-disabled") !== "true";
function onPress(btn, fn) { btn.addEventListener("click", e => { if (usable(btn)) fn(e); }); }
function setSwitch(btn, on, label) {
  btn.setAttribute("aria-checked", on ? "true" : "false");
  btn.textContent = (on ? "[x] " : "[ ] ") + label;
}

// ---- schema helpers ------------------------------------------------------------------------------
function resolve(p) {
  if (p.$ref) return S.schema.$defs[p.$ref.split("/").pop()];
  return p;
}
function kindOf(p) {
  if (p.anyOf) {
    const inner = p.anyOf.find(x => x.type !== "null");
    return { nullable: true, ...kindOf(inner), raw: inner };
  }
  if (p.enum) return { kind: "enum", options: p.enum };
  if (p.type === "boolean") return { kind: "bool" };
  if (p.type === "integer" || p.type === "number") return { kind: "num", int: p.type === "integer", min: p.minimum, max: p.maximum };
  if (p.type === "object") return { kind: "map" };
  if (p.type === "array") {
    const it = p.items || {};
    if (it.type === "array") return { kind: "groups" };
    if (it.type === "string") return { kind: "refs" };
    return { kind: "nums" };
  }
  return { kind: "text" };
}
function fieldMeta(sec, key) {
  const p = resolve(S.schema.properties[sec]).properties[key];
  return { p, k: kindOf(p), unit: p.unit || (p.anyOf ? (p.anyOf.find(x => x.unit) || {}).unit || p.unit : "") };
}
function fmt(v) {
  if (v === null || v === undefined) return "auto";
  if (Array.isArray(v)) return v.map(x => Array.isArray(x) ? x.join(", ") : String(x)).join(Array.isArray(v[0]) ? "; " : ", ");
  if (typeof v === "boolean") return v ? "yes" : "no";
  if (typeof v === "object") return Object.entries(v).map(([k, x]) => `${k}=${x}`).join(", ");
  return String(v);
}
function limitsText(k, unit) {
  if (k.kind !== "num") return "";
  const u = unit ? " " + unit : "";
  if (k.min !== undefined && k.max !== undefined) return `range ${k.min} .. ${k.max}${u}`;
  if (k.min !== undefined) return `at least ${k.min}${u}`;
  if (k.max !== undefined) return `at most ${k.max}${u}`;
  return "";
}

// ---- settings form -----------------------------------------------------------------------------
const fields = [];   // {sec, key, row, refresh(), k}
function buildForm() {
  const box = $("sections");
  box.replaceChildren();
  fields.length = 0;
  for (const sec of Object.keys(S.schema.properties)) {
    if (HIDDEN_SECTIONS.has(sec)) continue;
    const def = resolve(S.schema.properties[sec]);
    const secEl = el("div", { class: "section", "data-sec": sec });
    const count = el("span", { class: "n" });
    const head = el("button", { class: "btn bare sechead", "aria-expanded": "true" },
      el("span", { class: "sign", text: "[-]" }), el("span", { text: sec }), count);
    setTip(head, { title: sec, body: def.description || "", meta: "click to fold or unfold" });
    head.addEventListener("click", () => {
      const closed = secEl.classList.toggle("closed");
      head.setAttribute("aria-expanded", closed ? "false" : "true");
      head.querySelector(".sign").textContent = closed ? "[+]" : "[-]";
    });
    const body = el("div", { class: "secbody" });
    secEl.append(head, body);
    secEl._count = count;
    for (const key of Object.keys(def.properties)) body.append(buildField(sec, key));
    box.append(secEl);
  }
  refreshAll();
}

function buildField(sec, key) {
  const { p, k, unit } = fieldMeta(sec, key);
  const row = el("div", { class: "field", "data-key": `${sec}.${key}` });
  const mark = el("span", { class: "mark" });
  const keyEl = el("div", { class: "key" }, el("span", { text: key }), mark);
  const ctl = el("div", { class: "ctl" });
  const msg = el("div", { class: "msg", role: "alert" });
  const sugg = el("div", { class: "sugg" });
  const dflt = S.defaults[sec][key];
  const tipFn = () => ({
    title: `${sec}.${key}`,
    body: ascii(p.description || ""),
    meta: [unit ? `unit: ${unit}` : "", limitsText(k, unit), `default: ${fmt(dflt)}`,
           k.nullable ? "auto = tapetrace picks (see above)" : "",
           k.kind === "refs" ? "references, comma separated (e.g. U1, J2)" : "",
           k.kind === "groups" ? "groups separated by ';', references by ',' (e.g. J1, J2; J3, J4)" : "",
           k.kind === "nums" ? "numbers, comma separated" : "",
           k.kind === "map" ? "net=amps, comma separated (e.g. +5V=1.5, GND=1.5); * and ? match any characters" : ""]
          .filter(Boolean).join("\n"),
  });
  setTip(keyEl, tipFn);
  const get = () => S.values[sec][key];
  const set = v => { S.values[sec][key] = v; delete S.errors[`${sec}.${key}`]; f.refresh(); updateCounts(); updateButtons(); };
  const f = { sec, key, row, k, refresh: null, text: `${sec}.${key} ${p.description || ""}`.toLowerCase() };

  if (k.kind === "bool" && !k.nullable) {
    const b = el("button", { class: "btn chk", role: "switch" });
    setTip(b, tipFn);
    b.addEventListener("click", () => set(!get()));
    ctl.append(b);
    f.refresh = () => setSwitch(b, !!get(), get() ? "yes" : "no");
  } else if (k.kind === "enum" || (k.kind === "bool" && k.nullable)) {
    const opts = k.kind === "enum" ? k.options.slice() : [true, false];
    if (k.nullable) opts.unshift(null);
    const wrap = el("div", { class: "radios", role: "radiogroup", "aria-label": key });
    const btns = opts.map(o => {
      const b = el("button", { class: "btn", role: "radio" });
      setTip(b, tipFn);
      b.addEventListener("click", () => set(o));
      b._o = o; wrap.append(b); return b;
    });
    ctl.append(wrap);
    f.refresh = () => btns.forEach(b => {
      const on = same(b._o, get());
      b.setAttribute("aria-checked", on ? "true" : "false");
      b.textContent = (on ? "(*) " : "( ) ") + fmt(b._o);
    });
  } else {
    const wide = ["refs", "groups", "nums", "text", "map"].includes(k.kind);
    const suggests = ["refs", "groups", "map"].includes(k.kind);
    const inp = el("input", { type: "text", class: wide ? "wide" : "", spellcheck: "false", autocomplete: "off",
                              "aria-label": `${sec}.${key}` });
    setTip(inp, tipFn);
    let autoBtn = null;
    if (k.nullable) {
      autoBtn = el("button", { class: "btn chk", role: "switch" });
      setTip(autoBtn, () => ({ title: "auto", body: "Let tapetrace pick this value. Turn off to set it yourself.",
                               meta: ascii(p.description || "") }));
      autoBtn.addEventListener("click", () => {
        if (get() === null) set(k.kind === "num" ? (k.min !== undefined ? Math.max(k.min, 1) : 1) : []);
        else set(null);
      });
    }
    const parse = () => parseInput(inp.value, k);
    inp.addEventListener("input", () => {
      const r = parse();
      inp.classList.toggle("bad", !!r.error);
      msg.textContent = r.error || "";
      if (!r.error) { S.values[sec][key] = r.value; delete S.errors[`${sec}.${key}`]; markChanged(); updateCounts(); updateButtons(); }
      else { S.errors[`${sec}.${key}`] = r.error; updateButtons(); }
      if (suggests) showSuggestions();
    });
    inp.addEventListener("blur", () => { if (!S.errors[`${sec}.${key}`]) f.refresh(); setTimeout(() => sugg.replaceChildren(), 200); });
    inp.addEventListener("focus", () => { if (suggests) showSuggestions(); });
    const showSuggestions = () => {
      sugg.replaceChildren();
      const isMap = k.kind === "map";
      const refs = (S.board && (isMap ? S.board.nets : S.board.refs)) || [];
      if (!refs.length) return;
      const tokens = inp.value.split(/[;,]/).map(t => t.split("=")[0]);
      const lastRaw = inp.value.split(/[;,]/).pop();
      if (isMap && lastRaw.includes("=")) return;
      const last = tokens[tokens.length - 1].trim().toUpperCase();
      const used = new Set(tokens.map(t => t.trim().toUpperCase()));
      const hits = refs.filter(r => r.toUpperCase().startsWith(last) && !used.has(r.toUpperCase())).slice(0, 10);
      for (const r of hits) {
        const b = el("button", { class: "btn", text: `[${r}]`,
                                 "data-tip": isMap ? `Add net ${r}, then type its current in amps.` : `Add ${r} (a part on the loaded board).` });
        b.addEventListener("mousedown", e => e.preventDefault());
        b.addEventListener("click", () => {
          const head = inp.value.replace(/[^;,]*$/, "");
          inp.value = (head ? head.replace(/\s*$/, "") + " " : "") + r + (isMap ? "=" : "");
          inp.dispatchEvent(new Event("input")); inp.focus();
        });
        sugg.append(b);
      }
    };
    ctl.append(inp);
    if (unit) ctl.append(el("span", { class: "unit", text: unit }));
    if (autoBtn) ctl.append(autoBtn);
    f.refresh = () => {
      const v = get();
      if (autoBtn) setSwitch(autoBtn, v === null, "auto");
      inp.disabled = v === null;
      inp.value = v === null ? "" : fmt(v);
      inp.placeholder = v === null ? "auto" : "";
      inp.classList.remove("bad"); msg.textContent = "";
    };
  }
  const reset = el("button", { class: "btn reset", text: "[reset]" });
  setTip(reset, () => `Back to the default: ${fmt(dflt)}`);
  reset.addEventListener("click", () => set(clone(dflt)));
  ctl.append(reset);
  row.append(keyEl, ctl, sugg, msg);
  const markChanged = () => {
    const ch = !same(get(), dflt);
    row.classList.toggle("changed", ch);
    mark.textContent = ch ? " *" : "";
  };
  const inner = f.refresh;
  f.refresh = () => { inner(); markChanged(); };
  f.msg = msg;
  fields.push(f);
  return row;
}

function parseInput(text, k) {
  const t = text.trim();
  if (k.kind === "num") {
    if (t === "") return { error: "enter a number" };
    const v = Number(t);
    if (!Number.isFinite(v)) return { error: "not a number" };
    if (k.int && !Number.isInteger(v)) return { error: "must be a whole number" };
    if (k.min !== undefined && v < k.min) return { error: `at least ${k.min}` };
    if (k.max !== undefined && v > k.max) return { error: `at most ${k.max}` };
    return { value: v };
  }
  if (k.kind === "nums") {
    if (t === "") return { value: [] };
    const out = [];
    for (const x of t.split(/[,\s]+/).filter(Boolean)) {
      const v = Number(x);
      if (!Number.isFinite(v) || v < 0) return { error: `not a length: ${x}` };
      out.push(v);
    }
    return { value: out };
  }
  if (k.kind === "refs") {
    const out = t.split(",").map(x => x.trim()).filter(Boolean);
    const bad = out.find(x => /\s/.test(x));
    return bad ? { error: `separate references with commas: ${bad}` } : { value: out };
  }
  if (k.kind === "groups") {
    const out = t.split(";").map(g => g.split(",").map(x => x.trim()).filter(Boolean)).filter(g => g.length);
    const small = out.find(g => g.length < 2);
    return small ? { error: `a group needs at least two references: ${small[0]}` } : { value: out };
  }
  if (k.kind === "map") {
    const out = {};
    for (const part of t.split(",").map(x => x.trim()).filter(Boolean)) {
      const m = part.match(/^(.+?)\s*=\s*([^=]+)$/);
      if (!m) return { error: `write net=amps: ${part}` };
      const v = Number(m[2]);
      if (!Number.isFinite(v) || v < 0) return { error: `not a current: ${m[2]}` };
      out[m[1].trim()] = v;
    }
    return { value: out };
  }
  return { value: t };
}

function refreshAll() { fields.forEach(f => f.refresh()); applyFilter(); updateCounts(); updateButtons(); }
function updateCounts() {
  document.querySelectorAll(".section").forEach(s => {
    const n = fields.filter(f => f.sec === s.dataset.sec && !same(S.values[f.sec][f.key], S.defaults[f.sec][f.key])).length;
    s._count.textContent = n ? `${n} changed` : "";
  });
  if ($("changed-only").getAttribute("aria-checked") === "true") applyFilter();
}
function applyFilter() {
  const q = $("filter").value.trim().toLowerCase();
  const onlyChanged = $("changed-only").getAttribute("aria-checked") === "true";
  for (const f of fields) {
    const ch = !same(S.values[f.sec][f.key], S.defaults[f.sec][f.key]);
    f.row.classList.toggle("hidden", (q && !f.text.includes(q)) || (onlyChanged && !ch));
  }
  document.querySelectorAll(".section").forEach(s => {
    const any = fields.some(f => f.sec === s.dataset.sec && !f.row.classList.contains("hidden"));
    s.classList.toggle("hidden", !any);
    if ((q || onlyChanged) && any) s.classList.remove("closed");
  });
}
$("filter").addEventListener("input", applyFilter);
$("changed-only").addEventListener("click", () => {
  const b = $("changed-only");
  setSwitch(b, b.getAttribute("aria-checked") !== "true", "changed only");
  applyFilter();
});

// settings that differ from the defaults, nested by section
function changedSettings() {
  const out = {};
  for (const sec of Object.keys(S.values)) {
    if (HIDDEN_SECTIONS.has(sec)) continue;
    for (const [k, v] of Object.entries(S.values[sec])) {
      if (!same(v, S.defaults[sec][k])) (out[sec] = out[sec] || {})[k] = v;
    }
  }
  return out;
}
function applySettings(data, label) {
  const vals = clone(S.defaults);
  const unknown = [];
  for (const [sec, body] of Object.entries(data || {})) {
    if (!(sec in vals) || typeof body !== "object" || body === null || Array.isArray(body)) { unknown.push(sec); continue; }
    if (HIDDEN_SECTIONS.has(sec)) continue;
    for (const [k, v] of Object.entries(body)) {
      if (!(k in vals[sec])) unknown.push(`${sec}.${k}`); else vals[sec][k] = v;
    }
  }
  S.values = vals; S.errors = {};
  refreshAll();
  status(`${label}: ${Object.keys(changedSettings()).length ? "loaded" : "matches the defaults"}`
    + (unknown.length ? ` (ignored unknown: ${unknown.join(", ")})` : ""));
}

// ---- TOML (only the subset tapetrace profiles use) ---------------------------------------------
function tomlValue(v) {
  if (Array.isArray(v)) return "[" + v.map(tomlValue).join(", ") + "]";
  if (typeof v === "string") return JSON.stringify(v);
  if (typeof v === "boolean") return v ? "true" : "false";
  if (typeof v === "number") return String(v);
  if (v && typeof v === "object") return "{ " + Object.entries(v).map(([k, x]) => `${JSON.stringify(k)} = ${tomlValue(x)}`).join(", ") + " }";
  throw new Error("cannot write " + v);
}
function toToml(data) {
  const lines = ["# tapetrace profile: only settings that differ from the defaults",
                 "# use: tapetrace convert BOARD.kicad_pcb -o OUT -c this.toml", ""];
  for (const [sec, body] of Object.entries(data)) {
    lines.push(`[${sec}]`);
    for (const [k, v] of Object.entries(body)) lines.push(`${k} = ${tomlValue(v)}`);
    lines.push("");
  }
  return lines.join("\n");
}
function parseToml(text) {
  const out = {};
  let cur = out;
  const lines = text.split(/\r?\n/);
  for (let i = 0; i < lines.length; i++) {
    let line = stripComment(lines[i]).trim();
    if (!line) continue;
    const sec = line.match(/^\[([A-Za-z0-9_.-]+)\]$/);
    if (sec) { cur = out; for (const part of sec[1].split(".")) cur = cur[part] = cur[part] || {}; continue; }
    const kv = line.match(/^([A-Za-z0-9_.-]+)\s*=\s*(.+)$/);
    if (!kv) throw new Error(`line ${i + 1}: cannot read "${line}"`);
    let val = kv[2];
    while (bracketDepth(val) > 0 && i + 1 < lines.length) val += " " + stripComment(lines[++i]).trim();
    const parts = kv[1].split(".");
    let tgt = cur;
    for (const part of parts.slice(0, -1)) tgt = tgt[part] = tgt[part] || {};
    try { tgt[parts[parts.length - 1]] = JSON.parse(toJsonValue(val)); }
    catch (e) { throw new Error(`line ${i + 1}: cannot read the value ${val}`); }
  }
  return out;
}
function stripComment(s) {
  let q = null;
  for (let i = 0; i < s.length; i++) {
    const c = s[i];
    if (q) { if (c === "\\" && q === '"') i++; else if (c === q) q = null; }
    else if (c === '"' || c === "'") q = c;
    else if (c === "#") return s.slice(0, i);
  }
  return s;
}
function bracketDepth(s) {
  let d = 0, q = null;
  for (let i = 0; i < s.length; i++) {
    const c = s[i];
    if (q) { if (c === "\\" && q === '"') i++; else if (c === q) q = null; }
    else if (c === '"' || c === "'") q = c; else if (c === "[") d++; else if (c === "]") d--;
  }
  return d;
}
function toJsonValue(s) {   // literal strings -> JSON strings; inline tables -> objects; trailing commas dropped
  let out = "", q = null, buf = "";
  const stack = [];
  for (let i = 0; i < s.length; i++) {
    const c = s[i];
    if (q === "'") { if (c === "'") { out += JSON.stringify(buf); q = null; buf = ""; } else buf += c; continue; }
    if (q === '"') { out += c; if (c === "\\") out += s[++i]; else if (c === '"') q = null; continue; }
    if (c === "'") { q = "'"; continue; }
    if (c === '"') q = '"';
    if (c === "{" || c === "[") stack.push(c);
    if (c === "}" || c === "]") stack.pop();
    if (c === "=" && stack[stack.length - 1] === "{") { out += ":"; continue; }
    if (stack[stack.length - 1] === "{" && /[A-Za-z0-9_-]/.test(c) && /[{,]\s*$/.test(out)) {
      let key = "";
      while (i < s.length && /[A-Za-z0-9_-]/.test(s[i])) key += s[i++];
      i--; out += JSON.stringify(key); continue;
    }
    out += c;
  }
  return out.replace(/,\s*\]/g, "]").replace(/(\d)_(?=\d)/g, "$1");
}

// ---- command line ------------------------------------------------------------------------------
function shq(s) { return /^[A-Za-z0-9_./=:,+-]+$/.test(s) ? s : "'" + s.replace(/'/g, "'\\''") + "'"; }
function commandLine() {
  const name = (S.board && S.board.name) || (S.results && S.results.source) || "BOARD.kicad_pcb";
  const stem = name.replace(/\.kicad_pcb$/, "");
  const parts = ["tapetrace", "convert", shq(name), "-o", shq("out/" + stem)];
  for (const [sec, body] of Object.entries(changedSettings()))
    for (const [k, v] of Object.entries(body)) parts.push("--set", shq(`${sec}.${k}=${tomlValue(v)}`));
  return parts.join(" ");
}

// ---- downloads ---------------------------------------------------------------------------------
function download(name, text, type = "text/plain") {
  const url = URL.createObjectURL(new Blob([text], { type }));
  const a = el("a", { href: url, download: name });
  document.body.append(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 2000);
}

// ---- status line -------------------------------------------------------------------------------
const SPIN = "|/-\\";
let spinK = 0;
function status(text) { $("status-text").textContent = ascii(text); }
function bar(frac, n = 20) {
  const k = Math.round(Math.max(0, Math.min(1, frac)) * n);
  return "[" + "#".repeat(k) + ".".repeat(n - k) + "]";
}
const clock = s => { s = Math.floor(s); return `${String(Math.floor(s / 60)).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}`; };

// ---- tabs --------------------------------------------------------------------------------------
function showTab(name) {
  S.tab = name;
  document.querySelectorAll(".tab").forEach(t => t.setAttribute("aria-selected", t.dataset.tab === name ? "true" : "false"));
  document.querySelectorAll(".pane").forEach(p => p.classList.toggle("on", p.id === "p-" + name));
  if (name === "3d") ensureViewer();
}
document.querySelectorAll(".tab").forEach(t => onPress(t, () => showTab(t.dataset.tab)));
const TAB_TIPS = { board: "The board as designed in KiCad: copper F.Cu green, B.Cu magenta, pads mint, ratsnest dashed.",
  plates: "What tapetrace made: each plate's ridges (copper tape goes on these), holes and engraved guide.",
  "3d": "The printed plates in 3D, assembled.", report: "Numbers, warnings, hand wires, downloads and the full report.",
  log: "Progress and messages of the last run." };
document.querySelectorAll(".tab").forEach(t => t.dataset.tip = TAB_TIPS[t.dataset.tab]);

// ---- SVG drawings ------------------------------------------------------------------------------
function cleanSvg(text) {
  const doc = new DOMParser().parseFromString(text, "image/svg+xml");
  const svg = doc.documentElement;
  if (svg.nodeName !== "svg" || doc.querySelector("parsererror")) throw new Error("not an SVG drawing");
  svg.querySelectorAll("script, foreignObject, iframe, image, a, use[href^='http']").forEach(n => n.remove());
  for (const n of [svg, ...svg.querySelectorAll("*")])
    for (const a of [...n.attributes]) if (/^on/i.test(a.name) || /^\s*javascript:/i.test(a.value)) n.removeAttribute(a.name);
  svg.removeAttribute("width"); svg.removeAttribute("height");
  svg.setAttribute("preserveAspectRatio", "xMidYMid meet");
  return document.importNode(svg, true);
}
function mountDrawing(stage, svg, cls) {
  stage.replaceChildren();
  svg.classList.add("draw");
  for (const c of (cls || "").split(" ").filter(Boolean)) svg.classList.add(c);
  stage.append(svg);
  const vb0 = svg.getAttribute("viewBox").split(/[\s,]+/).map(Number);
  let vb = vb0.slice();
  const apply = () => svg.setAttribute("viewBox", vb.map(v => v.toFixed(3)).join(" "));
  const fit = el("button", { class: "btn fit", text: "[fit]", "data-tip": "Zoom back to the whole drawing." });
  fit.addEventListener("click", () => { vb = vb0.slice(); apply(); });
  stage.append(fit);
  svg.addEventListener("wheel", e => {
    e.preventDefault();
    const r = svg.getBoundingClientRect(), k = Math.exp(e.deltaY * 0.0015);
    const sx = vb[2] / r.width, sy = vb[3] / r.height, s = Math.max(sx, sy);
    const px = vb[0] + (e.clientX - r.left - (r.width - vb[2] / s) / 2) * s;
    const py = vb[1] + (e.clientY - r.top - (r.height - vb[3] / s) / 2) * s;
    const w = Math.min(vb0[2] * 4, Math.max(vb0[2] / 60, vb[2] * k)), h = w * vb[3] / vb[2];
    vb = [px - (px - vb[0]) * w / vb[2], py - (py - vb[1]) * h / vb[3], w, h]; apply();
  }, { passive: false });
  let drag = null;
  svg.addEventListener("mousedown", e => { drag = { x: e.clientX, y: e.clientY }; svg.style.cursor = "grabbing"; });
  const up = () => { drag = null; svg.style.cursor = ""; };
  const move = e => {
    if (!drag) return;
    const r = svg.getBoundingClientRect(), s = Math.max(vb[2] / r.width, vb[3] / r.height);
    vb[0] -= (e.clientX - drag.x) * s; vb[1] -= (e.clientY - drag.y) * s; drag = { x: e.clientX, y: e.clientY }; apply();
  };
  addEventListener("mouseup", up); addEventListener("mousemove", move);
  stage._cleanup && stage._cleanup();
  stage._cleanup = () => { removeEventListener("mouseup", up); removeEventListener("mousemove", move); };
}

// ---- board -------------------------------------------------------------------------------------
function showBoard() {
  const b = S.board;
  $("boardname").textContent = b ? b.name : (S.results ? S.results.source + " (results)" : "no board");
  $("boardname").className = b || S.results ? "" : "dim";
  const info = $("board-info");
  if (!b) {
    info.textContent = "";
    $("board-stage").replaceChildren(el("div", { class: "empty", text: OFFLINE
      ? "The offline page cannot read KiCad files. Run tapetrace convert in a terminal, then [open results folder]."
      : "[open board] to load a .kicad_pcb file." }));
    return;
  }
  const st = b.stats;
  info.textContent = ascii(`${st.size} | ${st.parts} parts | ${st.pads} pads | ${st.nets} nets | ${st.tracks} tracks `
    + `(${st.layers}) | KiCad file version ${b.kicad_version || "?"}`)
    + (b.warnings.length ? `  | ${b.warnings.length} warning(s)` : "");
  try { mountDrawing($("board-stage"), cleanSvg(b.svg), ""); }
  catch (e) { $("board-stage").replaceChildren(el("div", { class: "empty", text: e.message })); }
}

async function openBoardFile(file) {
  if (!file) return;
  status(`reading ${file.name}...`);
  try {
    const buf = await file.arrayBuffer();
    S.board = await post("/api/board?name=" + encodeURIComponent(file.name), buf, true);
    clearResults();
    showBoard(); showTab("board"); updateButtons();
    status(`${file.name}: ${S.board.refs.length} parts. Adjust settings, then [> run].`);
  } catch (e) { status(`could not open ${file.name}: ${e.message}`); }
}

// ---- runs --------------------------------------------------------------------------------------
async function run() {
  if (Object.keys(S.errors).length) { status("fix the settings marked in red first"); return; }
  try {
    const v = await post("/api/validate", changedSettings());
    if (!v.ok) { markServerErrors(v.errors); return; }
    S.job = await post("/api/run", { board: S.board.id, settings: changedSettings() });
    S.nEv = 0; S.nLog = 0; $("log").textContent = "";
    updateButtons(); poll();
  } catch (e) {
    if (e.data && e.data.errors) markServerErrors(e.data.errors); else status("could not start: " + e.message);
  }
}
function markServerErrors(errs) {
  for (const f of fields) f.msg.textContent = "";
  for (const er of errs) {
    const f = fields.find(x => er.loc === `${x.sec}.${x.key}` || er.loc.startsWith(`${x.sec}.${x.key}.`));
    if (f) { f.msg.textContent = er.msg; S.errors[`${f.sec}.${f.key}`] = er.msg; f.row.closest(".section").classList.remove("closed"); }
  }
  status(`settings are not valid: ${errs.map(e => e.loc).join(", ")}`);
  updateButtons();
}
let pollTimer = null;
async function poll() {
  clearTimeout(pollTimer);
  if (!S.job) return;
  let v;
  try { v = await api(`/api/run/${S.job.id}?ev=${S.nEv}&log=${S.nLog}`); }
  catch (e) { status("lost contact with the app: " + e.message); pollTimer = setTimeout(poll, S.gui.poll_ms * 4); return; }
  const logEl = $("log");
  for (const ev of v.events) logEl.textContent += `[${clock(ev.t)}] ${ev.detail || ev.stage}\n`;
  for (const l of v.log) logEl.textContent += l + "\n";
  if (v.events.length || v.log.length) logEl.scrollTop = logEl.scrollHeight;
  S.nEv = v.n_events; S.nLog = v.n_log;
  if (v.events.length) S.lastEv = v.events[v.events.length - 1];
  S.job = Object.assign(S.job, v);
  if (v.status === "running") {
    const ev = S.lastEv || { detail: "starting" };
    spinK = (spinK + 1) % 4;
    status(`${SPIN[spinK]} ${ev.detail || ev.stage}  ${ev.frac !== undefined ? bar(ev.frac) + " " : ""}${clock(v.elapsed)}`);
    pollTimer = setTimeout(poll, S.gui.poll_ms);
  } else {
    S.lastEv = null;
    updateButtons();
    if (v.status === "done") {
      await loadResults(serverSource(v), v.report);
      status(`done in ${clock(v.elapsed)}: ` + resultLine(v.report));
      showTab("report");
    } else if (v.status === "cancelled") { status(`cancelled after ${clock(v.elapsed)}`); }
    else { status(`run failed (exit ${v.returncode}); see [log]`); showTab("log"); }
  }
}
function resultLine(r) {
  if (!r) return "no report";
  const st = r.stats || {};
  const two = r.mesh && r.mesh.plates;
  const links = two ? `${(r.bridges || []).length} bridges, ${(r.top_joints || []).length} top joints`
                    : `${(r.jumpers || []).length} jumpers`;
  return `${r.board_size[0].toFixed(1)} x ${r.board_size[1].toFixed(1)} mm, ${links}, `
    + `${(r.bodge_wires || []).length} hand wires, rules ${r.drc.ok ? "OK" : "NOT OK"}` + (st.scale ? "" : "");
}

// ---- results (same view for a server run or an opened folder) --------------------------------
function serverSource(v) {
  const base = `/runs/${encodeURIComponent(v.id)}/`;
  return { files: v.files, text: async n => { const r = await fetch(base + n); if (!r.ok) throw new Error(n); return r.text(); },
           url: (n, dl) => base + n + (dl ? "?dl=1" : ""), zip: `/runs/${encodeURIComponent(v.id)}.zip`, id: v.id };
}
function folderSource(fileList) {
  const map = new Map();
  for (const f of fileList) {
    const rel = (f.webkitRelativePath || f.name).split("/").slice(1).join("/") || f.name;
    map.set(rel, f);
  }
  // accept a folder that contains the run folder one level down
  if (!map.has("report.json")) {
    const hit = [...map.keys()].find(k => k.endsWith("/report.json"));
    if (hit) {
      const pre = hit.slice(0, -"report.json".length);
      for (const [k, f] of [...map]) { map.delete(k); if (k.startsWith(pre)) map.set(k.slice(pre.length), f); }
    }
  }
  const urls = [];
  return { files: [...map.keys()].sort(), text: n => { const f = map.get(n); if (!f) throw new Error(n); return f.text(); },
           url: n => { const f = map.get(n); if (!f) return null; const u = URL.createObjectURL(f); urls.push(u); return u; },
           zip: null, id: null, cleanup: () => urls.forEach(u => URL.revokeObjectURL(u)) };
}

const PLATE_VIEWS = [
  ["copper_top.svg", "top plate", "top", "Top plate (component side), ridge side up, as printed and taped."],
  ["copper_bottom.svg", "bottom plate", "bottom", "Bottom plate (solder side), ridge side up, as printed and taped."],
  ["copper_ridge_side.svg", "ridge side", "top", "The plate, ridge side up, as printed."],
  ["component_side_guide.svg", "component guide", "top", "Component side with engraved outlines and references: parts go in here."],
  ["copper_cut_template_top.svg", "cut top", "top", "Top plate copper shapes 1:1, for a vinyl cutter."],
  ["copper_cut_template_bottom.svg", "cut bottom", "bottom", "Bottom plate copper shapes 1:1, for a vinyl cutter."],
  ["copper_cut_template.svg", "cut template", "top", "Copper shapes 1:1, for a vinyl cutter."],
];

async function loadResults(src, report) {
  if (S.results && S.results.src.cleanup) S.results.src.cleanup();
  if (!report) report = JSON.parse(await src.text("report.json"));
  const source = (report.source || "board").split(/[\\/]/).pop();
  S.results = { src, report, source };
  if (S.viewer) { S.viewer.destroy(); S.viewer = null; }
  // the old canvas has a lost context: replace it
  const old = $("cv"); const cv = el("canvas", { id: "cv" }); old.replaceWith(cv);
  $("v-empty").hidden = !src.files.includes("preview/viewer_data.js") ? false : true;
  $("v-empty").textContent = src.files.includes("preview/viewer_data.js") ? "" : "this run has no 3D preview (output.preview is off)";
  renderPlates(); renderSummary(); showBoard();
  try { $("report").textContent = ascii(await src.text("report.md")); } catch (e) { $("report").textContent = "(no report.md)"; }
  updateButtons();
  if (S.tab === "3d") ensureViewer();
}

function clearResults() {
  if (S.results && S.results.src.cleanup) S.results.src.cleanup();
  S.results = null;
  if (S.viewer) { S.viewer.destroy(); S.viewer = null; }
  $("cv").replaceWith(el("canvas", { id: "cv" }));
  $("v-empty").hidden = false; $("v-empty").textContent = "no results yet";
  $("plate-tabs").replaceChildren(); $("plate-legend").replaceChildren();
  $("plate-stage").replaceChildren(el("div", { class: "empty", text: "no results yet: run the board" }));
  $("summary").replaceChildren(el("div", { class: "empty", text: "no results yet" }));
  $("report").textContent = "";
  if (["plates", "3d", "report"].includes(S.tab)) showTab("board");
  updateButtons();
}

function renderPlates() {
  const src = S.results.src, tabs = $("plate-tabs");
  tabs.replaceChildren();
  const avail = PLATE_VIEWS.filter(v => src.files.includes(v[0]));
  if (!avail.length) { $("plate-stage").replaceChildren(el("div", { class: "empty", text: "this run wrote no SVG drawings (output.svg is off)" })); return; }
  const btns = avail.map(([file, label, cls, tipText]) => {
    const b = el("button", { class: "btn", text: `[${label}]`, "data-tip": tipText + `\nfile: ${file}` });
    b.addEventListener("click", async () => {
      btns.forEach(x => x.setAttribute("aria-pressed", x === b ? "true" : "false"));
      try { mountDrawing($("plate-stage"), cleanSvg(await src.text(file)), cls); }
      catch (e) { $("plate-stage").replaceChildren(el("div", { class: "empty", text: `${file}: ${e.message}` })); }
      const lg = $("plate-legend"); lg.replaceChildren();
      const svg = $("plate-stage").querySelector("svg");
      const has = l => !!(svg && svg.querySelector(`[data-layer="${l}"]`));
      const cu = cls === "bottom" ? "var(--magenta)" : "var(--green)";
      const items = [["plate", "plate edge", "color:var(--white)"], ["ridges", "ridges (tape)", `color:${cu}`],
                     ["cut", "copper to cut", `color:${cu}`], ["holes", "holes", "color:var(--mint)"],
                     ["engrave", "engraved guide", "color:var(--white);opacity:.55"]];
      for (const [l, text, style] of items) if (has(l)) lg.append(el("span", { text, style }));
    });
    tabs.append(b); return b;
  });
  btns[0].click();
}

function renderSummary() {
  const r = S.results.report, src = S.results.src, box = $("summary");
  box.replaceChildren();
  const row = (k, v, cls) => box.append(el("div", { class: "k", text: k }), el("div", { class: cls || "", text: ascii(v) }));
  const two = !!(r.mesh && r.mesh.plates);
  row("board", S.results.source);
  row("mode", r.mode + (two ? " | two plates" : " | one plate"));
  row("size", `${r.board_size[0].toFixed(1)} x ${r.board_size[1].toFixed(1)} mm` + (r.fits_bed ? ", fits the bed" : ", does NOT fit the bed"),
      r.fits_bed ? "" : "err");
  if (two) { row("bridges", String((r.bridges || []).length)); row("top joints", String((r.top_joints || []).length)); }
  if (!two || (r.jumpers || []).length) row("jumpers", String((r.jumpers || []).length));
  if (r.kept_nets && r.kept_nets.length) row("nets as designed", String(r.kept_nets.length));
  const hw = r.bodge_wires || [];
  row("hand wires", hw.length ? hw.map(w => `${w.net}: ${w.from} -> ${w.to}`).join("\n") : "0", hw.length ? "err" : "ok");
  row("rules", r.drc.ok ? "OK" : "NOT OK  " + (r.drc.summary || ""), r.drc.ok ? "ok" : "err");
  const e = r.electrical;
  if (e) {
    const a = x => x >= 1 ? `${x.toFixed(1)} A` : `${Math.round(x * 1000)} mA`;
    row("current (est.)", `about ${a(e.capacity_a)} per ${e.trace_width_mm} mm trace within +${e.temp_rise_k} K; `
      + `about ${a(e.softening_a)} heats it to the plastic's ${e.substrate_max_c} C `
      + `(tape ${+(e.tape_thickness_mm * 1000).toFixed(1)} um, -${+(e.tolerance * 100).toFixed(1)} %)`);
    const bad = (e.nets || []).filter(n => n.status && n.status !== "ok");
    if (bad.length) row("over capacity", bad.map(n => `${n.net}: ${a(n.current_a)} expected, ${a(n.capacity_a)} est. (${n.status})`).join("\n"), "err");
  }
  for (const w of r.warnings || []) row("warning", w, "warn");
  const files = el("div", { class: "files" });
  const want = src.files.filter(f => /\.(stl|svg|md|json)$/.test(f) && !f.startsWith("preview/"));
  for (const f of want) {
    const u = src.url(f, true);
    if (!u) continue;
    const a = el("a", { class: "btn", href: u, download: f.split("/").pop(), text: `[${f}]`,
                        "data-tip": f.endsWith(".stl") ? "Download this STL for the slicer." : `Download ${f}.` });
    files.append(a);
  }
  if (src.zip) files.append(el("a", { class: "btn", href: src.zip, download: "", text: "[all as zip]", "data-tip": "Download every file of this run in one zip." }));
  if (src.id && !OFFLINE) {
    const b = el("button", { class: "btn", text: "[open folder]", "data-tip": "Open the run's folder in the file manager." });
    b.addEventListener("click", async () => { try { const x = await post(`/api/run/${src.id}/open`); status("opened " + x.path); } catch (e) { status(e.message + (e.data && e.data.path ? ": " + e.data.path : "")); } });
    files.append(b);
  }
  box.append(el("div", { class: "k", text: "files" }), files);
}

// ---- 3D ----------------------------------------------------------------------------------------
async function ensureViewer() {
  if (S.viewer || !S.results || !S.results.src.files.includes("preview/viewer_data.js")) return;
  try {
    const js = await S.results.src.text("preview/viewer_data.js");
    const data = JSON.parse(js.replace(/^\s*window\.TAPETRACE\s*=\s*/, "").replace(/;\s*$/, ""));
    S.viewer = tapetraceViewer($("cv"), data);    // eslint-disable-line no-undef
    $("v-empty").hidden = true;
    $("ex-row").style.display = data.two ? "" : "none";
    document.querySelectorAll("#v-controls [data-set]").forEach(c => {
      if (c.type === "range") S.viewer.set(c.dataset.set, +c.value);
      else S.viewer.set(c.dataset.set, c.getAttribute("aria-checked") === "true");
    });
    S.viewer.setView("iso");
  } catch (e) { $("v-empty").hidden = false; $("v-empty").textContent = "3D preview: " + e.message; }
}
document.querySelectorAll("#v-controls [data-view]").forEach(b => b.addEventListener("click", () => S.viewer && S.viewer.setView(b.dataset.view)));
document.querySelectorAll("#v-controls button[data-set]").forEach(b => b.addEventListener("click", () => {
  const on = b.getAttribute("aria-checked") !== "true";
  setSwitch(b, on, b.textContent.slice(4));
  if (S.viewer) S.viewer.set(b.dataset.set, on);
}));
document.querySelectorAll("#v-controls input[data-set]").forEach(r => r.addEventListener("input", () => S.viewer && S.viewer.set(r.dataset.set, +r.value)));

// ---- top-bar buttons ---------------------------------------------------------------------------
const B = { open: $("b-open"), run: $("b-run"), cancel: $("b-cancel"), load: $("b-load"), save: $("b-save"),
            cmd: $("b-cmd"), reset: $("b-reset"), results: $("b-results") };
B.open.dataset.tip = "Load a KiCad board (.kicad_pcb). KiCad 6 to 10.";
B.run.dataset.tip = "Turn the board into printable plates with the settings on the left.";
B.cancel.dataset.tip = "Stop the run that is going.";
B.load.dataset.tip = "Load settings from a profile (.toml), or from a run's report.json.";
B.save.dataset.tip = "Save the settings that differ from the defaults as a .toml profile (works with tapetrace convert -c).";
B.cmd.dataset.tip = "Copy the tapetrace convert command line for these settings.";
B.reset.dataset.tip = "Set every setting back to its default.";
B.results.dataset.tip = "View a folder that tapetrace convert wrote (report.json, SVGs, preview/).";

function updateButtons() {
  const running = !!(S.job && S.job.status === "running");
  const bad = Object.keys(S.errors).length;
  if (OFFLINE) {
    const why = "this is the offline page. Install the app (install.sh) and run tapetrace gui, or use [copy command] in a terminal.";
    enable(B.open, false, why); enable(B.run, false, why); enable(B.cancel, false, why);
  } else {
    enable(B.open, !running, "a run is going");
    enable(B.run, !!S.board && !running && !bad, !S.board ? "open a board first" : running ? "a run is already going" : "fix the settings marked in red");
    enable(B.cancel, running, "no run is going");
  }
  enable(B.load, !running, "a run is going");
  enable(B.reset, !running && Object.keys(changedSettings()).length > 0, running ? "a run is going" : "everything is at its default");
  enable(B.save, !bad, "fix the settings marked in red");
  enable(B.cmd, !bad, "fix the settings marked in red");
  enable(B.results, !running, "a run is going");
  const hasRes = !!S.results;
  document.querySelectorAll(".tab").forEach(t => {
    const n = t.dataset.tab;
    const ok = n === "board" ? (!!S.board || !OFFLINE) : n === "log" ? !OFFLINE : hasRes;
    enable(t, ok, n === "board" ? "the offline page cannot read KiCad files" : n === "log" ? "runs only happen in the app" : "no results yet");
  });
}

onPress(B.open, () => $("f-board").click());
$("f-board").addEventListener("change", e => { openBoardFile(e.target.files[0]); e.target.value = ""; });
onPress(B.run, run);
onPress(B.cancel, async () => { try { S.job = Object.assign(S.job, await post(`/api/run/${S.job.id}/cancel`)); } catch (e) { status(e.message); } });
onPress(B.load, () => $("f-profile").click());
$("f-profile").addEventListener("change", async e => {
  const f = e.target.files[0]; e.target.value = "";
  if (!f) return;
  try {
    const text = await f.text();
    let data;
    if (f.name.endsWith(".json")) { data = JSON.parse(text); if (data.config) data = data.config; }
    else data = OFFLINE ? parseToml(text) : (await post("/api/profile/parse", text, true)).settings;
    applySettings(data, f.name);
  } catch (err) { status(`could not load ${f.name}: ${err.message}`); }
});
onPress(B.save, () => {
  const name = ((S.board && S.board.name) || "tapetrace").replace(/\.kicad_pcb$/, "");
  download(`${name}.toml`, toToml(changedSettings()), "application/toml");
  status(`saved ${name}.toml (${Object.keys(changedSettings()).length ? "changed settings only" : "all defaults"})`);
});
onPress(B.cmd, async () => {
  const cmd = commandLine();
  try { await navigator.clipboard.writeText(cmd); status("copied: " + cmd); }
  catch (e) { status(cmd); }     // file:// pages may not get clipboard access; the line stays readable below
});
onPress(B.reset, () => { S.values = clone(S.defaults); S.errors = {}; refreshAll(); status("all settings back to their defaults"); });
onPress(B.results, () => $("f-results").click());
$("f-results").addEventListener("change", async e => {
  const files = [...e.target.files]; e.target.value = "";
  if (!files.length) return;
  const src = folderSource(files);
  if (!src.files.includes("report.json")) { status("that folder has no report.json: pick a folder written by tapetrace convert"); return; }
  try {
    await loadResults(src);
    if (S.results.report.config) applySettings(S.results.report.config, "settings of that run");
    status(`results: ${resultLine(S.results.report)}`); showTab("report");
  } catch (err) { status("could not read that folder: " + err.message); }
});

// ---- start -------------------------------------------------------------------------------------
async function start() {
  let st;
  if (OFFLINE) st = BOOT.state;
  else {
    try { st = await api("/api/state"); }
    catch (e) { status("cannot reach the app: " + e.message); return; }
  }
  S.schema = st.schema; S.defaults = st.defaults; S.gui = st.gui; S.values = clone(st.defaults);
  buildForm(); showBoard(); showTab("board"); updateButtons();
  if (OFFLINE) {
    status("offline page: edit settings, then [save profile] or [copy command]; [open results folder] views a finished run");
    return;
  }
  setInterval(() => post("/api/heartbeat").catch(() => status("the app has stopped; start it again with tapetrace gui")),
              S.gui.heartbeat_s * 1000);
  const boards = st.boards || [];
  if (boards.length) { S.board = boards[boards.length - 1]; showBoard(); }
  if (st.job) {
    S.job = st.job;
    if (st.job.status === "running") poll();
    else if (st.job.status === "done") await loadResults(serverSource(st.job), st.job.report);
  }
  updateButtons();
  status(S.board ? `${S.board.name} loaded. Adjust settings, then [> run].` : "ready: [open board] to start");
  const want = (location.hash.match(/tab=([a-z0-9]+)/) || [])[1];
  if (want && document.querySelector(`.tab[data-tab="${want}"]`)) showTab(want);
}
start();
})();
