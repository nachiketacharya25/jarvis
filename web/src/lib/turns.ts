// Pure reducer: NACH Core's events and stream chunks → the conversation the HUD shows.
// No intelligence here; every word of "what NACH is doing" comes from an event Core emitted.
import { BACKGROUND_CHANNELS } from "./format";
import type { CoreEvent, PermissionPrompt } from "./types";

export type ToolRun = {
  key: string;
  tool: string;
  args: Record<string, unknown>;
  state: "running" | "ok" | "failed";
  started: number;
  ms?: number;
  level?: number;
  by?: string;
  evidence?: string;
  failure?: string;
  error?: string;
};

export type Step = { id: string; description: string; agent: string; state: "pending" | "running" | "done" | "failed" | "skipped"; note?: string };

export type Turn = {
  key: string;
  rid: string | null;
  cid: string | null;
  text: string;
  channel: string;
  ts: number; // seconds since epoch (Core's clock)
  started: number; // ms since epoch, for the elapsed counter
  reply: string;
  done: boolean;
  ok: boolean;
  error?: string;
  doing?: string;
  intent?: string;
  model?: string;
  latencyMs?: number;
  path?: string;
  tools: ToolRun[];
  steps: Step[];
  recalled: string[];
  noted: { kind: string; content: string }[];
  banner?: { label: string; text: string };
  replay: boolean;
};

export type Prompt = PermissionPrompt & { deadline: number; answer?: "once" | "session" | "deny" };
export type Background = { rid: string; text: string; channel: string; started: number; state: "running" | "ok" | "failed" };

export type Talk = {
  order: string[];
  turns: Record<string, Turn>;
  byRid: Record<string, string>;
  byCid: Record<string, string>;
  prompts: Record<string, Prompt>;
  background: Record<string, Background>;
  lastError: number;
};

export const emptyTalk: Talk = { order: [], turns: {}, byRid: {}, byCid: {}, prompts: {}, background: {}, lastError: 0 };

const toolKey = (tool: string, args: unknown) => `${tool}:${JSON.stringify(args ?? {})}`;

export function addTurn(t: Talk, init: { rid?: string | null; cid?: string | null; text: string; channel?: string; ts?: number; replay?: boolean; now?: number }): Talk {
  const key = init.rid ? `r:${init.rid}` : `c:${init.cid}`;
  if (t.turns[key]) return t;
  const now = init.now ?? Date.now();
  const turn: Turn = {
    key, rid: init.rid ?? null, cid: init.cid ?? null, text: init.text, channel: init.channel ?? "chat",
    ts: init.ts ?? now / 1000, started: now, reply: "", done: !!init.replay, ok: true,
    doing: init.replay ? undefined : "Reading the request", tools: [], steps: [], recalled: [], noted: [], replay: !!init.replay,
  };
  return {
    ...t,
    order: [...t.order, key],
    turns: { ...t.turns, [key]: turn },
    byRid: init.rid ? { ...t.byRid, [init.rid]: key } : t.byRid,
    byCid: init.cid ? { ...t.byCid, [init.cid]: key } : t.byCid,
  };
}

function patch(t: Talk, rid: string | null | undefined, fn: (turn: Turn) => Turn): Talk {
  const key = rid ? t.byRid[rid] : undefined;
  const turn = key ? t.turns[key] : undefined;
  if (!key || !turn) return t;
  const next = fn(turn);
  return next === turn ? t : { ...t, turns: { ...t.turns, [key]: next } };
}

const doing = (turn: Turn, what: string): Turn => (turn.done || turn.replay ? turn : { ...turn, doing: what });

export function bindRid(t: Talk, cid: string, rid: string): Talk {
  const key = t.byCid[cid];
  if (!key || t.byRid[rid]) return t;
  return { ...t, byRid: { ...t.byRid, [rid]: key }, turns: { ...t.turns, [key]: { ...t.turns[key], rid } } };
}

