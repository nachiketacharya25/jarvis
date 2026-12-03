// View-level UI state and hooks (no NACH data here).
import { useEffect, useState } from "react";
import { createStore } from "./store";

export type View = "talk" | "trace" | "memory" | "jobs" | "settings";
export const VIEWS: { id: View; label: string; icon: string }[] = [
  { id: "talk", label: "Talk", icon: "talk" },
  { id: "trace", label: "Trace", icon: "trace" },
  { id: "memory", label: "Memory", icon: "memory" },
  { id: "jobs", label: "Jobs", icon: "jobs" },
  { id: "settings", label: "Settings", icon: "settings" },
];
export const href = (v: View) => (v === "talk" ? "#/" : `#/${v}`);

export type Sheet = null | "notices" | "jobs" | "system";
export const ui = createStore<{ sheet: Sheet; palette: boolean; traceFocus: string | null }>({ sheet: null, palette: false, traceFocus: null });
export const openSheet = (sheet: Sheet) => ui.set((s) => ({ ...s, sheet }));
export const setPalette = (palette: boolean) => ui.set((s) => ({ ...s, palette }));
export const showTrace = (rid: string) => { ui.set((s) => ({ ...s, traceFocus: rid })); location.hash = "#/trace"; };

function parse(): View {
  const v = (location.hash.match(/^#\/(\w+)/) ?? [])[1];
  return VIEWS.some((x) => x.id === v) ? (v as View) : "talk";
}
export function useRoute(): View {
  const [view, setView] = useState<View>(parse);
  useEffect(() => {
    const on = () => setView(parse());
    addEventListener("hashchange", on);
    return () => removeEventListener("hashchange", on);
  }, []);
  return view;
}

export function useMedia(query: string): boolean {
  const [hit, setHit] = useState(() => matchMedia(query).matches);
  useEffect(() => {
    const m = matchMedia(query);
    const on = () => setHit(m.matches);
    m.addEventListener("change", on);
    return () => m.removeEventListener("change", on);
  }, [query]);
  return hit;
}
export const usePhone = () => useMedia("(max-width: 960px)");

// Fixtures freeze the clock so captures are repeatable.
let frozen: number | null = null;
export const freezeClock = (t: number) => { frozen = t; };
export const nowMs = () => frozen ?? Date.now();

/** Re-render on an interval while `active` (elapsed counters, countdowns). */
export function useNow(active: boolean, ms = 500): number {
  const [now, setNow] = useState(nowMs);
  useEffect(() => {
    if (!active || frozen != null) return;
    const id = setInterval(() => setNow(nowMs()), ms);
    return () => clearInterval(id);
  }, [active, ms]);
  return now;
}
