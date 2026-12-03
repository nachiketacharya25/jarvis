// Shapes of what NACH Core sends. The HUD only renders these; it never decides anything itself.

export type CoreEvent = {
  type: string;
  payload: Record<string, any>;
  request_id?: string | null;
  source?: string;
  ts: number;
};

export type ModelInfo = { id: string; installed: boolean; available: boolean; resident: boolean; caps: string[] };

export type PermissionPrompt = {
  id: string;
  request_id?: string | null;
  kind: "tool" | "plan";
  tool?: string;
  level: number;
  reason: string;
  args?: Record<string, unknown>;
  summary?: string | null;
  timeout_s?: number;
};

export type Job = {
  id: string;
  name: string;
  schedule: string;
  status: string;
  next_run?: number | null;
  last_run?: number | null;
  last_status?: string | null;
  approved_tools?: string[];
};

export type JobRun = { id?: string; job?: string; name?: string; started: number; status: string; output?: string | null; error?: string | null };

export type Notice = {
  id: string;
  title: string;
  body?: string | null;
  status: string;
  priority: string;
  reason: string;
  ts: number;
  action?: { request: string } | null;
};

export type SystemState = {
  models: Record<string, ModelInfo>;
  runtime_errors?: Record<string, string>;
  free_ram_gb: number;
  total_ram_gb: number;
  daemon: unknown;
  active: { id: string; text: string; started: number }[];
  permissions: PermissionPrompt[];
  jobs: Job[];
  notifications: Notice[];
  personality: Record<string, number>;
  mac?: { screen_recording: boolean | null; accessibility: boolean | null };
  clients: number;
  time: number;
};

export type RequestSummary = {
  id: string;
  ts: number;
  text: string;
  channel: string;
  session?: string;
  answer?: string;
  status: "done" | "failed" | "running";
  model?: string | null;
  path?: string | null;
  latency_ms?: number | null;
  intent?: string | null;
  error?: string | null;
};

export type Trace = { request_id: string; events: CoreEvent[]; why: string[] };

export type Memory = {
  id: string;
  kind: string;
  key?: string | null;
  content: string;
  privacy: string;
  confidence: number;
  source?: string | null;
  updated?: number | null;
  score?: number | null;
};

export type Metrics = {
  requests: { done: number; failed: number; p50_ms?: number | null; p95_ms?: number | null };
  models: Record<string, { calls: number; p50_ms?: number | null; p95_ms?: number | null }>;
  tools: Record<string, { calls: number; failed: number; p50_ms?: number | null }>;
  model_failures: number;
  tool_retries: number;
  permission_denials: number;
  process_rss_mb?: number | null;
};

export type AuditRow = { tool: string; decision: string; level: number; by: string; ts: number; reason?: string };

export type Attachment = { kind: string; data: string; name: string; path?: string; size?: number };
