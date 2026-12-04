"use strict";

const $ = (id) => document.getElementById(id);
const hex = (v, n = 4) => (v >>> 0).toString(16).toUpperCase().padStart(n, "0");
const KIND = { asm: "cpu", hlasm: "cpu", jcl: "jcl" }; // everything else is "vars"
const kindOf = (l) => KIND[l] || "vars";
const REG_ORDER = ["AX", "BX", "CX", "DX", "SI", "DI", "BP", "SP", "IP"];
const FLAG_ORDER = ["CF", "PF", "AF", "ZF", "SF", "OF"];
const MEM_COLS = ["name", "addr", "offset", "len", "pic", "value", "note"];

const st = {
  lang: "asm", buffers: {}, presets: [], cfg: { crew_enabled: false }, mode: "offline",
  sid: null, loaded: null, prev: null, dumpId: null, repair: null, run: null, idx: -1,
  curLine: null, errLine: null, poll: null, datasets: null, title: null,
};

/* ---------- plumbing ---------- */
async function api(path, body, method) {
  const opt = { method: method || (body === undefined ? "GET" : "POST"), headers: { "Content-Type": "application/json" } };
  if (body !== undefined) opt.body = JSON.stringify(body);
  const r = await fetch(path, opt);
  if (!r.ok) {
    let msg = r.statusText;
    try { msg = (await r.json()).detail || msg; } catch (_) { /* ignore */ }
    throw new Error(typeof msg === "string" ? msg : JSON.stringify(msg));
  }
  return (r.headers.get("content-type") || "").includes("json") ? r.json() : r.text();
}

function el(tag, text, cls) {
  const e = document.createElement(tag);
  if (text !== undefined && text !== null) e.textContent = text;
  if (cls) e.className = cls;
  return e;
}

function fillTable(id, rows, cls) {
  const tb = $(id).querySelector("tbody");
  tb.replaceChildren();
  for (const r of rows) {
    const tr = el("tr", null, r.cls || cls);
    for (const c of r.cells) tr.appendChild(el("td", c));
    tb.appendChild(tr);
  }
  return tb;
}

function setStatus(text, bad) {
  const s = $("statusbar");
  s.textContent = text;
  s.classList.toggle("bad", !!bad);
}

async function guarded(fn) {
  try { await fn(); } catch (e) { setStatus("ERROR: " + e.message, true); }
}

const show = (id, on) => $(id).classList.toggle("hidden", !on);
const pretty = (v) => (Array.isArray(v) ? "[" + v.join(", ") + "]" : v !== null && typeof v === "object" ? JSON.stringify(v) : String(v));

/* ---------- editor ---------- */
function renderGutter() {
  const n = $("code").value.split("\n").length;
  const frag = document.createDocumentFragment();
  for (let i = 1; i <= n; i++) {
    const d = el("div", String(i));
    if (i === st.curLine) d.className = "cur";
    if (i === st.errLine) d.className = "err";
    frag.appendChild(d);
  }
  $("gutter").replaceChildren(frag);
  $("gutter").scrollTop = $("code").scrollTop;
}

function resetRun() {
  stopPoll();
  st.sid = st.loaded = st.prev = st.run = null;
  st.idx = -1;
  st.curLine = st.errLine = null;
}

/* ---------- language / presets / mode ---------- */
function fillPresets() {
  const sel = $("samples");
  sel.replaceChildren(el("option", "-- PRESETS --"));
  sel.firstChild.value = "";
  st.presets.filter((p) => p.lang === st.lang).forEach((p) => {
    const o = el("option", (p.buggy ? "[BUG] " : "") + p.name);
    o.value = p.name;
    sel.appendChild(o);
  });
}

function setLang(lang) {
  st.buffers[st.lang] = $("code").value;
  st.lang = lang;
  $("lang").value = lang;
  const k = kindOf(lang);
  show("insp-cpu", k === "cpu");
  show("insp-vars", k === "vars");
  show("insp-jcl", k === "jcl");
  show("controls-run", k !== "jcl");
  show("controls-jcl", k === "jcl");
  $("regs-extra").textContent = lang === "hlasm" ? "SIGNED" : "H / L";
  $("flags-title").textContent = lang === "hlasm" ? "PSW CONDITION CODE" : "FLAGS";
  $("insp-kind").textContent = { cpu: "REGISTERS / FLAGS / STACK", vars: "VARIABLES / CALL STACK / MEMORY", jcl: "STEPS / DD / RC" }[k];
  $("editor-title").textContent = "SOURCE: " + $("lang").selectedOptions[0].textContent;
  $("code").value = st.buffers[lang] ?? (st.presets.find((p) => p.lang === lang && !p.buggy) || {}).source ?? "";
  resetRun();
  setDump(null);
  st.datasets = st.title = null;
  fillPresets();
  renderGutter();
  renderEmptyInspector();
  setStatus("READY.");
}

