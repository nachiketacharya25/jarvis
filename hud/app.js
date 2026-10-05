// NACH HUD — a pure client of NACH Core (REST + one WebSocket). No intelligence lives here:
// it renders what Core reports, and sends what the user says.

const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const h = (tag, attrs = {}, ...kids) => {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v == null || v === false) continue;
    if (k === "class") el.className = v;
    else if (k === "text") el.textContent = v;
    else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else el.setAttribute(k, v === true ? "" : v);
  }
  for (const kid of kids.flat()) if (kid != null) el.append(kid.nodeType ? kid : document.createTextNode(String(kid)));
  return el;
};
const icon = (id, cls = "") => {
  const s = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  s.setAttribute("aria-hidden", "true"); if (cls) s.setAttribute("class", cls);
  const u = document.createElementNS("http://www.w3.org/2000/svg", "use"); u.setAttribute("href", `#${id}`); s.append(u);
  return s;
};
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const clock = (ts) => new Date(ts * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
const when = (ts) => {
  if (!ts) return "—";
  const d = new Date(ts * 1000), now = new Date();
  const same = d.toDateString() === now.toDateString();
  return same ? clock(ts) : d.toLocaleDateString([], { weekday: "short", day: "numeric", month: "short" }) + " " + clock(ts);
};
const secs = (ms) => (ms < 1000 ? `${Math.round(ms)} ms` : `${(ms / 1000).toFixed(ms < 10000 ? 1 : 0)} s`);
const announce = (msg, urgent = false) => { const el = $(urgent ? "#announce-urgent" : "#announce"); el.textContent = ""; requestAnimationFrame(() => (el.textContent = msg)); };
const BACKGROUND = new Set(["schedule", "event"]);
// what a prompting tool would do, in the user's words (others fall back to the tool name)
const ACT = { fs_write: "write a file", fs_trash: "move something to the Trash", shell_run: "run a command", app_quit: "quit an app",
  app_script: "script an app", gui_click: "click on your screen", gui_key: "press keys in the front app", gui_type: "type into the front app",
  camera_capture: "take a photo with the camera", memory_forget: "forget a memory", schedule_task: "schedule background work",
  vault_write_note: "write a vault note", browser_click: "click in the browser", browser_type: "type in the browser", web_fetch: "fetch a web page" };
const LEVEL = ["observe", "suggest", "safe", "confirm", "workflow", "restricted"];

// ------------------------------------------------------------------ API
async function api(path, opts = {}) {
  const r = await fetch(path, { credentials: "same-origin", ...opts, headers: { "content-type": "application/json", ...(opts.headers || {}) } });
  if (r.status === 401) { unpaired(); throw new Error("unpaired"); }
  if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || r.statusText);
  return r.json();
}
function unpaired() {
  $("#entries").replaceChildren(h("p", { class: "entry failed" }, "This device isn't paired. On your Mac run “nach pair” and open the link."));
}

