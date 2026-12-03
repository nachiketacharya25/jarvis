// Trace: why NACH did what it did. Plain-language reasons first, then time, then every raw event.
import { useCallback, useEffect, useState } from "react";
import { Icon } from "../components/Icon";
import { api } from "../lib/api";
import { firstLine, secs, when } from "../lib/format";
import { spans } from "../lib/spans";
import { useStore } from "../lib/store";
import type { AuditRow, Metrics, RequestSummary, Trace as TraceT } from "../lib/types";
import { ui } from "../lib/ui";

export function Trace() {
  const focus = useStore(ui, (s) => s.traceFocus);
  const [requests, setRequests] = useState<RequestSummary[] | null>(null);
  const [sel, setSel] = useState<string | null>(focus);
  const [trace, setTrace] = useState<TraceT | null>(null);
  const [err, setErr] = useState<string | null>(null);

  useEffect(() => {
    api.requests(60).then((r) => { setRequests(r.requests); setSel((s) => s ?? r.requests[0]?.id ?? null); }).catch((e) => setErr(e.message));
  }, []);
  useEffect(() => { if (focus) setSel(focus); }, [focus]);
  useEffect(() => {
    if (!sel) return;
    setTrace(null);
    api.trace(sel).then(setTrace).catch((e) => setErr(e.message));
  }, [sel]);

  return (
    <main className="page" id="main">
      <div className="page-inner">
        <header className="page-head">
          <div>
            <h1>Trace</h1>
            <p>How NACH arrived at each answer: what it understood, which model it chose, what it remembered, which tools it ran and who allowed them.</p>
          </div>
        </header>
        {err ? <p className="empty-line">Couldn't load the trace: {err}</p> : null}
        <div className="split">
          <nav aria-label="Requests">
            {requests === null ? <p className="empty-line">Loading requests…</p> : requests.length === 0 ? <p className="empty-line">No requests yet. Ask NACH something on the Talk page.</p> : (
              <ul className="req-list">
                {requests.map((r) => (
                  <li key={r.id}>
                    <button type="button" aria-current={r.id === sel ? "true" : undefined} onClick={() => setSel(r.id)}>
                      <span className="r-text">{firstLine(r.text, 140)}</span>
                      <span className="r-meta" data-status={r.status}>{when(r.ts)} · {r.channel} · {r.status}{r.latency_ms ? ` · ${secs(r.latency_ms)}` : ""}</span>
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </nav>
          <section className="trace" aria-live="polite">{trace ? <TraceDetail t={trace} /> : sel ? <p className="empty-line">Loading…</p> : null}</section>
        </div>
        <Measures />
      </div>
    </main>
  );
}

function TraceDetail({ t }: { t: TraceT }) {
  const recv = t.events.find((e) => e.type === "request.received");
  const { spans: rows, total } = spans(t.events);
  return (
    <>
      <h2>{firstLine(recv?.payload.text ?? t.request_id, 200)}</h2>
      <p className="t-meta"><span>{when(t.events[0]?.ts)}</span><span>{recv?.payload.channel}</span><span>{secs(total * 1000)}</span><span>{t.request_id}</span></p>
      <h3 className="section-title">Why</h3>
      <ol className="why">{t.why.map((w, i) => <li key={i}>{w}</li>)}</ol>
      {rows.length > 1 ? (
        <>
          <h3 className="section-title">Where the time went</h3>
          <div className="waterfall" role="list">
            {rows.map((s, i) => (
              <div key={i} className="wf-row" data-kind={s.kind} role="listitem">
                <span className="wf-name" title={s.name}>{s.name}</span>
                <span className="wf-track" aria-hidden="true">
                  <span className="wf-bar" style={{ left: `${(s.start / total) * 100}%`, width: `${Math.max(0.4, ((s.end - s.start) / total) * 100)}%` }} />
                </span>
                <span className="wf-ms">{secs((s.end - s.start) * 1000)}</span>
              </div>
            ))}
          </div>
        </>
      ) : null}
      <details className="disclose">
        <summary><Icon name="chev" /> Every event ({t.events.length})</summary>
        <table className="events">
          <thead><tr><th>At</th><th>Event</th><th>Detail</th></tr></thead>
          <tbody>
            {t.events.map((e, i) => {
              const full = JSON.stringify(e.payload);
              return (
                <tr key={i}>
                  <td className="num">+{secs((e.ts - t.events[0].ts) * 1000)}</td>
                  <td>{e.type}</td>
                  <td>{full.length > 120 ? <details><summary>{full.slice(0, 120)}…</summary>{full}</details> : full}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </details>
    </>
  );
}

function Measures() {
  const [m, setM] = useState<Metrics | null>(null);
  const [audit, setAudit] = useState<AuditRow[]>([]);
  const load = useCallback(() => {
    api.metrics().then(setM).catch(() => {});
    api.audit(30).then((a) => setAudit(a.audit)).catch(() => {});
  }, []);
  useEffect(load, [load]);
  if (!m) return null;
  const rq = m.requests;
  const cells: [string, string][] = [
    ["Answered", String(rq.done)], ["Failed", String(rq.failed)],
    ["Typical answer", rq.p50_ms ? secs(rq.p50_ms) : "—"], ["Slowest 5%", rq.p95_ms ? secs(rq.p95_ms) : "—"],
    ["Model fallbacks", String(m.model_failures)], ["Tool retries", String(m.tool_retries)],
    ["Permissions denied", String(m.permission_denials)], ["Server memory", m.process_rss_mb ? `${Math.round(m.process_rss_mb)} MB` : "—"],
    ...Object.entries(m.models).map(([k, v]) => [`${k} model`, `${v.calls} call${v.calls === 1 ? "" : "s"} · ${v.p50_ms ? secs(v.p50_ms) : "—"}`] as [string, string]),
  ];
  return (
    <details className="disclose">
      <summary><Icon name="chev" /> Measures and the permission log</summary>
      <dl className="measures">
        {cells.map(([k, v]) => <div key={k} className="measure"><dt>{k}</dt><dd>{v}</dd></div>)}
      </dl>
      <h3 className="section-title">Permission log</h3>
      <ul className="audit">
        {[...audit].reverse().slice(0, 20).map((a, i) => (
          <li key={i}>
            <b>{a.tool}</b>
            <span className={a.decision}>{a.decision}</span>
            <span className="a-by">level {a.level} · {a.by}</span>
            <span className="a-when num">{when(a.ts)}</span>
          </li>
        ))}
      </ul>
    </details>
  );
}
