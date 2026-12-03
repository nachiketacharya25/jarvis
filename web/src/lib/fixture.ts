// Dev-only fixtures (?fixture=comp|consent|empty): the approved comps' exact content as live state, so the
// build can be captured and measured against them. Never bundled into the production build's main path.
import type { AppState } from "./session";
import * as T from "./turns";
import type { SystemState } from "./types";

export const fixtureNow = Date.now();
const now = fixtureNow;
const ts = now / 1000;

const system: SystemState = {
  models: {
    fast: { id: "qwen3.5:4b", installed: true, available: true, resident: true, caps: ["chat", "tools"] },
    general: { id: "qwen3.5:9b", installed: true, available: true, resident: false, caps: ["chat", "tools"] },
    reasoning: { id: "qwen3.5:9b", installed: true, available: true, resident: false, caps: ["chat", "reasoning"] },
    embed: { id: "qwen3-embedding:0.6b", installed: true, available: true, resident: true, caps: ["embed"] },
  },
  free_ram_gb: 5.2,
  total_ram_gb: 16,
  daemon: { pid: 1, ts },
  active: [],
  permissions: [],
  jobs: [],
  notifications: [],
  personality: { humor: 80, sarcasm: 50, formality: 35, directness: 95, verbosity: 15, proactivity: 85 },
  clients: 1,
  time: ts,
};

function comp(t: T.Talk): T.Talk {
  t = T.addTurn(t, { rid: "f1", text: "What's in my ~/Downloads/Projects folder?", ts: ts - 90, now: now - 90_000 });
  t = T.event(t, { type: "intent", payload: { kind: "tool_use" }, request_id: "f1", ts }, false, now - 89_000);
  t = T.event(t, { type: "tool.call", payload: { tool: "fs_list", args: { path: "~/Downloads/Projects" } }, request_id: "f1", ts }, false, now - 88_000);
  t = T.event(t, { type: "tool.result", payload: { tool: "fs_list", args: { path: "~/Downloads/Projects" }, ok: true, ms: 6, level: 0, by: "policy", evidence: "3 entries" }, request_id: "f1", ts }, false, now - 88_000);
  t = T.chunk(t, "f1", "Three projects: JARVIS (changed today), portfolio-site and ml-notes. JARVIS is the busy one, with 41 files touched this week.");
  t = T.finish(t, { rid: "f1", ok: true, model: "qwen3.5:4b", latency_ms: 7400 }, now - 80_000);

  t = T.addTurn(t, { rid: "f2", text: "Summarise the PDFs that landed in Downloads this morning.", ts: ts - 12, now: now - 12_000 });
  t = T.event(t, { type: "intent", payload: { kind: "planning" }, request_id: "f2", ts }, false, now - 11_000);
  t = T.event(t, { type: "plan.decision", payload: { path: "planned" }, request_id: "f2", ts }, false, now - 11_000);
  t = T.event(t, { type: "plan.created", payload: { steps: [
    { id: "s1", description: "Find PDFs added to ~/Downloads since this morning", agent: "research" },
    { id: "s2", description: "Read and summarise each PDF", agent: "document" },
  ] }, request_id: "f2", ts }, false, now - 10_000);
  t = T.event(t, { type: "plan.step.started", payload: { step: "s1", description: "Find PDFs added to ~/Downloads since this morning" }, request_id: "f2", ts }, false, now - 9_000);
  t = T.event(t, { type: "tool.call", payload: { tool: "fs_search", args: { path: "~/Downloads", glob: "*.pdf" } }, request_id: "f2", ts }, false, now - 8_000);
  t = T.event(t, { type: "tool.result", payload: { tool: "fs_search", args: { path: "~/Downloads", glob: "*.pdf" }, ok: true, ms: 14, level: 0, by: "policy", evidence: "2 files" }, request_id: "f2", ts }, false, now - 8_000);
  t = T.event(t, { type: "plan.step.done", payload: { step: "s1" }, request_id: "f2", ts }, false, now - 7_000);
  t = T.event(t, { type: "plan.step.started", payload: { step: "s2", description: "Read and summarise each PDF" }, request_id: "f2", ts }, false, now - 6_000);
  t = T.chunk(t, "f2", "Two PDFs came in since 9:12. Reading the lease draft now");
  t = T.event(t, { type: "tool.call", payload: { tool: "document_read", args: { path: "~/Downloads/lease-draft.pdf" } }, request_id: "f2", ts }, false, now - 3_100);
  return t;
}

function consent(t: T.Talk): T.Talk {
  t = T.addTurn(t, { rid: "c1", text: "Move the old invoices on my Desktop to the Trash.", ts: ts - 20, now: now - 20_000 });
  t = T.event(t, { type: "intent", payload: { kind: "tool_use" }, request_id: "c1", ts }, false, now - 19_000);
  t = T.chunk(t, "c1", "Found 4 invoices from 2023. Moving them needs your OK.");
  t = T.event(t, { type: "tool.call", payload: { tool: "fs_trash", args: { path: "~/Desktop/invoice-2023-*.pdf" } }, request_id: "c1", ts }, false, now - 2_000);
  return T.promptOpen(t, { id: "p1", request_id: "c1", kind: "tool", tool: "fs_trash", level: 3, reason: "fs_trash is level 3 (confirm)", args: { path: "~/Desktop/invoice-2023-*.pdf" }, timeout_s: 120 }, now - 2_000);
}

export function loadFixture(s: AppState, name: string): AppState {
  const talk = name === "comp" ? comp(T.emptyTalk) : name === "consent" ? consent(T.emptyTalk) : T.emptyTalk;
  return {
    ...s,
    link: "open",
    talk,
    system,
    notices: [
      { id: "n1", title: "lease-draft.pdf landed in Downloads", status: "delivered", priority: "normal", reason: "new document", ts: ts - 3600, action: { request: "Summarise ~/Downloads/lease-draft.pdf" } },
      { id: "n2", title: "Stretch", status: "delivered", priority: "normal", reason: "your reminder", ts: ts - 1800 },
    ],
    jobs: [{ id: "j1", name: "Weekday plan", schedule: "weekdays 09:00", status: "active", next_run: ts + 3600 * 14, last_status: "ok" }],
    runs: [],
  };
}
