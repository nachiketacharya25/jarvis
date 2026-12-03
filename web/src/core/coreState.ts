// What the Living Core shows, derived purely from NACH's state. Motion here communicates state, nothing else.
import type { AppState } from "../lib/session";
import { liveTurns, openPrompts, runningBackground, runningTools } from "../lib/turns";

export type CoreMode = "offline" | "idle" | "listening" | "hearing" | "thinking" | "acting" | "speaking" | "needs" | "error";

export const STATUS_WORD: Record<CoreMode, string> = {
  offline: "Offline",
  idle: "Ready",
  listening: "Listening",
  hearing: "Hearing you",
  thinking: "Thinking",
  acting: "Working",
  speaking: "Speaking",
  needs: "Needs you",
  error: "Hit a problem",
};

/** Priority: offline > needs you > the voice conversation > work in progress > a brief error > idle. */
export function deriveMode(s: AppState, now = Date.now()): CoreMode {
  if (s.link !== "open") return "offline";
  if (openPrompts(s.talk).length) return "needs";
  const v = s.voice.state;
  if (v === "speaking") return "speaking";
  if (v === "hearing") return "hearing";
  if (liveTurns(s.talk).length || runningBackground(s.talk).length) return runningTools(s.talk) > 0 ? "acting" : "thinking";
  if (v === "thinking" || v === "starting") return "thinking";
  if (v === "listening") return "listening";
  if (now - s.talk.lastError < 1600) return "error";
  return "idle";
}

export type Params = {
  bright: number; // overall light
  spin: number; // drift of the field lines (rad/s)
  flow: number; // particle speed along the lines
  turb: number; // how much the lines wander
  open: number; // reach of the field lines fanning out of the nodes and poles
  amber: number; // "needs you"
  coral: number; // brief error disruption
  pulse: number; // response to voice loudness
  heart: number; // the radial heart at the centre
  desat: number; // offline dormancy
  spread: number; // silhouette: 0.15 = one crisp ring (focus) … 2.6 = layered rings (voice)
  ripple: number; // standing wave on the shell (attention to sound)
};

// Idle = presence. Working = intelligence in motion. Needs you = attention. Finished = calm.
// Each state has its own silhouette, so a still frame (and reduced motion) still says which state NACH is in.
export const MODE_PARAMS: Record<CoreMode, Params> = {
  offline: { bright: 0.2, spin: 0.004, flow: 0.0, turb: 0.05, open: 0.02, amber: 0, coral: 0, pulse: 0, heart: 0, desat: 1, spread: 0.8, ripple: 0 },
  idle: { bright: 0.36, spin: 0.01, flow: 0.03, turb: 0.2, open: 0.08, amber: 0, coral: 0, pulse: 0, heart: 0, desat: 0, spread: 0.7, ripple: 0 },
  listening: { bright: 0.82, spin: 0.02, flow: 0.12, turb: 0.28, open: 0.3, amber: 0, coral: 0, pulse: 0.9, heart: 0.25, desat: 0, spread: 1.0, ripple: 1.0 },
  hearing: { bright: 0.95, spin: 0.026, flow: 0.2, turb: 0.36, open: 0.42, amber: 0, coral: 0, pulse: 1.4, heart: 0.38, desat: 0, spread: 1.15, ripple: 1.5 },
  thinking: { bright: 0.9, spin: 0.06, flow: 0.45, turb: 0.08, open: 0.22, amber: 0, coral: 0, pulse: 0, heart: 0, desat: 0, spread: 0.15, ripple: 0 },
  acting: { bright: 1.0, spin: 0.038, flow: 0.55, turb: 0.4, open: 0.95, amber: 0, coral: 0, pulse: 0, heart: 0, desat: 0, spread: 1.3, ripple: 0 },
  speaking: { bright: 0.95, spin: 0.022, flow: 0.3, turb: 0.28, open: 0.5, amber: 0, coral: 0, pulse: 1.6, heart: 0.42, desat: 0, spread: 2.6, ripple: 0.4 },
  needs: { bright: 0.92, spin: 0.012, flow: 0.14, turb: 0.14, open: 0.3, amber: 1, coral: 0, pulse: 0, heart: 1, desat: 0, spread: 0.6, ripple: 0 },
  error: { bright: 0.72, spin: 0.01, flow: 0.08, turb: 1.0, open: 0.3, amber: 0, coral: 1, pulse: 0, heart: 0.15, desat: 0, spread: 1.8, ripple: 0 },
};

/** Targets for this frame: the mode's character, nudged (within bounds) by how much work is running. */
export function targets(mode: CoreMode, tools = 0): Params {
  const p = { ...MODE_PARAMS[mode] };
  const n = Math.min(4, tools);
  if (mode === "acting" || mode === "thinking") {
    p.open = Math.min(1, p.open + 0.04 * n);
    p.flow += 0.08 * n;
  }
  return p;
}

/** Under reduced motion the Core holds one still frame per state: fixed time, no drift, same character. */
export const STILL_TIME = 37.5;
export function stillFrame(mode: CoreMode): Params & { time: number } {
  return { ...MODE_PARAMS[mode], spin: 0, flow: 0, time: STILL_TIME };
}

/** Per-uniform easing rates (1/s): attention arrives fast, calm returns slowly. */
export const RATES: Partial<Record<keyof Params, number>> = { amber: 5, coral: 9, bright: 2.2, open: 1.6, heart: 2.5, desat: 1.5 };
export function ease(cur: Params, tgt: Params, dt: number): Params {
  const out = { ...cur };
  for (const k of Object.keys(tgt) as (keyof Params)[]) {
    const rate = RATES[k] ?? 2.8;
    out[k] = cur[k] + (tgt[k] - cur[k]) * (1 - Math.exp(-dt * rate));
  }
  return out;
}
