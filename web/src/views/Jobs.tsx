// Jobs: reminders and background work, what's next, what ran, and the controls to pause or stop it.
import { useEffect, useState } from "react";
import { api } from "../lib/api";
import { when } from "../lib/format";
import { announce, app, refreshJobs } from "../lib/session";
import { useStore } from "../lib/store";
import type { Job } from "../lib/types";

export function Jobs() {
  const jobs = useStore(app, (s) => s.jobs);
  const runs = useStore(app, (s) => s.runs);
  useEffect(() => { void refreshJobs(); }, []);
  return (
    <main className="page" id="main">
      <div className="page-inner">
        <header className="page-head">
          <div>
            <h1>Jobs</h1>
            <p>Reminders and work NACH does on its own schedule. Each job can only use the tools you approved for it.</p>
          </div>
        </header>
        {jobs.length === 0 ? (
          <p className="empty-line">No jobs yet. Try “remind me every weekday at 9 to plan the day” on the Talk page.</p>
        ) : (
          <table className="jobs-table">
            <thead><tr><th>Job</th><th>When</th><th>Next</th><th>Last</th><th>May use</th><th><span className="sr">Actions</span></th></tr></thead>
            <tbody>{jobs.map((j) => <JobRow key={j.id} j={j} />)}</tbody>
          </table>
        )}
        <h2 className="section-title">Recent runs</h2>
        {runs.length === 0 ? <p className="empty-line">Nothing has run yet.</p> : (
          <ul className="runs">
            {runs.slice(0, 30).map((r, i) => (
              <li key={i}>
                <span className="r-time">{when(r.started)}</span>
                <span className="r-status" data-s={r.status}>{r.status}</span>
                <span className="r-out" title={r.error || r.output || ""}>{r.name ? `${r.name}: ` : ""}{r.error || r.output || "—"}</span>
              </li>
            ))}
          </ul>
        )}
      </div>
    </main>
  );
}

function JobRow({ j }: { j: Job }) {
  const [armed, setArmed] = useState(false);
  const act = async (a: "pause" | "resume" | "cancel") => {
    if (a === "cancel" && !armed) { setArmed(true); setTimeout(() => setArmed(false), 4000); return; }
    try { await api.jobAction(j.id, a); await refreshJobs(); announce(a === "cancel" ? "Job cancelled." : a === "pause" ? "Job paused." : "Job resumed."); }
    catch (e) { announce(`Couldn't ${a}: ${(e as Error).message}`, true); }
  };
  const live = j.status === "active" || j.status === "paused";
  return (
    <tr>
      <td>{j.name}</td>
      <td className="mono">{j.schedule}</td>
      <td className="mono">{j.status === "active" ? when(j.next_run) : <span className="state-line" data-s={j.status}>{j.status}</span>}</td>
      <td>{j.last_status ?? "—"}</td>
      <td>{j.approved_tools?.length ? j.approved_tools.join(", ") : "notify only"}</td>
      <td className="acts">
        {j.status === "active" ? <button type="button" className="btn btn-text" onClick={() => act("pause")}>Pause</button> : null}
        {j.status === "paused" ? <button type="button" className="btn btn-text" onClick={() => act("resume")}>Resume</button> : null}
        {live ? <button type="button" className={`btn ${armed ? "btn-ghost btn-danger" : "btn-text"}`} onClick={() => act("cancel")}>{armed ? "Cancel for good" : "Cancel"}</button> : null}
      </td>
    </tr>
  );
}
