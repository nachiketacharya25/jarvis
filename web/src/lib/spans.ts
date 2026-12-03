// A request's trace → timed spans for the Trace waterfall (pure; tested).
import type { CoreEvent } from "./types";

export type Span = { name: string; kind: "request" | "model" | "tool" | "wait" | "step" | "failed"; start: number; end: number };

export function spans(events: CoreEvent[]): { spans: Span[]; total: number } {
  if (!events.length) return { spans: [], total: 0 };
  const t0 = events[0].ts;
  const end = events[events.length - 1].ts;
  const out: Span[] = [];
  const models: { model: string; label: string; start: number }[] = [];
  const tools = new Map<string, number[]>();
  const waits = new Map<string, number[]>();
  const steps = new Map<string, { start: number; label: string }>();
  for (const e of events) {
    const p = e.payload ?? {};
    const t = e.ts - t0;
    switch (e.type) {
      case "model.call":
        models.push({ model: p.model, label: `${p.model}${p.id ? ` · ${p.id}` : ""}`, start: t });
        break;
      case "model.result":
      case "model.failed": {
        const i = models.findIndex((m) => m.model === p.model);
        if (i >= 0) {
          const m = models.splice(i, 1)[0];
          out.push({ name: m.label, kind: e.type === "model.failed" ? "failed" : "model", start: m.start, end: t });
        }
        break;
      }
      case "tool.call": {
        const k = `${p.tool}:${JSON.stringify(p.args ?? {})}`;
        tools.set(k, [...(tools.get(k) ?? []), t]);
        break;
      }
      case "tool.result": {
        const k = `${p.tool}:${JSON.stringify(p.args ?? {})}`;
        const st = tools.get(k)?.shift();
        out.push({ name: p.tool, kind: p.ok ? "tool" : "failed", start: st ?? t - (p.ms ?? 0) / 1000, end: t });
        break;
      }
      case "permission.request":
        waits.set(p.tool, [...(waits.get(p.tool) ?? []), t]);
        break;
      case "permission.decision": {
        const st = waits.get(p.tool)?.shift();
        if (st != null) out.push({ name: `permission · ${p.tool}`, kind: "wait", start: st, end: t });
        break;
      }
      case "plan.step.started":
        steps.set(p.step, { start: t, label: `step · ${p.description ?? p.step}` });
        break;
      case "plan.step.done":
      case "plan.step.failed": {
        const s = steps.get(p.step);
        if (s) out.push({ name: s.label, kind: e.type === "plan.step.failed" ? "failed" : "step", start: s.start, end: t });
        break;
      }
    }
  }
  const total = Math.max(end - t0, 0.001);
  out.sort((a, b) => a.start - b.start);
  return { spans: [{ name: "whole request", kind: "request", start: 0, end: total }, ...out], total };
}