export function chunk(t: Talk, rid: string, delta: string): Talk {
  return patch(t, rid, (turn) => ({ ...turn, reply: turn.reply + delta }));
}

export function finish(
  t: Talk,
  msg: { rid: string; ok?: boolean; text?: string | null; error?: string | null; model?: string | null; latency_ms?: number | null; intent?: string | null },
  now = Date.now(),
): Talk {
  const ok = msg.ok !== false;
  const next = patch(t, msg.rid, (turn) => ({
    ...turn,
    done: true,
    ok,
    doing: undefined,
    reply: msg.text ? msg.text : turn.reply || (ok ? "" : `I couldn't answer that: ${msg.error || "unknown error"}`),
    error: ok ? undefined : msg.error || "unknown error",
    model: msg.model || turn.model,
    latencyMs: msg.latency_ms ?? turn.latencyMs ?? now - turn.started,
    intent: turn.intent ?? msg.intent ?? undefined,
    tools: turn.tools.map((x) => (x.state === "running" ? { ...x, state: "failed", failure: "interrupted" } : x)),
  }));
  return ok ? next : { ...next, lastError: now };
}

export function event(t: Talk, ev: CoreEvent, replay = false, now = Date.now()): Talk {
  const p = ev.payload ?? {};
  const rid = ev.request_id ?? null;

  if (ev.type === "request.received") {
    if (!rid) return t;
    if (BACKGROUND_CHANNELS.has(p.channel)) {
      if (replay) return t;
      return { ...t, background: { ...t.background, [rid]: { rid, text: String(p.text ?? ""), channel: p.channel, started: now, state: "running" } } };
    }
    if (t.byRid[rid] || replay) return t;
    return addTurn(t, { rid, text: String(p.text ?? ""), channel: p.channel, ts: ev.ts, now });
  }

  if (rid && t.background[rid] && (ev.type === "request.done" || ev.type === "request.failed")) {
    const bg = { ...t.background[rid], state: ev.type === "request.done" ? "ok" : "failed" } as Background;
    return { ...t, background: { ...t.background, [rid]: bg } };
  }

  switch (ev.type) {
    case "intent":
      return patch(t, rid, (x) => doing({ ...x, intent: p.kind }, "Choosing how to answer"));
    case "memory.recall":
      return p.hits?.length ? patch(t, rid, (x) => ({ ...x, recalled: p.hits.slice(0, 3).map((h: { content: string }) => h.content) })) : t;
    case "plan.decision":
      return patch(t, rid, (x) => doing({ ...x, path: p.path }, p.path === "planned" ? "Drawing up a plan" : p.path === "tools" ? "Working it out" : "Answering"));
    case "route":
      return patch(t, rid, (x) => doing(x, `Answering on ${p.candidates?.[0] ?? "a model"}`));
    case "agent.started":
      return patch(t, rid, (x) => doing({ ...x, model: x.model ?? p.model }, `${p.agent} agent on ${p.model}`));
    case "model.call":
      return patch(t, rid, (x) => doing(x, p.tools ? `Thinking with ${p.id ?? p.model}` : `Writing with ${p.id ?? p.model}`));
    case "tool.call":
      return patch(t, rid, (x) => {
        const run: ToolRun = { key: toolKey(p.tool, p.args), tool: p.tool, args: p.args ?? {}, state: "running", started: now };
        return doing({ ...x, tools: [...x.tools, run] }, `Running ${p.tool}`);
      });
    case "tool.retry":
      return patch(t, rid, (x) => doing(x, `Retrying ${p.tool} after a temporary error`));
    case "tool.result":
      return patch(t, rid, (x) => {
        const key = toolKey(p.tool, p.args);
        let idx = -1;
        for (let i = x.tools.length - 1; i >= 0; i--) if (x.tools[i].key === key && x.tools[i].state === "running") { idx = i; break; }
        const res: ToolRun = {
          key, tool: p.tool, args: p.args ?? {}, state: p.ok ? "ok" : "failed", started: idx >= 0 ? x.tools[idx].started : now,
          ms: p.ms, level: p.level, by: p.by, evidence: p.evidence, failure: p.failure, error: p.error,
        };
        const tools = idx >= 0 ? x.tools.map((r, i) => (i === idx ? res : r)) : [...x.tools, res];
        return { ...x, tools };
      });
    case "memory.store":
      return p.action && p.content ? patch(t, rid, (x) => ({ ...x, noted: [...x.noted, { kind: p.kind, content: p.content }] })) : t;
    case "plan.created":
    case "plan.replanned":
      return patch(t, rid, (x) => {
        const have = new Set(x.steps.map((s) => s.id));
        const add = (p.steps ?? []).filter((s: { id: string }) => !have.has(s.id)).map((s: { id: string; description: string; agent: string }) => ({
          id: s.id, description: s.description, agent: s.agent, state: "pending" as const,
        }));
        return { ...x, steps: [...x.steps, ...add] };
      });
    case "plan.step.started":
      return patch(t, rid, (x) => doing({ ...x, steps: x.steps.map((s) => (s.id === p.step ? { ...s, state: "running" } : s)) }, `Step: ${p.description}`));
    case "plan.step.done":
      return patch(t, rid, (x) => ({ ...x, steps: x.steps.map((s) => (s.id === p.step ? { ...s, state: "done" } : s)) }));
    case "plan.step.failed":
      return patch(t, rid, (x) => ({ ...x, steps: x.steps.map((s) => (s.id === p.step ? { ...s, state: "failed", note: p.reason } : s)) }));
    case "plan.done":
      return patch(t, rid, (x) => doing({ ...x, steps: x.steps.map((s) => ((p.skipped ?? []).includes(s.id) ? { ...s, state: "skipped" } : s)) }, "Summing up"));
    case "plan.rejected":
      return patch(t, rid, (x) => ({ ...x, banner: { label: "Not run", text: "You declined the plan." } }));
    case "verify.warn":
      return patch(t, rid, (x) => ({ ...x, banner: { label: "Check", text: (p.problems ?? []).join("; ") } }));
    case "request.done":
      return replay
        ? finish(t, { rid: rid!, ok: true, text: p.answer, model: p.model, latency_ms: p.latency_ms }, now)
        : patch(t, rid, (x) => ({ ...x, model: p.model ?? x.model, latencyMs: p.latency_ms ?? x.latencyMs }));
    case "request.failed":
      return replay ? finish(t, { rid: rid!, ok: false, error: p.error }, now) : t;
  }
  return t;
}

