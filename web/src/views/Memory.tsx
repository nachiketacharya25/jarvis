// Memory: what NACH remembers about you, searchable, with a deliberate two-step forget.
import { useEffect, useRef, useState } from "react";
import { Icon } from "../components/Icon";
import { api } from "../lib/api";
import { when } from "../lib/format";
import { Markdown } from "../lib/md";
import { announce } from "../lib/session";
import type { Memory as M } from "../lib/types";

const KINDS: [string, string][] = [["", "Everything"], ["preference", "Preferences"], ["semantic", "Facts"], ["project", "Projects"],
  ["entity", "People & things"], ["goal", "Goals"], ["procedural", "How-tos"], ["episodic", "Moments"]];

export function Memory() {
  const [q, setQ] = useState("");
  const [kind, setKind] = useState("");
  const [items, setItems] = useState<M[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const timer = useRef<ReturnType<typeof setTimeout>>(undefined);

  const load = (query = q, k = kind) => {
    api.memory(query.trim(), query.trim() ? "" : k).then((r) => { setItems(r.memories); setErr(null); }).catch((e) => setErr(e.message));
  };
  useEffect(() => { load("", ""); }, []);

  return (
    <main className="page" id="main">
      <div className="page-inner">
        <header className="page-head">
          <div>
            <h1>Memory</h1>
            <p>What NACH has learned about you. It's also kept, readable, in your vault. Forget anything here and it's gone for good.</p>
          </div>
        </header>
        <div className="toolbar">
          <label className="field">
            <Icon name="search" />
            <span className="sr">Search memory</span>
            <input value={q} placeholder="Search what NACH remembers" onChange={(e) => {
              const v = e.target.value; setQ(v); clearTimeout(timer.current); timer.current = setTimeout(() => load(v), 320);
            }} />
          </label>
          <div className="kinds" role="group" aria-label="Kind of memory">
            {KINDS.map(([k, label]) => (
              <button key={k || "all"} type="button" className="kind" aria-pressed={kind === k && !q} onClick={() => { setKind(k); setQ(""); load("", k); }}>{label}</button>
            ))}
          </div>
        </div>
        {err ? <p className="empty-line">Couldn't load memory: {err}</p> : null}
        <div className="memories">
          {items === null ? <p className="empty-line">Loading…</p> : items.length === 0
            ? <p className="empty-line">{q ? "Nothing in memory matches that." : "Nothing remembered of this kind yet."}</p>
            : items.map((m) => <MemoryRow key={m.id} m={m} onGone={() => setItems((x) => x?.filter((y) => y.id !== m.id) ?? null)} />)}
        </div>
      </div>
    </main>
  );
}

function MemoryRow({ m, onGone }: { m: M; onGone: () => void }) {
  const [armed, setArmed] = useState(false);
  useEffect(() => { if (!armed) return; const t = setTimeout(() => setArmed(false), 4000); return () => clearTimeout(t); }, [armed]);
  return (
    <article className="memory">
      <div className="m-content"><Markdown text={m.content} /></div>
      <p className="m-meta">
        <span className="m-kind">{m.key ? m.key.replace(/^[a-z]+:/, "") : m.kind}</span>
        <span>{m.kind}</span>
        <span>{Math.round(m.confidence * 100)}% sure</span>
        <span>{m.privacy}</span>
        <span>{m.source ?? "—"}</span>
        <span>{when(m.updated)}</span>
      </p>
      <div className="m-act">
        <button type="button" className={`btn ${armed ? "btn-ghost btn-danger" : "btn-text"}`} onClick={async () => {
          if (!armed) { setArmed(true); return; }
          try { await api.forget(m.id); announce("Forgotten."); onGone(); } catch (e) { announce(`Couldn't forget: ${(e as Error).message}`, true); }
        }}>{armed ? "Forget for good" : "Forget"}</button>
      </div>
    </article>
  );
}