function setMode(mode) {
  st.mode = mode;
  $("mode-offline").classList.toggle("active", mode === "offline");
  $("mode-crew").classList.toggle("active", mode === "crew");
  $("mode-badge").textContent = mode === "crew" ? "KIRO CREW" : "OFFLINE";
  if (mode === "offline") stopPoll();
}

function loadPreset(name) {
  const p = st.presets.find((x) => x.lang === st.lang && x.name === name);
  if (!p) return;
  $("code").value = p.source;
  st.datasets = p.datasets && Object.keys(p.datasets).length ? p.datasets : null;
  st.title = null;
  resetRun();
  setDump(null);
  renderEmptyInspector();
  renderGutter();
  setStatus((p.buggy ? "BUGGY PRESET LOADED: " : "PRESET LOADED: ") + p.name);
}

/* ---------- inspector renderers ---------- */
function renderEmptyInspector() {
  for (const id of ["regs", "stack", "vars", "frames", "memory", "steps", "dds", "stems", "files", "lineage", "datasets"]) fillTable(id, []);
  for (const id of ["stems-box", "files-box", "datasets-box", "hlasm-mem"]) show(id, false);
  $("memdump").textContent = "";
  $("mem-note").textContent = "";
  $("flags").replaceChildren();
  $("console").textContent = "";
  $("rcs").textContent = "";
  $("stack-info").textContent = $("frames-info").textContent = "";
}

function renderRegisters(rows) {
  const prev = st.prev || {};
  fillTable("regs", rows.map((r) => ({ cells: r.cells, cls: prev[r.key] !== undefined && prev[r.key] !== r.raw ? "changed" : "" })));
  st.prev = Object.fromEntries(rows.map((r) => [r.key, r.raw]));
}
function renderStack(stack, depth) {
  fillTable("stack", stack.length ? stack.map((w) => ({ cells: [hex(w.addr) + "h", hex(w.value, 4) + "h"] })) : [{ cells: ["(empty)", ""] }]);
  $("stack-info").textContent = `depth ${depth ?? stack.length}`;
}

function renderCpu(state) {
  const f = $("flags");
  f.replaceChildren();
  if (st.lang === "hlasm") {
    renderRegisters(Object.entries(state.regs).map(([k, v]) => ({ key: k, raw: v, cells: [k, hex(v, 8) + "h", String(v >>> 0), String(v)] })));
    for (let i = 0; i < 4; i++) f.appendChild(el("span", `CC=${i}`, "flag" + (state.psw_cc === i ? " on" : "")));
    renderStack(state.stack || [], (state.stack || []).length);
    renderMemDump(state);
    return;
  }
  renderRegisters(REG_ORDER.map((r) => {
    const v = state.regs[r];
    const split = ["IP", "SP", "SI", "DI", "BP"].includes(r) ? "" : `${hex(v >> 8, 2)} / ${hex(v & 255, 2)}`;
    return { key: r, raw: v, cells: [r, hex(v) + "h", String(v), split] };
  }));
  for (const k of FLAG_ORDER) f.appendChild(el("span", `${k}=${state.flags[k]}`, "flag" + (state.flags[k] ? " on" : "")));
  renderStack(state.stack, state.stack_depth);
}
/* HLASM storage as a classic dump: address, 4 words of hex, and the EBCDIC text beside it. */
function renderMemDump(state) {
  const m = state.mem;
  show("hlasm-mem", !!m);
  if (!m) return;
  const labelAt = {};
  for (const [k, a] of Object.entries(state.mem_labels || {})) labelAt[a] = k;
  const lines = [];
  for (let off = 0; off < m.hex.length / 2; off += 16) {
    const chunk = m.hex.slice(off * 2, off * 2 + 32);
    const words = chunk.match(/.{1,8}/g) || [];
    const names = Object.entries(labelAt).filter(([a]) => +a >= m.base + off && +a < m.base + off + 16).map(([a, k]) => `${k}+${(+a - m.base - off).toString(16)}`);
    lines.push(`${hex(m.base + off)}  ${words.join(" ").padEnd(35)}  |${m.ebcdic.slice(off, off + 16).padEnd(16)}|  ${names.join(" ")}`);
  }
  $("memdump").textContent = lines.join("\n") || "(no storage defined)";
  $("mem-info").textContent = `${m.hex.length / 2} bytes from ${hex(m.base)}h`;
}

function renderStems(stems) {
  const rows = [];
  for (const [stem, s] of Object.entries(stems || {})) {
    if (s.default !== null && s.default !== undefined) rows.push({ cells: [stem, "(default)", String(s.default)] });
    for (const [tail, v] of Object.entries(s.members)) rows.push({ cells: [stem, tail, String(v)] });
  }
  show("stems-box", rows.length > 0);
  fillTable("stems", rows);
}

