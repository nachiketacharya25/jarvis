// The HUD's one live connection to NACH Core: socket, polling and the few actions a user can take.
import { api, Unpaired } from "./api";
import { BACKGROUND_CHANNELS } from "./format";
import { createStore } from "./store";
import * as T from "./turns";
import type { Attachment, Job, JobRun, Notice, PermissionPrompt, SystemState } from "./types";
import { voiceIO, voiceSupported } from "./voice";

export type Link = "connecting" | "open" | "down" | "unpaired";
export type VoiceState = "off" | "starting" | "listening" | "hearing" | "thinking" | "speaking";

export type AppState = {
  link: Link;
  talk: T.Talk;
  system: SystemState | null;
  notices: Notice[];
  jobs: Job[];
  runs: JobRun[];
  voice: { state: VoiceState; label: string; mode: "conversation" | "wake"; supported: boolean };
  announce: { text: string; urgent: boolean; n: number };
  restored: boolean;
  fixture: boolean;
};

const savedMode = (): "conversation" | "wake" => {
  try { return localStorage.getItem("nach.voiceMode") === "wake" ? "wake" : "conversation"; } catch { return "conversation"; }
};

export const app = createStore<AppState>({
  link: "connecting",
  talk: T.emptyTalk,
  system: null,
  notices: [],
  jobs: [],
  runs: [],
  voice: { state: "off", label: "Talk to NACH", mode: savedMode(), supported: voiceSupported() },
  announce: { text: "", urgent: false, n: 0 },
  restored: false,
  fixture: false,
});

const talk = (fn: (t: T.Talk) => T.Talk) => app.set((s) => ({ ...s, talk: fn(s.talk) }));
export const announce = (text: string, urgent = false) => app.set((s) => ({ ...s, announce: { text, urgent, n: s.announce.n + 1 } }));

// ------------------------------------------------------------------ socket
let ws: WebSocket | null = null;
let retry = 0;

export function send(obj: unknown): boolean {
  if (ws?.readyState === WebSocket.OPEN) {
    ws.send(JSON.stringify(obj));
    return true;
  }
  announce("Not connected to NACH. Retrying…", true);
  return false;
}

function onMessage(msg: any): void {
  switch (msg.type) {
    case "hello":
      (msg.pending ?? []).forEach((p: PermissionPrompt) => openPrompt(p));
      return;
    case "event": {
      const ev = msg.event;
      talk((t) => T.event(t, ev));
      if (ev.type.startsWith("notify.")) void refreshNotices();
      if (ev.type.startsWith("job.")) void refreshJobs();
      if (ev.type === "request.received" && !BACKGROUND_CHANNELS.has(ev.payload?.channel)) void refreshSystemSoon();
      return;
    }
    case "chat.start":
      if (msg.client_id) talk((t) => T.bindRid(t, msg.client_id, msg.rid));
      return;
    case "chunk":
      talk((t) => T.chunk(t, msg.rid, msg.delta));
      return;
    case "final": {
      talk((t) => T.finish(t, msg));
      const turn = app.get().talk.turns[app.get().talk.byRid[msg.rid]];
      if (turn) announce(msg.ok === false ? `NACH couldn't answer: ${msg.error ?? ""}` : `NACH: ${turn.reply.slice(0, 220)}`);
      void refreshSystemSoon();
      return;
    }
    case "permission.pending":
      openPrompt(msg);
      return;
    case "permission.resolved":
      talk((t) => T.promptResolved(t, msg.id, msg.answer));
      return;
  }
  if (typeof msg.type === "string" && msg.type.startsWith("voice.")) voiceEvent(msg);
}

function openPrompt(p: PermissionPrompt) {
  if (app.get().talk.prompts[p.id]) return;
  talk((t) => T.promptOpen(t, p));
  announce(`NACH needs your permission: ${p.reason}`, true);
}

export function connect(): void {
  if (app.get().fixture) return;
  ws = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/ws`);
  ws.binaryType = "arraybuffer";
  app.set((s) => ({ ...s, link: "connecting" }));
  ws.onopen = () => {
    retry = 0;
    app.set((s) => ({ ...s, link: "open" }));
    void refreshAll();
  };
  ws.onclose = (ev) => {
    if (ev.code === 4401) { app.set((s) => ({ ...s, link: "unpaired" })); return; }
    app.set((s) => ({ ...s, link: "down" }));
    setTimeout(connect, Math.min(10_000, 800 * 2 ** retry++));
  };
  ws.onmessage = (m) => {
    if (m.data instanceof ArrayBuffer) { void voiceIO.play(m.data); return; }
    try { onMessage(JSON.parse(m.data)); } catch (err) { console.error("bad message from NACH", err); }
  };
}

// ------------------------------------------------------------------ actions
export function ask(text: string, attachments: Attachment[] = []): boolean {
  const cid = Math.random().toString(36).slice(2);
  const atts = attachments.map(({ kind, data, name }) => ({ kind, data, name }));
  if (!send({ type: "chat", text, client_id: cid, session: "hud", attachments: atts })) return false;
  talk((t) => T.addTurn(t, { cid, text: atts.length ? `${text}\n[${atts.map((a) => a.name).join(", ")}]` : text }));
  return true;
}

export function answerPrompt(id: string, value: "once" | "session" | "deny"): void {
  send({ type: "permission", id, answer: value });
}

export async function acceptOffer(id: string): Promise<void> {
  try {
    const r = await api.acceptOffer(id);
    ask(r.request);
    void refreshNotices();
  } catch (err) {
    announce(`Couldn't accept: ${(err as Error).message}`, true);
  }
}

