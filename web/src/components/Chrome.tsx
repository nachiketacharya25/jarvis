// The frame around the stage: top bar, instrument strip, phone tab bar, and the screen-reader announcer.
import { Fragment, useEffect, useRef } from "react";
import { deriveMode, STATUS_WORD } from "../core/coreState";
import { app } from "../lib/session";
import { useStore } from "../lib/store";
import type { SystemState } from "../lib/types";
import { href, openSheet, setPalette, VIEWS, type View } from "../lib/ui";
import { Icon } from "./Icon";

export function TopBar({ view }: { view: View }) {
  const mode = useStore(app, (s) => deriveMode(s));
  const word = STATUS_WORD[mode === "error" ? "idle" : mode];
  return (
    <header className="topbar">
      <div className="brand">
        <a className="wordmark" href="#/" aria-label="NACH, back to talk">NACH</a>
        <span className="brand-rule" aria-hidden="true" />
        <span className="status" data-mode={mode}>
          <span className="status-dot" aria-hidden="true" />
          <span>{word}</span>
        </span>
      </div>
      <nav className="nav" aria-label="Views">
        {VIEWS.map((v) => (
          <a key={v.id} href={href(v.id)} aria-current={view === v.id ? "page" : undefined}>{v.label}</a>
        ))}
      </nav>
      <div className="topbar-end">
        <button type="button" className="kbd-hint" onClick={() => setPalette(true)} aria-label="Open the command palette" aria-keyshortcuts="Meta+K">
          ⌘K
        </button>
        <button type="button" className="icon-btn only-phone" onClick={() => openSheet("system")} aria-label="NACH's state, notices and jobs">
          <Icon name="sheet" />
        </button>
      </div>
    </header>
  );
}

export function chatModels(sys: SystemState | null) {
  if (!sys) return [];
  const seen = new Map<string, { id: string; state: "in memory" | "ready" | "missing" }>();
  for (const [key, m] of Object.entries(sys.models)) {
    if (key === "embed" || m.caps.includes("embed")) continue;
    const state = m.resident ? "in memory" : m.installed ? "ready" : "missing";
    const prev = seen.get(m.id);
    if (!prev || (prev.state !== "in memory" && state === "in memory")) seen.set(m.id, { id: m.id, state });
  }
  return [...seen.values()];
}

export function useCounts() {
  const notices = useStore(app, (s) => s.notices);
  const jobs = useStore(app, (s) => s.jobs);
  const day = Date.now() / 1000 - 86_400;
  const open = notices.filter((n) => n.ts > day && !["accepted", "suppressed", "dismissed"].includes(n.status));
  return { notices: open.length, urgent: open.some((n) => n.priority === "urgent"), jobs: jobs.filter((j) => j.status === "active").length };
}

export function InstrumentStrip() {
  const sys = useStore(app, (s) => s.system);
  const counts = useCounts();
  const models = chatModels(sys);
  const free = sys?.free_ram_gb ?? 0;
  const total = sys?.total_ram_gb || 16;
  const runtimeDown = !!sys?.runtime_errors && Object.keys(sys.runtime_errors).length > 0;
  const items: React.ReactNode[] = [
    ...(runtimeDown ? [<span key="rt" className="strip-item" data-state="missing">Model runtime unreachable, is Ollama running?</span>]
      : models.map((m) => <span key={m.id} className="strip-item" data-state={m.state === "missing" ? "missing" : undefined}>{m.id} <span className="dim">{m.state}</span></span>)),
    <span key="mem" className="strip-item" title={`${free} GB free of ${total} GB`}>
      Memory <span className="num">{free.toFixed(1)} / {total} GB</span>
      <span className="meter" role="meter" aria-label="Free memory" aria-valuemin={0} aria-valuemax={total} aria-valuenow={free}>
        <i style={{ transform: `scaleX(${Math.max(0.02, Math.min(1, free / total))})` }} />
      </span>
    </span>,
    <span key="bg" className="strip-item">Background <span className="dim">{sys ? (sys.daemon ? "running" : "stopped") : "…"}</span></span>,
    <button key="n" type="button" className="strip-item" onClick={() => openSheet("notices")}>
      Notices <span className="count num" data-hot={counts.urgent ? "" : undefined}>{counts.notices}</span>
    </button>,
    <button key="j" type="button" className="strip-item" onClick={() => openSheet("jobs")}>
      Jobs <span className="count num">{counts.jobs}</span>
    </button>,
  ];
  return (
    <footer className="strip" aria-label="System">
      {items.map((it, i) => (
        <Fragment key={i}>
          {i ? <span className="strip-sep" aria-hidden="true" /> : null}
          {it}
        </Fragment>
      ))}
    </footer>
  );
}

export function TabBar({ view }: { view: View }) {
  return (
    <nav className="tabbar" aria-label="Views">
      {VIEWS.map((v) => (
        <a key={v.id} href={href(v.id)} aria-current={view === v.id ? "page" : undefined}>
          <Icon name={v.icon} />
          {v.label}
        </a>
      ))}
    </nav>
  );
}

export function Announcer() {
  const a = useStore(app, (s) => s.announce);
  const polite = useRef<HTMLDivElement>(null);
  const urgent = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const el = a.urgent ? urgent.current : polite.current;
    if (!el || !a.text) return;
    el.textContent = "";
    const id = requestAnimationFrame(() => { el.textContent = a.text; });
    return () => cancelAnimationFrame(id);
  }, [a]);
  return (
    <>
      <div ref={polite} className="sr" aria-live="polite" />
      <div ref={urgent} className="sr" aria-live="assertive" />
    </>
  );
}