function renderFiles(state) {
  const rows = [];
  for (const f of state.files || []) rows.push({ cells: [f.name + (f.assign ? " > " + f.assign : ""), f.open || f.mode || "", String(f.position ?? ""), String(f.records ?? "")] });
  for (const [cond, line] of Object.entries(state.handlers || {})) rows.push({ cells: ["ON " + cond, "handler", "line " + line, ""] });
  show("files-box", rows.length > 0);
  fillTable("files", rows);
}

function renderDatasets(ds) {
  const rows = Object.entries(ds || {}).map(([k, v]) => ({ cells: [k, String(v.length), v[0] ?? ""] }));
  show("datasets-box", rows.length > 0);
  fillTable("datasets", rows);
}

function renderVars(state) {
  const vars = state.vars || {};
  renderStems(state.stems);
  renderFiles(state);
  fillTable("vars", Object.keys(vars).length ? Object.entries(vars).map(([k, v]) => ({ cells: [k, pretty(v)] })) : [{ cells: ["(none)", ""] }]);
  const frames = state.stack || [];
  fillTable("frames", frames.length ? frames.map((f, i) => ({ cells: [String(i), f.name, "line " + f.line], cls: i === 0 ? "" : "" })) : [{ cells: ["", "(no active calls)", ""] }]);
  $("frames-info").textContent = `depth ${frames.length}`;
  const mem = state.memory || [];
  const cols = MEM_COLS.filter((c) => mem.some((m) => m[c] !== undefined));
  const table = $("memory");
  table.querySelector("thead").replaceChildren(...[(() => { const tr = el("tr"); cols.forEach((c) => tr.appendChild(el("th", c.toUpperCase()))); return tr; })()]);
  const tb = table.querySelector("tbody");
  tb.replaceChildren();
  for (const m of mem.slice(0, 64)) {
    const tr = el("tr");
    cols.forEach((c) => tr.appendChild(el("td", m[c] === undefined ? "" : String(m[c]))));
    tb.appendChild(tr);
  }
  if (!mem.length) tb.appendChild(el("tr")).appendChild(el("td", "(no fixed storage for this language)", "dim"));
  $("mem-note").textContent = mem.some((m) => String(m.name).startsWith("heap#")) ? "(includes heap blocks)" : "";
}

function renderJob(r) {
  fillTable("steps", r.steps.map((s) => ({ cells: [s.name, s.pgm, s.status, String(s.rc).padStart(4, "0"), s.abend || ""], cls: s.status === "ABEND" ? "bad" : "" })));
  const dds = [];
  for (const s of r.steps) for (const d of s.dds || []) dds.push({ cells: [s.name, d.name, d.type, d.records ?? ""] });
  fillTable("dds", dds.length ? dds : [{ cells: ["", "(none parsed)", "", ""] }]);
  const lines = [];
  for (const s of r.steps) lines.push(`${s.name.padEnd(8)} RC=${String(s.rc).padStart(4, "0")} ${s.status}${s.cond ? "  COND=" + s.cond : ""}`);
  for (const e of r.errors || []) lines.push(`L${e.line} ${e.code} ${e.message}`);
  lines.push(`MAXRC=${String(r.rc).padStart(4, "0")}  JOB ${r.status}`);
  for (const a of r.abends || []) lines.push(`ABEND ${a.code} in ${a.step}: ${a.kind}`);
  fillTable("lineage", (r.lineage || []).map((l) => ({ cells: [l.step, l.dd, l.dsn, l.resolved, l.disp, String(l.records), l.action] })));
  if (r.expansions && r.expansions.length) for (const x of r.expansions) lines.push(`PROC ${x.proc} expanded as ${x.call} (${Object.entries(x.params).map(([k, v]) => k + "=" + v).join(", ") || "no parameters"})`);
  $("rcs").textContent = lines.join("\n");
  $("console").textContent = r.steps.map((s) => (s.output ? `[${s.name}] ${s.output}` : "")).join("");
}

/* ---------- co-pilot ---------- */
function showCp(id) {
  for (const b of document.querySelectorAll("#cp-tabs .tab")) b.classList.toggle("active", b.dataset.pane === id);
  for (const p of document.querySelectorAll(".copilot .pane")) p.classList.toggle("active", p.id === id);
}

