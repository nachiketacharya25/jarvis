// Small, pure formatting helpers shared by every view.

export const LEVEL = ["observe", "suggest", "safe", "confirm", "workflow", "restricted"] as const;

// What a prompting tool would do, in the user's words (anything else falls back to its name).
const ACT: Record<string, string> = {
  fs_write: "write a file",
  fs_trash: "move something to the Trash",
  shell_run: "run a command",
  app_quit: "quit an app",
  app_script: "script an app",
  gui_click: "click on your screen",
  gui_key: "press keys in the front app",
  gui_type: "type into the front app",
  camera_capture: "take a photo with the camera",
  memory_forget: "forget a memory",
  schedule_task: "schedule background work",
  vault_write_note: "write a vault note",
  browser_click: "click in the browser",
  browser_type: "type in the browser",
  web_fetch: "fetch a web page",
};
export const actOf = (tool: string) => ACT[tool] ?? tool.replace(/_/g, " ");

export const BACKGROUND_CHANNELS = new Set(["schedule", "event"]);

export function secs(ms: number): string {
  if (!Number.isFinite(ms)) return "";
  if (ms < 1000) return `${Math.round(ms)} ms`;
  return `${(ms / 1000).toFixed(ms < 10_000 ? 1 : 0)} s`;
}

export const clock = (ts: number) => new Date(ts * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });

export function when(ts?: number | null): string {
  if (!ts) return "—";
  const d = new Date(ts * 1000);
  return d.toDateString() === new Date().toDateString()
    ? clock(ts)
    : `${d.toLocaleDateString([], { weekday: "short", day: "numeric", month: "short" })} ${clock(ts)}`;
}

export function firstLine(text: string, max = 120): string {
  const first = String(text ?? "").trim().split("\n")[0];
  return first.length > max ? `${first.slice(0, max - 1).trimEnd()}…` : first;
}

export const words = (s: string) => s.replace(/_/g, " ");
