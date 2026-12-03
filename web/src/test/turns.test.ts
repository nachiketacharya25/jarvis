import { describe, expect, it } from "vitest";
import * as T from "../lib/turns";
import type { CoreEvent } from "../lib/types";

const ev = (type: string, payload: Record<string, unknown> = {}, rid = "r1"): CoreEvent => ({ type, payload, request_id: rid, ts: 1000 });

describe("turns reducer", () => {
  it("binds a local turn to Core's request id and streams the reply", () => {
    let t = T.addTurn(T.emptyTalk, { cid: "c1", text: "hello", now: 0 });
    t = T.bindRid(t, "c1", "r1");
    t = T.chunk(t, "r1", "Hi ");
    t = T.chunk(t, "r1", "there.");
    const turn = t.turns[t.byRid.r1];
    expect(turn.reply).toBe("Hi there.");
    expect(turn.done).toBe(false);
    t = T.finish(t, { rid: "r1", ok: true, model: "qwen3.5:4b", latency_ms: 900 });
    expect(t.turns[t.byRid.r1]).toMatchObject({ done: true, ok: true, model: "qwen3.5:4b", latencyMs: 900, doing: undefined });
  });

  it("tracks tools as line-form states and pairs results with their calls", () => {
    let t = T.addTurn(T.emptyTalk, { rid: "r1", text: "list", now: 0 });
    t = T.event(t, ev("tool.call", { tool: "fs_list", args: { path: "~" } }), false, 10);
    expect(t.turns[t.byRid.r1].tools[0]).toMatchObject({ tool: "fs_list", state: "running" });
    expect(t.turns[t.byRid.r1].doing).toBe("Running fs_list");
    t = T.event(t, ev("tool.result", { tool: "fs_list", args: { path: "~" }, ok: true, ms: 6, evidence: "3 entries" }), false, 20);
    expect(t.turns[t.byRid.r1].tools).toHaveLength(1);
    expect(t.turns[t.byRid.r1].tools[0]).toMatchObject({ state: "ok", ms: 6, evidence: "3 entries" });
    expect(T.runningTools(t)).toBe(0);
  });

  it("follows a plan's steps, including failures and skips", () => {
    let t = T.addTurn(T.emptyTalk, { rid: "r1", text: "plan", now: 0 });
    t = T.event(t, ev("plan.created", { steps: [{ id: "1", description: "a", agent: "research" }, { id: "2", description: "b", agent: "document" }, { id: "3", description: "c", agent: "data" }] }));
    t = T.event(t, ev("plan.step.started", { step: "1", description: "a" }));
    t = T.event(t, ev("plan.step.done", { step: "1" }));
    t = T.event(t, ev("plan.step.failed", { step: "2", reason: "no file" }));
    t = T.event(t, ev("plan.done", { skipped: ["3"] }));
    expect(t.turns[t.byRid.r1].steps.map((s) => s.state)).toEqual(["done", "failed", "skipped"]);
    expect(t.turns[t.byRid.r1].steps[1].note).toBe("no file");
    expect(t.turns[t.byRid.r1].doing).toBe("Summing up");
  });

  it("opens and resolves permission prompts against their turn", () => {
    let t = T.addTurn(T.emptyTalk, { rid: "r1", text: "trash it", now: 0 });
    t = T.promptOpen(t, { id: "p1", request_id: "r1", kind: "tool", tool: "fs_trash", level: 3, reason: "level 3", timeout_s: 120 }, 1000);
    expect(T.openPrompts(t)).toHaveLength(1);
    expect(t.prompts.p1.deadline).toBe(121_000);
    expect(t.turns[t.byRid.r1].doing).toBe("Waiting for your permission");
    t = T.promptResolved(t, "p1", "deny");
    expect(T.openPrompts(t)).toHaveLength(0);
    expect(t.prompts.p1.answer).toBe("deny");
    expect(T.promptResolved(t, "p1", "once")).toBe(t); // first answer wins
  });

  it("replays a finished request from the trace", () => {
    let t = T.addTurn(T.emptyTalk, { rid: "r1", text: "old", replay: true, now: 0 });
    t = T.event(t, ev("intent", { kind: "tool_use" }), true);
    t = T.event(t, ev("request.done", { answer: "done before", model: "m" }), true);
    expect(t.turns[t.byRid.r1]).toMatchObject({ reply: "done before", done: true, intent: "tool_use", replay: true });
    // replayed request.received never creates duplicates
    expect(T.event(t, ev("request.received", { text: "old", channel: "chat" }), true)).toBe(t);
  });

  it("records failures for the Core's brief error state", () => {
    let t = T.addTurn(T.emptyTalk, { rid: "r1", text: "x", now: 0 });
    t = T.finish(t, { rid: "r1", ok: false, error: "model down" }, 5000);
    expect(t.turns[t.byRid.r1]).toMatchObject({ ok: false, error: "model down" });
    expect(t.turns[t.byRid.r1].reply).toContain("model down");
    expect(t.lastError).toBe(5000);
  });

  it("keeps background work out of the conversation", () => {
    let t = T.event(T.emptyTalk, ev("request.received", { text: "summarise", channel: "schedule" }, "b1"));
    expect(t.order).toHaveLength(0);
    expect(T.runningBackground(t)).toHaveLength(1);
    t = T.event(t, ev("request.done", {}, "b1"));
    expect(T.runningBackground(t)).toHaveLength(0);
    // a request from another device appears as a turn
    t = T.event(t, ev("request.received", { text: "from phone", channel: "chat" }, "r9"));
    expect(t.order).toHaveLength(1);
  });
});