function showAnalysis(a, extra) {
  const pane = $("cp-analysis");
  pane.replaceChildren();
  const pre = el("pre", null, "out");
  if (!a) {
    pre.textContent = "NO FAULTS. SYSTEM NOMINAL.";
  } else {
    pre.appendChild(el("div", "*** " + a.title + " ***", "title-bad"));
    pre.appendChild(document.createTextNode("\n" + a.lines.join("\n") + "\n"));
    if (a.fix) pre.appendChild(el("span", "\nSUGGESTED FIX: " + a.fix, "warn"));
    if (extra && extra.trace && extra.trace.length) {
      pre.appendChild(el("div", "\nSTACK TRACE (innermost first)", "trace-frame"));
      pre.appendChild(document.createTextNode(extra.trace.map((f, i) => `  #${i} ${f.name} called at line ${f.line}`).join("\n")));
    }
    if (extra && extra.text) pre.appendChild(document.createTextNode("\n\n" + extra.text));
  }
  pane.appendChild(pre);
}

function showNotes(notes, faultLine) {
  const box = $("line-notes");
  box.replaceChildren();
  for (const n of notes) {
    const row = el("div", null, "note-row" + (n.line === faultLine ? " fault" : ""));
    row.appendChild(el("span", String(n.line), "ln"));
    row.appendChild(el("span", n.text.trim(), "code"));
    row.appendChild(el("span", n.note, "note"));
    box.appendChild(row);
  }
  if (!notes.length) box.textContent = "NOTHING TO EXPLAIN.";
}

function showDiff(diff) {
  const v = $("diff-view");
  v.replaceChildren();
  if (!diff) { v.textContent = "NO PATCH YET."; return; }
  for (const line of diff.split("\n")) {
    v.appendChild(el("div", line || " ", line.startsWith("+") && !line.startsWith("+++") ? "diff-add" : line.startsWith("-") && !line.startsWith("---") ? "diff-del" : line.startsWith("@@") ? "diff-hunk" : ""));
  }
}

async function refreshExplain(useDump) {
  const data = await api("/api/explain", {
    lang: st.lang, source: $("code").value, dump_id: useDump ? st.dumpId : null, mode: st.mode,
  });
  // In Crew mode with no report yet, keep the instant offline analysis on screen instead of a "waiting" stub.
  if (data.analysis && !(data.mode === "crew" && !data.report)) showAnalysis(data.analysis, { trace: data.stack_trace, text: data.report });
  showNotes(data.line_notes || [], st.errLine);
  if (data.report) showReport(data.report);
  if (data.note) setStatus(data.note);
  return data;
}

function onFault(dumpId, explanation) {
  setDump(dumpId);
  if (explanation) showAnalysis(explanation);
  showCp("cp-analysis");
  guarded(loadDumps);
  if (dumpId) guarded(() => refreshExplain(true));
}

function setDump(id) {
  st.dumpId = id;
  st.repair = null;
  stopPoll();
  $("btn-repair").disabled = !id;
  $("btn-apply").disabled = true;
  $("repair-target").textContent = id ? "DUMP: " + id : "";
  if (!id) { showDiff(""); $("crew-log").textContent = "NO REPAIR REQUESTED."; }
}

/* ---------- 8086: server-side session ---------- */
function renderAsmState(state) {
  renderCpu(state);
  $("console").textContent = state.output;
  st.curLine = state.status === "faulted" ? null : state.line;
  st.errLine = state.fault ? state.fault.line : null;
  renderGutter();
  const next = state.instruction ? `NEXT L${state.line}: ${state.instruction}` : "NO MORE INSTRUCTIONS";
  if (state.status === "faulted") setStatus(`ABEND ${state.fault.abend} ${state.fault.kind} AT L${state.fault.line}: ${state.fault.message}`, true);
  else if (state.status === "halted") setStatus(`HALTED AFTER ${state.steps} STEPS` + (state.exit_code != null ? `, EXIT CODE ${state.exit_code}` : ""));
  else setStatus(`${state.status.toUpperCase()}  STEP ${state.steps}  ${next}`);
}

function applyAsmView(v) {
  if (!v.ok) {
    st.errLine = v.error.line;
    renderGutter();
    setStatus(`ASSEMBLER ERROR L${v.error.line}: ${v.error.message}`, true);
    showAnalysis(v.explanation);
    setDump(null);
    return false;
  }
  st.sid = v.session;
  renderAsmState(v.state);
  if (v.state.fault) onFault(v.dump_id, v.explanation);
  else if (st.dumpId) { setDump(null); showAnalysis(null); }
  return true;
}

async function loadAsm() {
  st.prev = null;
  const v = await api("/api/asm/load", { source: $("code").value });
  st.loaded = v.ok ? $("code").value : null;
  if (!v.ok) st.sid = null;
  return applyAsmView(v);
}

async function ensureAsm() {
  return !st.sid || st.loaded !== $("code").value ? loadAsm() : true;
}