export function promptOpen(t: Talk, p: PermissionPrompt, now = Date.now()): Talk {
  if (t.prompts[p.id]) return t;
  const withPrompt = { ...t, prompts: { ...t.prompts, [p.id]: { ...p, deadline: now + (p.timeout_s ?? 120) * 1000 } } };
  return patch(withPrompt, p.request_id, (x) => doing(x, "Waiting for your permission"));
}

export function promptResolved(t: Talk, id: string, answer: string): Talk {
  const pr = t.prompts[id];
  if (!pr || pr.answer) return t;
  const a = answer === "session" ? "session" : answer === "once" ? "once" : "deny";
  return { ...t, prompts: { ...t.prompts, [id]: { ...pr, answer: a } } };
}

export const openPrompts = (t: Talk) => Object.values(t.prompts).filter((p) => !p.answer);
export const promptsFor = (t: Talk, rid: string | null) => Object.values(t.prompts).filter((p) => p.request_id === rid);
export const liveTurns = (t: Talk) => t.order.map((k) => t.turns[k]).filter((x) => !x.done);
export const runningTools = (t: Talk) => liveTurns(t).reduce((n, x) => n + x.tools.filter((r) => r.state === "running").length, 0);
export const runningBackground = (t: Talk) => Object.values(t.background).filter((b) => b.state === "running");
