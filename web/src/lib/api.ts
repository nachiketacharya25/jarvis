// REST client. Auth is the pairing cookie (same-origin); a 401 means this device isn't paired.
import type {
  Attachment, AuditRow, Job, JobRun, Memory, Metrics, Notice, RequestSummary, SystemState, Trace,
} from "./types";

export class Unpaired extends Error {
  constructor() { super("This device isn't paired with NACH."); }
}

async function call<T>(path: string, init: RequestInit = {}): Promise<T> {
  const r = await fetch(path, {
    credentials: "same-origin",
    ...init,
    headers: init.body instanceof FormData ? init.headers : { "content-type": "application/json", ...init.headers },
  });
  if (r.status === 401) throw new Unpaired();
  if (!r.ok) throw new Error((await r.json().catch(() => ({})))?.detail || r.statusText);
  return r.json() as Promise<T>;
}

export const api = {
  state: () => call<SystemState>("/api/state"),
  requests: (limit = 40) => call<{ requests: RequestSummary[] }>(`/api/requests?limit=${limit}`),
  trace: (rid: string) => call<Trace>(`/api/trace/${encodeURIComponent(rid)}`),
  metrics: () => call<Metrics>("/api/metrics"),
  audit: (limit = 30) => call<{ audit: AuditRow[] }>(`/api/audit?limit=${limit}`),
  jobs: () => call<{ jobs: Job[]; runs: JobRun[] }>("/api/jobs"),
  jobAction: (id: string, action: "pause" | "resume" | "cancel") =>
    call<{ ok: boolean }>(`/api/jobs/${encodeURIComponent(id)}/${action}`, { method: "POST" }),
  notices: () => call<{ notifications: Notice[] }>("/api/notifications"),
  acceptOffer: (id: string) => call<{ request: string }>(`/api/notifications/${encodeURIComponent(id)}/accept`, { method: "POST" }),
  memory: (q = "", kind = "") =>
    call<{ memories: Memory[] }>(q ? `/api/memory?q=${encodeURIComponent(q)}` : `/api/memory${kind ? `?kind=${encodeURIComponent(kind)}` : ""}`),
  forget: (id: string) => call<{ ok: boolean }>(`/api/memory/${encodeURIComponent(id)}`, { method: "DELETE" }),
  personality: (traits: Record<string, number>) =>
    call<{ personality: Record<string, number> }>("/api/personality", { method: "POST", body: JSON.stringify(traits) }),
  pairQr: () => call<{ url: string; svg: string }>("/api/pair-qr"),
  upload: (file: File) => {
    const fd = new FormData();
    fd.append("file", file);
    return call<Attachment>("/api/upload", { method: "POST", body: fd });
  },
};