/* ---------- other languages: run once, replay the unified trace ---------- */
async function runTrace(persist) {
  const r = await api("/api/run", { lang: st.lang, source: $("code").value, persist, datasets: st.datasets || undefined });
  st.run = r;
  st.loaded = $("code").value;
  if (r.fault && r.dump_id) onFault(r.dump_id, r.explanation);
  else if (r.fault) showAnalysis(r.explanation);
  else if (st.dumpId) { setDump(null); showAnalysis(null); }
  return r;
}

function renderTraceAt(i) {
  const r = st.run, t = r.trace;
  st.idx = i;
  if (i < 0) {
    renderEmptyInspector();
    st.curLine = st.errLine = null;
    renderGutter();
    setStatus(`LOADED: ${r.steps} STATEMENT(S) RECORDED. PRESS STEP OR RUN.`);
    return;
  }
  const last = i >= t.length - 1;
  const e = t[Math.min(i, t.length - 1)];
  const state = last ? r.state : e.state || r.state;
  if (kindOf(st.lang) === "cpu") renderCpu(state); else renderVars(state);
  renderDatasets(last ? r.datasets : null);
  $("console").textContent = last ? r.output : t.slice(0, i + 1).map((x) => x.output).join("");
  st.curLine = last ? null : e.line;
  st.errLine = last && r.fault ? r.fault.line : null;
  renderGutter();
  if (last && r.fault) setStatus(`ABEND ${r.fault.abend} ${r.fault.kind} AT L${r.fault.line}: ${r.fault.message}`, true);
  else if (last) setStatus(`ENDED AFTER ${r.steps} STATEMENTS  CC=${r.cc}` + (r.exit_code != null ? `  EXIT CODE ${r.exit_code}` : ""));
  else setStatus(`STEP ${e.step}  L${e.line}: ${e.text}  CC=${e.cc}`);
}

async function traceLoad() {
  resetRun();
  st.prev = null;
  setDump(null);
  await runTrace(false);
  renderTraceAt(-1);
}

async function traceStep(n) {
  if (!st.run || st.loaded !== $("code").value) await traceLoad();
  const end = st.run.trace.length - 1;
  const to = Math.min(st.idx + n, end);
  renderTraceAt(to);
  if (to === end && st.run.fault && !st.dumpId) await runTrace(true);
}

async function traceRun() {
  await runTrace(true);
  st.prev = null;
  renderTraceAt(st.run.trace.length - 1);
}

/* ---------- JCL ---------- */
async function submitJob() {
  setStatus("SUBMITTING...");
  resetRun();
  const r = await api("/api/jcl/submit", { jcl: $("code").value });
  const log = [...r.log, ""];
  for (const s of r.steps) log.push(`  STEP ${s.name.padEnd(8)} ${s.pgm.padEnd(8)} ${s.status}${s.abend ? " " + s.abend : ""} RC=${String(s.rc).padStart(4, "0")}` + (s.output ? `\n    SYSOUT: ${s.output}` : ""));
  log.push("", `JOB ${r.job_id} ${r.name}: ${r.status}  MAXRC=${String(r.rc).padStart(4, "0")}`);
  $("job-log").textContent = log.join("\n");
  renderJob(r);
  const bad = r.status !== "COMPLETED";
  setStatus(`${r.job_id} ${r.status} RC=${String(r.rc).padStart(4, "0")}`, bad);
  st.errLine = r.errors.length ? r.errors[0].line : null;
  renderGutter();
  if (bad) onFault(r.dump_id, r.explanation);
  else { setDump(null); showAnalysis(null); }
  showBottom(bad ? "pane-dumps" : "pane-job");
  guarded(loadCatalog);
}

/* ---------- repair ---------- */
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

function stopPoll() {
  if (st.poll) clearInterval(st.poll);
  st.poll = null;
}

async function showRepair(r, animate) {
  const out = $("crew-log");
  out.replaceChildren();
  for (const e of r.log) {
    out.appendChild(el("div", `${e.ts} [${e.agent}] ${e.level}: ${e.msg}`, e.level === "WARN" ? "warn" : ""));
    if (animate) await sleep(150);
  }
  out.appendChild(el("div", `\n=== VERDICT: ${r.verdict} (${r.mode.toUpperCase()}) ===` + (r.note ? `\n${r.note}` : ""), r.verified ? "" : "bad"));
  showDiff(r.diff);
  st.repair = r;
  showReport(r.report);
  $("btn-apply").disabled = !r.patched;
  $("btn-apply").textContent = r.patched && !r.verified ? "APPLY (UNVERIFIED) & RE-RUN" : "APPLY PATCH & RE-RUN";
  showCp(r.patched ? "cp-diff" : "cp-log");
}