// ------------------------------------------------------------------ light markdown (escaped first)
function md(src) {
  const blocks = [];
  let text = esc(src).replace(/```(\w*)\n?([\s\S]*?)```/g, (_, l, code) => { blocks.push(`<pre><code>${code.replace(/\n$/, "")}</code></pre>`); return `\u0000${blocks.length - 1}\u0000`; });
  const inline = (s) => s
    .replace(/`([^`]+)`/g, "<code>$1</code>")
    .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
    .replace(/(^|[^*])\*([^*\n]+)\*/g, "$1<em>$2</em>")
    .replace(/\[([^\]]+)\]\((https?:\/\/[^)\s]+)\)/g, '<a href="$2" target="_blank" rel="noopener">$1</a>');
  const out = [];
  for (const para of text.split(/\n{2,}/)) {
    const lines = para.split("\n");
    if (/^\u0000\d+\u0000$/.test(para.trim())) { out.push(blocks[+para.trim().slice(1, -1)]); continue; }
    if (lines.every((l) => /^\s*[-*•]\s+/.test(l))) { out.push("<ul>" + lines.map((l) => `<li>${inline(l.replace(/^\s*[-*•]\s+/, ""))}</li>`).join("") + "</ul>"); continue; }
    if (lines.every((l) => /^\s*\d+[.)]\s+/.test(l))) { out.push("<ol>" + lines.map((l) => `<li>${inline(l.replace(/^\s*\d+[.)]\s+/, ""))}</li>`).join("") + "</ol>"); continue; }
    out.push(`<p>${inline(para.replace(/^#{1,6}\s+/gm, "")).replace(/\n/g, "<br>")}</p>`);
  }
  return out.join("").replace(/\u0000(\d+)\u0000/g, (_, i) => blocks[+i]);
}

// ------------------------------------------------------------------ entries
const entries = new Map();        // rid -> entry
const byClient = new Map();       // client id -> entry (before the server assigns a request id)
const entriesEl = $("#entries");

function headwordOf(text) {
  const first = String(text || "").trim().split("\n")[0];
  return first.length > 120 ? first.slice(0, 117).trimEnd() + "…" : first;
}

function makeEntry({ rid = null, cid = null, text, channel = "chat", ts = Date.now() / 1000, replay = false }) {
  const e = { rid, cid, text, channel, ts, raw: "", done: false, started: performance.now(), tools: new Map(), steps: new Map(), replay };
  const head = headwordOf(text);
  e.el = h("article", { class: "entry", id: rid ? `e-${rid}` : null, "aria-labelledby": null });
  e.hw = h("h2", { class: "headword" }, head);
  e.cite = text.trim() !== head ? h("p", { class: "citation" }, text.trim()) : null;
  e.gram = h("p", { class: "gram" }, h("span", {}, `asked ${clock(ts)}`), channel !== "chat" ? h("span", {}, `by ${channel}`) : null);
  e.working = h("p", { class: "working", hidden: replay }, h("span", { class: "what" }, "Reading the request"), h("span", { class: "elapsed num" }, ""));
  e.def = h("div", { class: "definition" });
  e.senses = h("ol", { class: "senses", "aria-label": "Plan" });
  e.app = h("ul", { class: "apparatus", "aria-label": "What NACH did" });
  e.see = h("p", { class: "see-also" });
  e.errata = h("p", { class: "errata" });
  e.el.append(e.hw, e.cite || "", e.gram, e.working, e.def, e.senses, e.app, e.see, e.errata);
  entriesEl.append(e.el);
  if (rid) entries.set(rid, e);
  if (cid) byClient.set(cid, e);
  $("#front-matter").hidden = true;
  indexAdd(e);
  observeEntry(e);
  return e;
}

function bindRid(e, rid) {
  e.rid = rid; e.el.id = `e-${rid}`; entries.set(rid, e);
  if (e.idx) e.idx.querySelector("a").href = `#e-${rid}`;
}

let renderQueued = new Set();
function renderDef(e) {
  renderQueued.add(e);
  if (renderQueued.size > 1) return;
  requestAnimationFrame(() => {
    for (const x of renderQueued) {
      x.def.innerHTML = md(x.raw);
      if (!x.done && x.raw) x.def.lastElementChild?.append(h("span", { class: "caret", "aria-hidden": "true" }));
    }
    renderQueued = new Set();
    stickToBottom();
  });
}

function setWorking(e, what) {
  if (!e || e.done || e.replay) return;
  e.working.hidden = false;
  e.working.querySelector(".what").textContent = what;
}

function finish(e, { ok = true, text, error, model, latency_ms }) {
  e.done = true;
  e.working.hidden = true;
  if (text != null && text !== "") e.raw = text;
  if (!ok) { e.el.classList.add("failed"); e.raw = e.raw || `Couldn't answer: ${error || "unknown error"}`; }
  e.def.innerHTML = md(e.raw);
  if (model || latency_ms) {
    if (model) e.gram.append(h("span", {}, model));
    if (latency_ms) e.gram.append(h("span", { class: "num" }, secs(latency_ms)));
  }
  e.idx?.querySelector("a").classList.remove("live");
  if (!e.replay) announce(`NACH: ${e.raw.slice(0, 220)}`);
  updateGuide();
}

function apparatusLine(e, p, replay) {
  const ok = p.ok;
  const li = h("li", { class: (ok ? "ok" : "fail") + (replay ? "" : " set") },
    icon(ok ? "i-tick" : "i-cross", "mark"),
    h("div", {},
      h("span", { class: "tool" }, p.tool), h("span", { class: "lvl" }, `level ${p.level} · ${p.by || "policy"}`),
      h("div", { class: "ev" }, ok ? (p.evidence || "done") : `${(p.failure || "failed").replace(/_/g, " ")}: ${p.error || ""}`),
      Object.keys(p.args || {}).length ? h("div", { class: "args" }, JSON.stringify(p.args).slice(0, 220)) : null,
      h("span", { class: "dur", style: `width:${Math.min(100, 4 + Math.log10(1 + (p.ms || 0)) * 22)}%`, title: secs(p.ms || 0) })));
  e.app.append(li);
}

function setSenses(e, steps, replanned = false) {
  for (const s of steps) {
    if (e.steps.has(s.id)) continue;
    const li = h("li", { "data-state": "pending", "data-step": s.id },
      h("span", {}, h("span", { class: "s-text" }, s.description), h("span", { class: "s-agent" }, s.agent), h("span", { class: "s-note" })));
    e.steps.set(s.id, li); e.senses.append(li);
  }
}

// ------------------------------------------------------------------ index + guide words
function indexAdd(e) {
  const a = h("a", { href: e.rid ? `#e-${e.rid}` : "#", class: e.replay ? "" : "live", title: e.text }, headwordOf(e.text));
  a.addEventListener("click", (ev) => { ev.preventDefault(); e.el.scrollIntoView({ behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth", block: "start" }); });
  e.idx = h("li", {}, a);
  $("#index-list").append(e.idx);
  $("#index-empty").hidden = true;
}

const inView = new Set();
const io = new IntersectionObserver((items) => {
  for (const it of items) it.isIntersecting ? inView.add(it.target) : inView.delete(it.target);
  updateGuide();
}, { rootMargin: "-120px 0px -160px 0px" });
function observeEntry(e) { io.observe(e.el); }
function updateGuide() {
  const visible = $$(".entry", entriesEl).filter((el) => inView.has(el));
  const short = (el) => { const t = el?.querySelector(".headword")?.textContent || ""; const w = t.split(/\s+/); return w.slice(0, 4).join(" ") + (w.length > 4 ? "…" : ""); };
  $("#guide-first").textContent = visible.length ? short(visible[0]) : "";
  $("#guide-last").textContent = visible.length > 1 ? short(visible.at(-1)) : "";
  $$("#index-list a").forEach((a) => a.removeAttribute("aria-current"));
  const first = [...entries.values()].find((x) => x.el === visible[0]);
  first?.idx?.querySelector("a").setAttribute("aria-current", "true");
}
function stickToBottom() {
  const nearBottom = window.innerHeight + window.scrollY > document.body.scrollHeight - 260;
  if (nearBottom) window.scrollTo({ top: document.body.scrollHeight });
}

// ------------------------------------------------------------------ the At work plate
const work = new Map();
function workRow(key, what, detail, state, ms = null) {
  let row = work.get(key);
  if (!row) {
    row = { el: h("li", {}, h("span", { class: "st" }), h("span", { class: "what" }), h("span", { class: "t num" })), started: performance.now() };
    work.set(key, row);
    $("#work-rows").prepend(row.el);
    while ($("#work-rows").children.length > 9) { const last = $("#work-rows").lastElementChild; for (const [k, v] of work) if (v.el === last) work.delete(k); last.remove(); }
  }
  row.el.dataset.state = state;
  const w = row.el.querySelector(".what"); w.textContent = what; if (detail) w.append(h("small", {}, detail));
  row.el.querySelector(".t").textContent = state === "running" ? "" : secs(ms ?? performance.now() - row.started);
  $("#work-empty").hidden = work.size > 0;
}

// ------------------------------------------------------------------ consent plates
const prompts = new Map();
function consentPlate(p) {
  if (prompts.has(p.id)) return;
  const e = entries.get(p.request_id);
  const what = p.kind === "plan" ? (p.summary ? `Run this plan: ${p.summary}?` : "Run this plan?") : `Allow NACH to ${ACT[p.tool] || p.tool.replace(/_/g, " ")}?`;
  const plate = h("section", { class: "plate consent", "data-level": p.level, role: "group", "aria-label": `Permission needed: ${what}` },
    h("h3", {}, what),
    h("p", { class: "c-level" }, `Level ${p.level}, ${LEVEL[p.level] || ""} · `, h("span", { class: "c-timer" })),
    h("p", { class: "c-why" }, p.reason),
    p.kind !== "plan" && Object.keys(p.args || {}).length ? h("pre", { class: "c-args" }, JSON.stringify(p.args, null, 2).slice(0, 1200)) : null,
    h("div", { class: "c-actions" },
      h("button", { class: "btn-primary", type: "button", onclick: () => answer(p.id, "once") }, "Allow once"),
      p.level === 3 && p.kind === "tool" ? h("button", { class: "btn", type: "button", onclick: () => answer(p.id, "session") }, "Allow for this session") : null,
      h("button", { class: "btn-quiet btn-danger", type: "button", onclick: () => answer(p.id, "deny") }, "Deny")));
  const deadline = performance.now() + (p.timeout_s || 120) * 1000;
  const tick = setInterval(() => { const left = Math.max(0, Math.round((deadline - performance.now()) / 1000)); plate.querySelector(".c-timer").textContent = `denies in ${left} s`; if (!left) clearInterval(tick); }, 500);
  prompts.set(p.id, { plate, tick });
  if (e) { e.el.insertBefore(plate, e.app); setWorking(e, "Waiting for your permission"); }
  else entriesEl.append(plate);
  requestAnimationFrame(() => plate.scrollIntoView({ block: "center", behavior: "smooth" }));
  announce(`NACH needs your permission: ${what}. ${p.reason}`, true);
}
function answer(id, value) { send({ type: "permission", id, answer: value }); }
function resolvePrompt(id, value) {
  const pr = prompts.get(id); if (!pr) return;
  clearInterval(pr.tick);
  pr.plate.classList.add("resolved");
  pr.plate.querySelector(".c-level").textContent = value === "deny" ? "You denied this" : value === "session" ? "Allowed for this session" : "Allowed once";
  pr.plate.querySelector(".c-actions").remove();
  pr.plate.querySelector(".c-args")?.remove();
  prompts.delete(id);
}

// ------------------------------------------------------------------ events from Core
function onEvent(ev, replay = false) {
  const { type, payload: p = {}, request_id: rid } = ev;
  let e = entries.get(rid);
  if (type === "request.received") {
    if (!e && !BACKGROUND.has(p.channel) && !replay) e = makeEntry({ rid, text: p.text, channel: p.channel, ts: ev.ts });
    if (BACKGROUND.has(p.channel)) workRow(`req:${rid}`, p.channel === "schedule" ? "Scheduled job" : "Event handler", p.text.slice(0, 60), "running");
    return;
  }
  if (type.startsWith("notify.")) return refreshNotices();
  if (type.startsWith("job.")) { refreshJobs(); if (type !== "job.started") workRow(`job:${p.job}`, p.name || "job", type.slice(4), type === "job.ok" ? "ok" : "failed"); return; }
  if (type === "agent.started") workRow(`ag:${rid}:${p.agent}`, `${p.agent} agent`, p.model, "running");
  if (type === "agent.done") workRow(`ag:${rid}:${p.agent}`, `${p.agent} agent`, p.ok ? "done" : "failed", p.ok ? "ok" : "failed");
  if (type === "tool.call") workRow(`tl:${rid}:${p.tool}:${JSON.stringify(p.args)}`, p.tool, Object.values(p.args || {})[0]?.toString().slice(0, 40), "running");
  if (type === "tool.result") workRow(`tl:${rid}:${p.tool}:${JSON.stringify(p.args)}`, p.tool, p.ok ? "ok" : (p.failure || "failed").replace(/_/g, " "), p.ok ? "ok" : "failed", p.ms);
  if (type === "request.done" || type === "request.failed") work.get(`req:${rid}`) && workRow(`req:${rid}`, "Background request", type === "request.done" ? "done" : "failed", type === "request.done" ? "ok" : "failed");
  if (!e) return;
  switch (type) {
    case "intent": e.gram.append(h("span", {}, p.kind.replace("_", " "))); setWorking(e, "Choosing how to answer"); break;
    case "memory.recall": if (p.hits?.length) { e.see.replaceChildren(h("b", {}, "See also "), p.hits.slice(0, 3).map((x) => `“${x.content}”`).join(" · ")); } break;
    case "plan.decision": setWorking(e, p.path === "planned" ? "Drawing up a plan" : p.path === "tools" ? "Working it out" : "Answering"); break;
    case "route": setWorking(e, `Answering on ${p.candidates?.[0]}`); break;
    case "agent.started": setWorking(e, `${p.agent} agent on ${p.model}`); break;
    case "model.call": setWorking(e, p.tools ? `Thinking with ${p.model} (${p.tools} tools to hand)` : `Writing with ${p.model}`); break;
    case "tool.call": setWorking(e, `Running ${p.tool}`); break;
    case "tool.result": apparatusLine(e, p, replay); break;
    case "tool.retry": setWorking(e, `Retrying ${p.tool} after a temporary error`); break;
    case "memory.store": if (p.action && p.content) e.app.append(h("li", { class: "ok" + (replay ? "" : " set") }, icon("i-tick", "mark"), h("div", {}, h("span", { class: "tool" }, "noted"), h("span", { class: "lvl" }, p.kind), h("div", { class: "ev" }, p.content)))); break;
    case "plan.created": setSenses(e, p.steps); break;
    case "plan.replanned": setSenses(e, p.steps, true); break;
    case "plan.step.started": { const li = e.steps.get(p.step); if (li) li.dataset.state = "running"; setWorking(e, `Step: ${p.description}`); break; }
    case "plan.step.done": { const li = e.steps.get(p.step); if (li) { li.dataset.state = "done"; } break; }
    case "plan.step.failed": { const li = e.steps.get(p.step); if (li) { li.dataset.state = "failed"; li.querySelector(".s-note").textContent = p.reason; } break; }
    case "plan.done": for (const id of p.skipped || []) { const li = e.steps.get(id); if (li) li.dataset.state = "skipped"; } setWorking(e, "Summing up"); break;
    case "plan.rejected": e.errata.replaceChildren(h("span", { class: "label" }, "Not run"), "You declined the plan."); break;
    case "verify.warn": e.errata.replaceChildren(h("span", { class: "label" }, "Erratum"), p.problems.join("; ")); break;
    case "request.done": if (replay) finish(e, { ok: true, text: p.answer || e.raw, model: p.model, latency_ms: p.latency_ms }); else { e.model = p.model; e.latency = p.latency_ms; } break;
    case "request.failed": if (replay) finish(e, { ok: false, error: p.error }); break;
  }
}

// ------------------------------------------------------------------ socket
let ws, retry = 0, linkState = "down";
function setLink(state, label) { linkState = state; const el = $("#link-state"); el.dataset.state = state; el.querySelector(".label").textContent = label; }
function connect() {
  ws = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/ws`);
  ws.binaryType = "arraybuffer";
  setLink("down", retry ? "Reconnecting" : "Connecting");
  ws.onopen = () => { retry = 0; setLink("open", "Connected"); refreshAll(); };
  ws.onclose = (ev) => {
    if (ev.code === 4401) { setLink("down", "Not paired"); unpaired(); return; }
    setLink("down", "Offline, retrying");
    setTimeout(connect, Math.min(10000, 800 * 2 ** retry++));
  };
  ws.onmessage = (m) => {
    if (m.data instanceof ArrayBuffer) return voicePlay(m.data);
    const msg = JSON.parse(m.data);
    switch (msg.type) {
      case "hello": (msg.pending || []).forEach(consentPlate); break;
      case "event": onEvent(msg.event); break;
      case "chat.start": { const e = byClient.get(msg.client_id); if (e) bindRid(e, msg.rid); setLink("busy", "Working"); break; }
      case "chunk": { const e = entries.get(msg.rid); if (e) { e.raw += msg.delta; renderDef(e); } break; }
      case "final": { const e = entries.get(msg.rid); if (e) finish(e, { ...msg, model: msg.model || e.model, latency_ms: msg.latency_ms || e.latency }); if (!entries.size || [...entries.values()].every((x) => x.done)) setLink("open", "Connected"); break; }
      case "permission.pending": consentPlate(msg); break;
      case "permission.resolved": resolvePrompt(msg.id, msg.answer); break;
      default: if (msg.type?.startsWith("voice.")) voiceEvent(msg);
    }
  };
}
function send(obj) { if (ws?.readyState === 1) { ws.send(JSON.stringify(obj)); return true; } announce("Not connected to NACH. Retrying…", true); return false; }

// ------------------------------------------------------------------ composer
const ask = $("#ask"), composer = $("#composer");
let attachments = [];
function autosize() { ask.style.height = "auto"; ask.style.height = Math.min(ask.scrollHeight + 2, innerHeight * 0.4) + "px"; }
ask.addEventListener("input", autosize);
ask.addEventListener("keydown", (ev) => { if (ev.key === "Enter" && !ev.shiftKey && !ev.isComposing) { ev.preventDefault(); composer.requestSubmit(); } });
composer.addEventListener("submit", (ev) => {
  ev.preventDefault();
  const text = ask.value.trim();
  if (!text || attachments.some((a) => a.state === "uploading")) return;
  submit(text);
  ask.value = ""; autosize();
});
function submit(text) {
  const cid = Math.random().toString(36).slice(2);
  const atts = attachments.map(({ kind, data, name }) => ({ kind, data, name }));
  if (!send({ type: "chat", text, client_id: cid, session: "hud", attachments: atts })) return;
  makeEntry({ cid, text: text + (atts.length ? `\n[${atts.map((a) => a.name).join(", ")}]` : ""), channel: "chat" });
  attachments = []; renderAttachments();
  window.scrollTo({ top: document.body.scrollHeight });
}
$$(".example").forEach((b) => b.addEventListener("click", () => submit(b.textContent)));
$("#attach-btn").addEventListener("click", () => $("#file-input").click());
$("#file-input").addEventListener("change", (ev) => { [...ev.target.files].forEach(upload); ev.target.value = ""; });
composer.addEventListener("dragover", (ev) => { ev.preventDefault(); composer.classList.add("dragging"); });
composer.addEventListener("dragleave", () => composer.classList.remove("dragging"));
composer.addEventListener("drop", (ev) => { ev.preventDefault(); composer.classList.remove("dragging"); [...ev.dataTransfer.files].forEach(upload); });
async function upload(file) {
  const a = { name: file.name, state: "uploading" }; attachments.push(a); renderAttachments();
  const fd = new FormData(); fd.append("file", file);
  try {
    const r = await fetch("/api/upload", { method: "POST", body: fd, credentials: "same-origin" });
    if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || r.statusText);
    Object.assign(a, await r.json(), { state: "ready" });
  } catch (err) { attachments = attachments.filter((x) => x !== a); announce(`Couldn't attach ${file.name}: ${err.message}`, true); }
  renderAttachments();
}
function renderAttachments() {
  $("#attachments").replaceChildren(...attachments.map((a) => h("span", { class: "chip", "data-state": a.state }, a.state === "uploading" ? `${a.name} — uploading` : a.name,
    h("button", { type: "button", "aria-label": `Remove ${a.name}`, onclick: () => { attachments = attachments.filter((x) => x !== a); renderAttachments(); } }, icon("i-close")))));
}

// ------------------------------------------------------------------ plates (polled + pushed)
async function refreshSystem() {
  try {
    const s = await api("/api/state");
    const rows = [];
    for (const [k, m] of Object.entries(s.models)) {
      const cls = m.resident ? "resident" : m.installed ? "" : "missing";
      rows.push(h("dt", {}, k), h("dd", { class: cls, title: m.id }, m.resident ? "in memory" : m.installed ? "ready" : "missing", h("small", {}, m.id)));
    }
    rows.push(h("dt", {}, "background"), h("dd", {}, s.daemon ? "running" : "stopped"));
    rows.push(h("dt", {}, "other devices"), h("dd", {}, s.clients > 1 ? `${s.clients - 1} connected` : "none"));
    $("#system-readout").replaceChildren(...rows);
    const total = s.total_ram_gb || 16, free = s.free_ram_gb ?? 0, used = Math.max(0, Math.min(1, 1 - free / total));
    $("#ram-hatch").style.setProperty("--hatch-gap", `${(3 + (1 - used) * 13).toFixed(1)}px`);
    $("#ram-meter").setAttribute("aria-label", `Memory in use: ${Math.round(used * 100)} percent`);
    $("#ram-label").textContent = `Memory: ${free} GB free of ${total} GB · denser engraving, less room`;
    if (s.runtime_errors && Object.keys(s.runtime_errors).length) $("#ram-label").textContent = "Model runtime unreachable — is Ollama running?";
    personality = s.personality; renderSliders();
  } catch {}
}
async function refreshNotices() {
  try {
    const { notifications } = await api("/api/notifications");
    const items = notifications.slice(-8).reverse();
    $("#notice-rows").replaceChildren(...items.map((n) => h("li", { "data-status": n.status, "data-priority": n.priority },
      h("div", { class: "n-title" }, n.title),
      n.body ? h("p", { class: "n-body" }, n.body) : null,
      h("p", { class: "n-why" }, `${when(n.ts)} · ${n.status} — ${n.reason}`),
      n.action && !["accepted"].includes(n.status) ? h("div", { class: "n-act" }, h("button", { class: "btn", type: "button", onclick: () => acceptOffer(n.id) }, "Do it")) : null)));
    $("#notices-empty").hidden = items.length > 0;
  } catch {}
}
async function acceptOffer(id) {
  try { const r = await api(`/api/notifications/${id}/accept`, { method: "POST" }); location.hash = "#/"; submit(r.request); refreshNotices(); }
  catch (err) { announce(`Couldn't accept: ${err.message}`, true); }
}
async function refreshJobs() {
  try {
    const { jobs, runs } = await api("/api/jobs");
    const active = jobs.filter((j) => j.status === "active").sort((a, b) => (a.next_run || 0) - (b.next_run || 0));
    $("#job-rows").replaceChildren(...active.slice(0, 6).map((j) => h("li", {}, h("span", { class: "j-name", title: j.name }, j.name), h("span", { class: "j-when" }, when(j.next_run)))));
    $("#jobs-empty").hidden = active.length > 0;
    if (currentView === "jobs") renderJobsView(jobs, runs);
  } catch {}
}
function refreshAll() { refreshSystem(); refreshNotices(); refreshJobs(); if (currentView !== "talk") enterView(currentView); }
setInterval(() => { if (document.visibilityState === "visible" && currentView === "talk") refreshSystem(); }, 10000);
setInterval(() => { for (const e of entries.values()) if (!e.done && !e.replay) e.working.querySelector(".elapsed").textContent = secs(performance.now() - e.started); }, 500);

// ------------------------------------------------------------------ restore the session from the trace
async function restore() {
  try {
    const { requests } = await api("/api/requests?limit=40");
    const mine = requests.filter((r) => !BACKGROUND.has(r.channel) && r.status !== "running").reverse().slice(-14);
    for (const r of mine) {
      const e = makeEntry({ rid: r.id, text: r.text, channel: r.channel, ts: r.ts, replay: true });
      e.raw = r.answer || "";
    }
    await Promise.all(mine.slice(-8).map(async (r) => {
      try { const t = await api(`/api/trace/${r.id}`); for (const ev of t.events) onEvent(ev, true); } catch {}
    }));
    for (const e of entries.values()) if (!e.done) finish(e, { ok: true, text: e.raw });
    window.scrollTo({ top: document.body.scrollHeight });
  } catch {}
}

// ------------------------------------------------------------------ views
let currentView = "talk";
function route() {
  const v = (location.hash.match(/^#\/(\w+)/) || [, "talk"])[1];
  const view = ["talk", "trace", "memory", "jobs", "settings"].includes(v) ? v : "talk";
  if (location.hash.startsWith("#e-")) return;
  currentView = view;
  $$(".view").forEach((el) => (el.hidden = el.dataset.view !== view));
  $$("[data-view]").forEach((a) => a.tagName === "A" && (a.dataset.view === view ? a.setAttribute("aria-current", "page") : a.removeAttribute("aria-current")));
  closePlates();
  if (view === "talk") window.scrollTo({ top: document.body.scrollHeight }); else window.scrollTo({ top: 0 });
  enterView(view);
}
function enterView(view) {
  if (view === "trace") loadTrace();
  if (view === "memory") loadMemory();
  if (view === "jobs") refreshJobs();
  if (view === "settings") { refreshSystem(); loadPair(); }
}
addEventListener("hashchange", route);

// Trace
async function loadTrace(selected) {
  try {
    const [{ requests }, m, { audit }] = await Promise.all([api("/api/requests?limit=60"), api("/api/metrics"), api("/api/audit?limit=30")]);
    $("#trace-list").replaceChildren(...requests.map((r) => h("li", {}, h("a", { href: "#", "data-status": r.status, onclick: (ev) => { ev.preventDefault(); showTrace(r.id, ev.currentTarget); } },
      headwordOf(r.text).slice(0, 80), h("small", {}, `${when(r.ts)} · ${r.channel} · ${r.status}`, r.latency_ms ? h("span", { class: "nowrap" }, ` · ${secs(r.latency_ms)}`) : null)))));
    const rq = m.requests;
    $("#metrics-readout").replaceChildren(
      h("dt", {}, "answered"), h("dd", {}, rq.done), h("dt", {}, "failed"), h("dd", {}, rq.failed),
      h("dt", {}, "typical"), h("dd", {}, rq.p50_ms ? secs(rq.p50_ms) : "—"), h("dt", {}, "slowest 5%"), h("dd", {}, rq.p95_ms ? secs(rq.p95_ms) : "—"),
      h("dt", {}, "model fallbacks"), h("dd", {}, m.model_failures), h("dt", {}, "tool retries"), h("dd", {}, m.tool_retries),
      h("dt", {}, "permissions denied"), h("dd", {}, m.permission_denials),
      ...Object.entries(m.models).flatMap(([k, v]) => [h("dt", {}, k), h("dd", {}, `${v.calls} call${v.calls === 1 ? "" : "s"} · ${v.p50_ms ? secs(v.p50_ms) : "—"}`)]),
      h("dt", {}, "server memory"), h("dd", {}, m.process_rss_mb ? `${Math.round(m.process_rss_mb)} MB` : "—"));
    $("#audit-rows").replaceChildren(...audit.slice(-14).reverse().map((a) => h("li", {}, h("b", {}, a.tool), " ", h("span", { class: a.decision }, a.decision), ` · level ${a.level} · ${a.by} · ${when(a.ts)}`)));
    const first = selected || requests[0]?.id;
    if (first) showTrace(first, $("#trace-list a"));
  } catch {}
}
async function showTrace(rid, link) {
  $$("#trace-list a").forEach((a) => a.removeAttribute("aria-current")); link?.setAttribute("aria-current", "true");
  const t = await api(`/api/trace/${rid}`);
  const start = t.events[0]?.ts || 0;
  const req = t.events.find((e) => e.type === "request.received");
  $("#trace-detail").replaceChildren(
    h("h2", {}, headwordOf(req?.payload.text || rid)),
    h("p", { class: "gram" }, h("span", {}, when(start)), h("span", {}, req?.payload.channel || ""), h("span", { class: "num" }, rid)),
    h("ol", { class: "why" }, t.why.map((w) => h("li", {}, w))),
    h("table", { class: "timeline" }, h("caption", { class: "sr" }, "Every event for this request"),
      h("thead", {}, h("tr", {}, h("th", {}, "at"), h("th", {}, "event"), h("th", {}, "detail"))),
      h("tbody", {}, t.events.map((e) => { const full = JSON.stringify(e.payload); return h("tr", {}, h("td", {}, `+${secs((e.ts - start) * 1000)}`), h("td", {}, e.type),
        h("td", {}, full.length > 110 ? h("details", {}, h("summary", {}, full.slice(0, 110) + "…"), full) : full)); }))));
}

// Memory
let memKind = "";
async function loadMemory(q = $("#memory-q").value.trim()) {
  const url = q ? `/api/memory?q=${encodeURIComponent(q)}` : `/api/memory${memKind ? `?kind=${memKind}` : ""}`;
  try {
    const { memories } = await api(url);
    $("#memory-list").replaceChildren(...(memories.length ? memories.map((m) => {
      const forget = h("button", { class: "btn-quiet btn-danger", type: "button" }, "Forget");
      forget.addEventListener("click", async () => {
        if (forget.dataset.armed) { await api(`/api/memory/${m.id}`, { method: "DELETE" }); loadMemory(); announce("Forgotten."); return; }
        forget.dataset.armed = "1"; forget.textContent = "Confirm: forget for good"; setTimeout(() => { delete forget.dataset.armed; forget.textContent = "Forget"; }, 4000);
      });
      return h("div", { class: "g-entry" },
        h("div", { class: "g-head" }, m.key ? m.key.replace(/^[a-z]+:/, "") : m.kind, h("i", {}, m.kind)),
        h("p", { class: "g-body" }, m.content),
        h("p", { class: "g-meta" }, `${m.source || "—"} · confidence ${Math.round(m.confidence * 100)}% · ${m.privacy} · ${when(m.updated)}`),
        h("div", { class: "g-actions" }, forget));
    }) : [h("p", { class: "empty" }, q ? "Nothing in memory matches that." : "Nothing remembered of this kind yet.")]));
  } catch {}
}
$("#memory-search").addEventListener("submit", (ev) => { ev.preventDefault(); loadMemory(); });
let memTimer; $("#memory-q").addEventListener("input", () => { clearTimeout(memTimer); memTimer = setTimeout(() => loadMemory(), 350); });
$$("#kind-list button").forEach((b) => b.addEventListener("click", () => {
  $$("#kind-list button").forEach((x) => x.setAttribute("aria-pressed", "false")); b.setAttribute("aria-pressed", "true");
  memKind = b.dataset.kind; $("#memory-q").value = ""; loadMemory("");
}));

// Jobs
function renderJobsView(jobs, runs) {
  const act = (j, a, label) => h("button", { class: "btn-quiet" + (a === "cancel" ? " btn-danger" : ""), type: "button", onclick: async () => { await api(`/api/jobs/${j.id}/${a}`, { method: "POST" }); refreshJobs(); } }, label);
  $("#jobs-table tbody").replaceChildren(...(jobs.length ? jobs.map((j) => h("tr", {},
    h("td", {}, j.name), h("td", {}, j.schedule), h("td", { class: "num" }, j.status === "active" ? when(j.next_run) : j.status),
    h("td", {}, j.last_status || "—"), h("td", { class: "tools" }, (j.approved_tools || []).join(", ") || "notify only"),
    h("td", { class: "acts" }, j.status === "active" ? [act(j, "pause", "Pause"), act(j, "cancel", "Cancel")] : j.status === "paused" ? [act(j, "resume", "Resume"), act(j, "cancel", "Cancel")] : null))) :
    [h("tr", {}, h("td", { colspan: 6, class: "muted" }, "No jobs yet. Try: “remind me every weekday at 9 to plan the day”."))]));
  $("#runs-list").replaceChildren(...runs.slice(0, 25).map((r) => h("li", {}, h("span", { class: "num" }, when(r.started)), h("span", { class: "r-status", "data-s": r.status }, r.status), h("span", { class: "r-out", title: r.error || r.output }, r.error || r.output || "—"))));
}

// Settings
let personality = null;
const TRAIT_HINT = { humor: "How often a dry line shows up", sarcasm: "Deadpan edge, never at your expense", formality: "Friend to formal register",
  directness: "Softened to blunt", verbosity: "Terse to thorough", proactivity: "How readily NACH offers next steps and notices" };
function renderSliders() {
  const form = $("#personality-form");
  if (!personality || form.dataset.ready) return;
  form.dataset.ready = "1";
  form.replaceChildren(...Object.entries(personality).map(([k, v]) => h("div", { class: "slider" },
    h("label", { for: `tr-${k}` }, k), h("input", { type: "range", id: `tr-${k}`, name: k, min: 0, max: 100, step: 5, value: Math.round(v), oninput: (ev) => (ev.target.nextElementSibling.value = ev.target.value) }),
    h("output", { for: `tr-${k}` }, Math.round(v)), h("p", { class: "hint" }, TRAIT_HINT[k] || ""))),
    h("div", { class: "actions" }, h("button", { class: "btn-primary", type: "submit" }, "Save"), h("span", { class: "muted", id: "pers-status", role: "status" })));
}
$("#personality-form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const body = Object.fromEntries([...new FormData(ev.target)].map(([k, v]) => [k, +v]));
  try { await api("/api/personality", { method: "POST", body: JSON.stringify(body) }); $("#pers-status").textContent = "Saved. NACH sounds like this from the next reply."; }
  catch (err) { $("#pers-status").textContent = `Couldn't save: ${err.message}`; }
});
async function loadPair() {
  try { const q = await api("/api/pair-qr"); const fig = $("#pair-plate"); fig.innerHTML = q.svg; fig.append(h("figcaption", {}, q.url)); } catch {}
}
try { const saved = localStorage.getItem("nach.voiceMode"); if (saved) $(`input[name=voice-mode][value=${saved}]`).checked = true; } catch {}
$$("input[name=voice-mode]").forEach((r) => r.addEventListener("change", () => { try { localStorage.setItem("nach.voiceMode", r.value); } catch {} }));

// ------------------------------------------------------------------ plates drawer (phone)
function closePlates() { $("#plates").classList.remove("open"); $("#plates-toggle").setAttribute("aria-expanded", "false"); }
$("#plates-toggle").addEventListener("click", () => {
  if (currentView !== "talk") location.hash = "#/";
  const open = !$("#plates").classList.contains("open");
  $("#plates").classList.toggle("open", open); $("#plates-toggle").setAttribute("aria-expanded", String(open));
  if (open) { refreshSystem(); $("#plates-close").focus(); }
});
$("#plates-close").addEventListener("click", () => { closePlates(); $("#plates-toggle").focus(); });
addEventListener("keydown", (ev) => { if (ev.key === "Escape") closePlates(); if ((ev.metaKey || ev.ctrlKey) && ev.key === "k") { ev.preventDefault(); location.hash = "#/"; ask.focus(); } });

// ------------------------------------------------------------------ voice (browser mic → 16 kHz PCM frames over the socket)
const voice = { on: false, ctx: null, stream: null, node: null, queue: [], next: 0 };
const vbtn = $("#voice-btn");
if (!window.isSecureContext || !navigator.mediaDevices?.getUserMedia) {
  vbtn.disabled = true; vbtn.title = "Voice works on the Mac itself (localhost); browsers block the microphone over plain Wi-Fi.";
  $("#voice-label").textContent = "Voice on Mac only";
}
function voiceState(state, label) { vbtn.dataset.state = state; $("#voice-label").textContent = label; }
vbtn.addEventListener("click", () => (voice.on ? stopVoice() : startVoice()));
async function startVoice() {
  try {
    voice.stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1 } });
  } catch { announce("Microphone access was refused. Allow it in the browser to talk to NACH.", true); return; }
  voice.ctx = new AudioContext();
  await voice.ctx.audioWorklet.addModule("/hud/voice-worklet.js");
  const src = voice.ctx.createMediaStreamSource(voice.stream);
  voice.node = new AudioWorkletNode(voice.ctx, "pcm16k");
  voice.node.port.onmessage = (m) => { if (ws?.readyState === 1) ws.send(m.data); };
  src.connect(voice.node);
  const mode = $("input[name=voice-mode]:checked")?.value || "conversation";
  send({ type: "voice.start", mode });
  voice.on = true; vbtn.setAttribute("aria-pressed", "true"); voiceState("thinking", "Starting…");
}
function stopVoice() {
  send({ type: "voice.stop" });
  voice.stream?.getTracks().forEach((t) => t.stop()); voice.node?.disconnect(); voicePlayStop(); voice.ctx?.close();
  Object.assign(voice, { on: false, ctx: null, stream: null, node: null });
  vbtn.setAttribute("aria-pressed", "false"); voiceState("", "Speak");
}
function voiceEvent(msg) {
  switch (msg.type) {
    case "voice.ready": voiceState("listening", msg.mode === "wake" ? "Say “NACH…”" : "Listening"); announce("Listening."); break;
    case "voice.listening": voiceState("hearing", "Hearing you"); break;
    case "voice.heard": msg.text ? voiceState("thinking", "Thinking") : voiceState("listening", "Listening"); break;
    case "voice.ignored": voiceState("listening", "Say “NACH…”"); break;
    case "voice.speaking": voiceState("speaking", "Speaking — talk to interrupt"); break;
    case "voice.interrupted": voiceState("hearing", "Listening"); break;
    case "voice.stop": voicePlayStop(); voiceState("listening", "Listening"); break;
    case "voice.error": announce(`Voice problem: ${msg.error}`, true); voiceState("listening", "Listening"); break;
  }
}
async function voicePlay(buf) {
  if (!voice.ctx) return;
  const audio = await voice.ctx.decodeAudioData(buf.slice(0));
  const src = voice.ctx.createBufferSource(); src.buffer = audio; src.connect(voice.ctx.destination);
  const at = Math.max(voice.ctx.currentTime + 0.02, voice.next); src.start(at); voice.next = at + audio.duration;
  voice.queue.push(src); src.onended = () => { voice.queue = voice.queue.filter((x) => x !== src); if (!voice.queue.length && voice.on) voiceState("listening", "Listening"); };
}
function voicePlayStop() { for (const s of voice.queue) try { s.stop(); } catch {} voice.queue = []; voice.next = 0; }

// ------------------------------------------------------------------ boot
route();
restore().then(connect);
autosize();
