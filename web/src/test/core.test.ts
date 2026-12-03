import { describe, expect, it } from "vitest";
import { deriveMode, MODE_PARAMS, stillFrame, STILL_TIME, targets } from "../core/coreState";
import type { AppState } from "../lib/session";
import { spans } from "../lib/spans";
import * as T from "../lib/turns";

const base: AppState = {
  link: "open", talk: T.emptyTalk, system: null, notices: [], jobs: [], runs: [],
  voice: { state: "off", label: "", mode: "conversation", supported: true },
  announce: { text: "", urgent: false, n: 0 }, restored: true, fixture: false,
};
const withTurn = (fn: (t: T.Talk) => T.Talk) => ({ ...base, talk: fn(T.addTurn(T.emptyTalk, { rid: "r1", text: "x", now: 0 })) });

describe("Living Core state", () => {
  it("maps NACH's situation to the right presence", () => {
    expect(deriveMode(base)).toBe("idle");
    expect(deriveMode({ ...base, link: "down" })).toBe("offline");
    expect(deriveMode({ ...base, link: "unpaired" })).toBe("offline");
    expect(deriveMode(withTurn((t) => t))).toBe("thinking");
    expect(deriveMode(withTurn((t) => T.event(t, { type: "tool.call", payload: { tool: "fs_list", args: {} }, request_id: "r1", ts: 0 })))).toBe("acting");
    expect(deriveMode(withTurn((t) => T.promptOpen(t, { id: "p", request_id: "r1", kind: "tool", tool: "fs_trash", level: 3, reason: "" })))).toBe("needs");
    expect(deriveMode({ ...base, voice: { ...base.voice, state: "speaking" } })).toBe("speaking");
    expect(deriveMode({ ...base, voice: { ...base.voice, state: "hearing" } })).toBe("hearing");
    expect(deriveMode({ ...base, voice: { ...base.voice, state: "listening" } })).toBe("listening");
  });

  it("puts attention above everything except being offline", () => {
    const needs = withTurn((t) => T.promptOpen(t, { id: "p", request_id: "r1", kind: "tool", level: 3, reason: "" }));
    expect(deriveMode({ ...needs, voice: { ...base.voice, state: "speaking" } })).toBe("needs");
    expect(deriveMode({ ...needs, link: "down" })).toBe("offline");
  });

  it("shows an error only briefly, then returns to calm", () => {
    const failed = { ...base, talk: { ...T.emptyTalk, lastError: 10_000 } };
    expect(deriveMode(failed, 10_500)).toBe("error");
    expect(deriveMode(failed, 12_000)).toBe("idle");
  });

  it("holds one stable still frame per state under reduced motion", () => {
    for (const mode of Object.keys(MODE_PARAMS) as (keyof typeof MODE_PARAMS)[]) {
      const a = stillFrame(mode), b = stillFrame(mode);
      expect(a).toEqual(b);
      expect(a.time).toBe(STILL_TIME);
      expect(a.spin).toBe(0);
      expect(a.flow).toBe(0);
      expect(a.amber).toBe(MODE_PARAMS[mode].amber);
    }
    expect(stillFrame("needs").amber).toBe(1);
    expect(stillFrame("idle").bright).toBeLessThan(stillFrame("acting").bright);
  });

  it("gives each state its own silhouette, so a still frame still says which state NACH is in", () => {
    const shape = (m: keyof typeof MODE_PARAMS) => [MODE_PARAMS[m].spread, MODE_PARAMS[m].ripple, MODE_PARAMS[m].open].join();
    const live = ["idle", "thinking", "listening", "speaking", "acting", "needs"] as const;
    expect(new Set(live.map(shape)).size).toBe(live.length);
    expect(MODE_PARAMS.idle.bright).toBeLessThan(0.5 * MODE_PARAMS.acting.bright); // idle is almost dormant
  });

  it("lets running work raise the energy, within bounds", () => {
    expect(targets("acting", 3).open).toBeGreaterThan(targets("acting", 0).open);
    expect(targets("acting", 40).open).toBeLessThanOrEqual(1);
    expect(targets("idle", 4)).toEqual(MODE_PARAMS.idle);
  });
});

describe("trace spans", () => {
  it("pairs calls with results into timed spans", () => {
    const e = (type: string, ts: number, payload: Record<string, unknown> = {}) => ({ type, ts, payload, request_id: "r" });
    const { spans: s, total } = spans([
      e("request.received", 100), e("model.call", 100.5, { model: "fast", id: "q" }), e("model.result", 101.5, { model: "fast" }),
      e("tool.call", 101.6, { tool: "fs_trash", args: { p: 1 } }), e("permission.request", 101.6, { tool: "fs_trash" }),
      e("permission.decision", 104.6, { tool: "fs_trash" }), e("tool.result", 104.7, { tool: "fs_trash", args: { p: 1 }, ok: false }),
      e("request.done", 105),
    ]);
    expect(total).toBeCloseTo(5);
    expect(s.map((x) => x.kind)).toEqual(["request", "model", "wait", "failed"]);
    expect(s.find((x) => x.kind === "model")).toMatchObject({ start: 0.5, end: 1.5 });
    expect(s.find((x) => x.kind === "wait")!.end - s.find((x) => x.kind === "wait")!.start).toBeCloseTo(3);
    expect(s.find((x) => x.name === "fs_trash")!.kind).toBe("failed");
  });
});