async function autoRepair() {
  if (!st.dumpId) { setStatus("NO CRASH DUMP TO REPAIR. RUN A FAILING JOB FIRST.", true); return; }
  stopPoll();
  $("btn-repair").disabled = true;
  showCp("cp-log");
  const id = st.dumpId;
  const r = await api("/api/repair", { dump_id: id, mode: st.mode });
  await showRepair(r, true);
  $("btn-repair").disabled = false;
  if (r.pending) {
    setStatus("WAITING FOR KIRO CREW OUTPUT IN jobs/patched/ ...");
    st.poll = setInterval(() => guarded(async () => {
      const s = await api("/api/crew/status/" + encodeURIComponent(id));
      if (s.status === "ready" || !s.enabled) {
        stopPoll();
        await showRepair(await api("/api/repair", { dump_id: id, mode: st.mode }), false);
        setStatus("KIRO CREW OUTPUT RECEIVED.");
      }
    }), 2500);
  }
}

async function runCurrent() {
  const k = kindOf(st.lang);
  if (k === "jcl") return submitJob();
  if (st.lang === "asm") {
    st.loaded = null;
    if (!(await ensureAsm())) return;
    return applyAsmView(await api(`/api/asm/${st.sid}/run`, {}));
  }
  return traceRun();
}

async function applyPatch() {
  const r = st.repair;
  if (!r || !r.patched) return;
  if (st.lang !== r.lang) setLang(r.lang);
  $("code").value = r.patched;
  st.buffers[r.lang] = r.patched;
  resetRun();
  setDump(null);
  setStatus("PATCH APPLIED. RE-RUNNING...");
  await runCurrent();
}