// ------------------------------------------------------------------ polling
const guard = async (fn: () => Promise<void>) => {
  try { await fn(); } catch (err) {
    if (err instanceof Unpaired) app.set((s) => ({ ...s, link: "unpaired" }));
  }
};

export const refreshSystem = () => guard(async () => {
  const system = await api.state();
  app.set((s) => ({ ...s, system }));
});
let soon: ReturnType<typeof setTimeout> | null = null;
const refreshSystemSoon = () => {
  if (soon) return;
  soon = setTimeout(() => { soon = null; void refreshSystem(); }, 1200);
};
export const refreshNotices = () => guard(async () => {
  const { notifications } = await api.notices();
  app.set((s) => ({ ...s, notices: notifications }));
});
export const refreshJobs = () => guard(async () => {
  const { jobs, runs } = await api.jobs();
  app.set((s) => ({ ...s, jobs, runs }));
});
export const refreshAll = () => Promise.all([refreshSystem(), refreshNotices(), refreshJobs()]);

export async function restore(): Promise<void> {
  await guard(async () => {
    const { requests } = await api.requests(40);
    const mine = requests.filter((r) => !BACKGROUND_CHANNELS.has(r.channel) && r.status !== "running").reverse().slice(-14);
    talk((t) => mine.reduce((acc, r) => {
      const next = T.addTurn(acc, { rid: r.id, text: r.text, channel: r.channel, ts: r.ts, replay: true });
      const key = next.byRid[r.id];
      const turn = next.turns[key];
      return { ...next, turns: { ...next.turns, [key]: { ...turn, reply: r.answer ?? "", ok: r.status !== "failed", error: r.error ?? undefined, model: r.model ?? undefined, latencyMs: r.latency_ms ?? undefined, intent: r.intent ?? undefined } } };
    }, t));
    const traces = await Promise.all(mine.slice(-8).map((r) => api.trace(r.id).catch(() => null)));
    talk((t) => traces.reduce((acc, tr) => (tr ? tr.events.reduce((a, ev) => T.event(a, ev, true), acc) : acc), t));
  });
  app.set((s) => ({ ...s, restored: true }));
}

export function startPolling(): void {
  setInterval(() => { if (document.visibilityState === "visible") void refreshSystem(); }, 10_000);
  setInterval(() => { if (document.visibilityState === "visible") { void refreshNotices(); void refreshJobs(); } }, 30_000);
}

// ------------------------------------------------------------------ voice
const voiceLabel: Record<VoiceState, string> = {
  off: "Talk to NACH", starting: "Starting…", listening: "Listening", hearing: "Hearing you", thinking: "Thinking", speaking: "Speaking, talk to interrupt",
};
const setVoice = (state: VoiceState, label = voiceLabel[state]) => app.set((s) => ({ ...s, voice: { ...s.voice, state, label } }));
voiceIO.onIdle = () => { if (app.get().voice.state === "speaking") setVoice("listening"); };

export function setVoiceMode(mode: "conversation" | "wake"): void {
  try { localStorage.setItem("nach.voiceMode", mode); } catch { /* private mode */ }
  app.set((s) => ({ ...s, voice: { ...s.voice, mode } }));
}

export async function toggleVoice(): Promise<void> {
  const v = app.get().voice;
  if (!v.supported) {
    announce("Voice works on the Mac itself. Browsers only allow the microphone on localhost or HTTPS.", true);
    return;
  }
  if (v.state !== "off") {
    send({ type: "voice.stop" });
    voiceIO.stop();
    setVoice("off");
    return;
  }
  setVoice("starting");
  try {
    await voiceIO.start((frame) => { if (ws?.readyState === WebSocket.OPEN) ws.send(frame); });
  } catch {
    setVoice("off");
    announce("Microphone access was refused. Allow it in the browser to talk to NACH.", true);
    return;
  }
  send({ type: "voice.start", mode: v.mode });
}

function voiceEvent(msg: any): void {
  switch (msg.type) {
    case "voice.ready": setVoice("listening", msg.mode === "wake" ? "Say “NACH…”" : "Listening"); announce("Listening."); break;
    case "voice.listening": setVoice("hearing"); break;
    case "voice.heard": setVoice(msg.text ? "thinking" : "listening"); break;
    case "voice.ignored": setVoice("listening", "Say “NACH…”"); break;
    case "voice.speaking": setVoice("speaking"); break;
    case "voice.interrupted": setVoice("hearing"); break;
    case "voice.stop": voiceIO.stopPlayback(); setVoice("listening"); break;
    case "voice.error": announce(`Voice problem: ${msg.error}`, true); setVoice("listening"); break;
  }
}

// ------------------------------------------------------------------ boot
export async function boot(): Promise<void> {
  const params = new URLSearchParams(location.search);
  if (import.meta.env.DEV && params.has("fixture")) {
    const { loadFixture, fixtureNow } = await import("./fixture");
    if (params.has("freeze")) (await import("./ui")).freezeClock(fixtureNow);
    app.set((s) => ({ ...loadFixture(s, params.get("fixture") || "comp"), fixture: true, restored: true }));
    return;
  }
  await restore();
  connect();
  startPolling();
}