/* ---------- markdown report (DOM-built, never innerHTML) ---------- */
function inlineMd(text) {
  const frag = document.createDocumentFragment();
  for (const part of text.split(/(`[^`]+`|\*\*[^*]+\*\*)/)) {
    if (!part) continue;
    if (part.startsWith("`")) frag.appendChild(el("code", part.slice(1, -1)));
    else if (part.startsWith("**")) frag.appendChild(el("strong", part.slice(2, -2)));
    else frag.appendChild(document.createTextNode(part));
  }
  return frag;
}

function renderMd(md) {
  const root = document.createDocumentFragment();
  const lines = md.split("\n");
  let i = 0;
  while (i < lines.length) {
    const l = lines[i];
    let m;
    if (l.startsWith("```")) {
      const lang = l.slice(3).trim(), pre = el("pre");
      for (i++; i < lines.length && !lines[i].startsWith("```"); i++) {
        const cls = lang === "diff" ? (lines[i].startsWith("+") && !lines[i].startsWith("+++") ? "diff-add" : lines[i].startsWith("-") && !lines[i].startsWith("---") ? "diff-del" : lines[i].startsWith("@@") ? "diff-hunk" : "") : "";
        pre.appendChild(el("div", lines[i] || " ", cls));
      }
      i++;
      root.appendChild(pre);
    } else if ((m = l.match(/^(#{1,3})\s+(.*)$/))) {
      root.appendChild(el("h" + m[1].length, m[2]));
      i++;
    } else if (l.startsWith("|")) {
      const rows = [];
      for (; i < lines.length && lines[i].startsWith("|"); i++) if (!/^\|[-| ]+\|$/.test(lines[i])) rows.push(lines[i].replace(/^\||\|$/g, "").split(/(?<!\\)\|/).map((c) => c.trim().replace(/\\\|/g, "|")));
      const table = el("table");
      rows.forEach((r, k) => { const tr = el("tr"); r.forEach((c) => { const cell = el(k === 0 ? "th" : "td"); cell.appendChild(inlineMd(c)); tr.appendChild(cell); }); table.appendChild(tr); });
      root.appendChild(table);
    } else if (/^\s*(-|\d+\.)\s+/.test(l)) {
      const ordered = /^\s*\d+\./.test(l), list = el(ordered ? "ol" : "ul");
      for (; i < lines.length && /^\s*(-|\d+\.)\s+/.test(lines[i]); i++) { const li = el("li"); li.appendChild(inlineMd(lines[i].replace(/^\s*(-|\d+\.)\s+/, ""))); list.appendChild(li); }
      root.appendChild(list);
    } else if (l.trim()) {
      const p = el("p"); p.appendChild(inlineMd(l)); root.appendChild(p); i++;
    } else i++;
  }
  return root;
}

function showReport(md) {
  const box = $("report-view");
  box.replaceChildren();
  if (md) box.appendChild(renderMd(md)); else box.textContent = "NO REPORT YET. RUN AUTO-REPAIR.";
}

/* ---------- catalog ---------- */
async function loadCatalog() {
  const c = await api("/api/catalog");
  const rows = [];
  for (const g of c.gdgs) {
    if (!g.generations.length) rows.push({ cells: [g.base, "-", "(no generations)", "", ""] });
    for (const x of g.generations) rows.push({ cells: [g.base, "G" + String(x.gen).padStart(4, "0"), x.name, String(x.records), x.job] });
  }
  for (const d of c.datasets) rows.push({ cells: [d.name, "", "(cataloged dataset)", String(d.records), ""] });
  fillTable("catalog", rows);
}

/* ---------- haunted job gallery ---------- */
async function openGallery() {
  const list = $("gallery-list");
  if (!list.childElementCount) {
    for (const g of await api("/api/gallery")) {
      const card = el("div", null, "card");
      const h = el("h3");
      h.append(el("span", g.difficulty, "badge " + g.difficulty), el("span", ($("lang").querySelector(`option[value="${g.lang}"]`) || {}).textContent || g.lang, "badge"), g.title);
      const hint = el("p", "HINT: " + g.hint, "hint hidden");
      const bar = el("div", null, "controls");
      const load = el("button", "LOAD IN CRT");
      const hb = el("button", "HINT");
      hb.addEventListener("click", () => hint.classList.toggle("hidden"));
      load.addEventListener("click", () => { loadHaunted(g); show("gallery", false); });
      bar.append(load, hb);
      card.append(h, el("p", "LEARN: " + g.objective), hint, bar);
      list.appendChild(card);
    }
  }
  show("gallery", true);
}

function loadHaunted(g) {
  setLang(g.lang);
  $("code").value = g.source;
  st.buffers[g.lang] = g.source;
  st.datasets = g.datasets && Object.keys(g.datasets).length ? g.datasets : null;
  st.title = g.title;
  renderGutter();
  setStatus(`HAUNTED JOB LOADED: ${g.title} [${g.difficulty}]. RUN IT, THEN DEBUG.`);
  showCp("cp-analysis");
}

/* ---------- shareable dumps ---------- */
const share = { bundle: null, markdown: "", link: "" };

function download(name, text, type) {
  const a = el("a");
  a.href = URL.createObjectURL(new Blob([text], { type }));
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}

async function shareDump() {
  const r = await api("/api/share", { lang: st.lang, source: $("code").value, title: st.title || undefined, datasets: st.datasets || undefined });
  share.bundle = r.bundle;
  share.markdown = r.markdown;
  share.link = location.origin + location.pathname + r.hash;
  $("share-link").value = share.link;
  const f = r.bundle.fault;
  $("share-info").textContent = (f ? `${f.abend} ${f.kind} at line ${f.line}. ` : "Runs clean. ") + `Link is ${r.bytes} characters.`;
  $("share-preview").textContent = r.markdown.split("\n").slice(0, 14).join("\n");
  show("share-dlg", true);
  try { await navigator.clipboard.writeText(share.link); setStatus("PERMALINK COPIED TO THE CLIPBOARD."); } catch (_) { $("share-link").select(); setStatus("COPY THE LINK FROM THE SHARE PANEL."); }
}

async function openSharedLink() {
  const m = location.hash.match(/^#share=([\w-]+)$/);
  if (!m) return;
  const { bundle } = await api("/api/share/open", { token: m[1] });
  setLang(bundle.lang);
  $("code").value = bundle.source;
  st.buffers[bundle.lang] = bundle.source;
  st.datasets = bundle.datasets && Object.keys(bundle.datasets).length ? bundle.datasets : null;
  st.title = bundle.title || null;
  renderGutter();
  await runCurrent();
  const want = bundle.fault, got = st.run ? st.run.fault : null;
  setStatus(`SHARED DUMP OPENED${bundle.title ? ": " + bundle.title : ""}. ` + (want ? `EXPECTED ${want.abend} ${want.kind} AT LINE ${want.line}` : "EXPECTED A CLEAN RUN") +
    (got !== undefined && got !== null && want && got.kind === want.kind && got.line === want.line ? " - REPRODUCED EXACTLY." : "."), !!want);
}
/* ---------- dumps ---------- */
async function loadDumps() {
  const ul = $("dump-list");
  const list = await api("/api/dumps");
  ul.replaceChildren();
  for (const d of list) {
    const li = el("li", `${d.abend} ${d.kind} ${d.job}`);
    li.title = d.id;
    li.addEventListener("click", () => guarded(async () => {
      for (const x of ul.children) x.classList.remove("sel");
      li.classList.add("sel");
      $("dump-view").textContent = await api(`/api/dumps/${encodeURIComponent(d.id)}/text`);
      st.dumpId = d.id;
      $("btn-repair").disabled = false;
      $("repair-target").textContent = "DUMP: " + d.id;
    }));
    ul.appendChild(li);
  }
  if (!list.length) ul.appendChild(el("li", "(no dumps in jobs/failed)"));
}

function showBottom(id) {
  for (const b of document.querySelectorAll("#bottom-tabs .tab")) b.classList.toggle("active", b.dataset.pane === id);
  for (const p of document.querySelectorAll(".bottom .pane")) p.classList.toggle("active", p.id === id);
}

/* ---------- boot ---------- */
async function boot() {
  try {
    st.cfg = await api("/api/config");
  } catch (_) {
    st.cfg = { crew_enabled: false, languages: [] };
  }
  const langs = st.cfg.languages && st.cfg.languages.length ? st.cfg.languages : [{ id: "asm", label: "8086" }, { id: "jcl", label: "JCL" }];
  const sel = $("lang");
  for (const l of langs) { const o = el("option", l.label); o.value = l.id; sel.appendChild(o); }
  show("mode-toggle", !!st.cfg.crew_enabled); // Crew controls only exist when the backend says Crew is usable
  try { st.presets = await api("/api/presets"); } catch (_) { st.presets = []; }
  setLang("asm");

  sel.addEventListener("change", (e) => setLang(e.target.value));
  $("samples").addEventListener("change", (e) => { loadPreset(e.target.value); e.target.value = ""; });
  $("btn-buggy").addEventListener("click", () => {
    const p = st.presets.find((x) => x.lang === st.lang && x.buggy);
    if (p) loadPreset(p.name);
  });
  $("mode-offline").addEventListener("click", () => setMode("offline"));
  $("mode-crew").addEventListener("click", () => setMode("crew"));
  $("code").addEventListener("input", () => { st.errLine = null; renderGutter(); });
  $("code").addEventListener("scroll", () => { $("gutter").scrollTop = $("code").scrollTop; });

  const isAsm = () => st.lang === "asm";
  $("btn-load").addEventListener("click", () => guarded(() => (isAsm() ? loadAsm() : traceLoad())));
  $("btn-step").addEventListener("click", () => guarded(async () => (isAsm() ? (await ensureAsm()) && applyAsmView(await api(`/api/asm/${st.sid}/step`, { count: 1 })) : traceStep(1))));
  $("btn-step10").addEventListener("click", () => guarded(async () => (isAsm() ? (await ensureAsm()) && applyAsmView(await api(`/api/asm/${st.sid}/step`, { count: 10 })) : traceStep(10))));
  $("btn-run").addEventListener("click", () => guarded(async () => {
    if (isAsm()) { if (await ensureAsm()) applyAsmView(await api(`/api/asm/${st.sid}/run`, {})); } else await traceRun();
  }));
  $("btn-reset").addEventListener("click", () => guarded(async () => {
    st.prev = null;
    if (isAsm()) { if (!st.sid) return loadAsm(); return applyAsmView(await api(`/api/asm/${st.sid}/reset`, {})); }
    if (st.run) renderTraceAt(-1);
  }));
  $("btn-submit").addEventListener("click", () => guarded(submitJob));
  $("btn-explain").addEventListener("click", () => guarded(async () => { await refreshExplain(!!st.dumpId); showCp("cp-lines"); }));
  $("btn-repair").addEventListener("click", () => guarded(autoRepair));
  $("btn-apply").addEventListener("click", () => guarded(applyPatch));
  $("btn-refresh").addEventListener("click", () => guarded(loadDumps));
  $("btn-gallery").addEventListener("click", () => guarded(openGallery));
  $("gallery-close").addEventListener("click", () => show("gallery", false));
  $("btn-share").addEventListener("click", () => guarded(shareDump));
  $("share-close").addEventListener("click", () => show("share-dlg", false));
  $("share-copy").addEventListener("click", () => guarded(async () => { await navigator.clipboard.writeText(share.link); setStatus("PERMALINK COPIED."); }));
  $("share-json").addEventListener("click", () => share.bundle && download("necrospool-dump.json", JSON.stringify(share.bundle, null, 2), "application/json"));
  $("share-md").addEventListener("click", () => share.markdown && download("necrospool-dump.md", share.markdown, "text/markdown"));
  $("btn-catalog").addEventListener("click", () => guarded(loadCatalog));
  $("btn-catalog-reset").addEventListener("click", () => guarded(async () => { await api("/api/catalog/reset", {}); await loadCatalog(); }));
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") { show("gallery", false); show("share-dlg", false); } });
  for (const b of document.querySelectorAll("#cp-tabs .tab")) b.addEventListener("click", () => showCp(b.dataset.pane));
  for (const b of document.querySelectorAll("#bottom-tabs .tab")) b.addEventListener("click", () => showBottom(b.dataset.pane));
  guarded(loadDumps);
  guarded(loadCatalog);
  guarded(openSharedLink);
}

window.addEventListener("DOMContentLoaded", boot);
