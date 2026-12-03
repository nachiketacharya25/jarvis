// Sheets (notices, jobs, system on the phone) and the ⌘K palette: detail on demand, never always-on panels.
import * as Dialog from "@radix-ui/react-dialog";
import { Command } from "cmdk";
import { Fragment, useEffect, useState } from "react";
import { firstLine, when } from "../lib/format";
import { acceptOffer, app, ask, toggleVoice } from "../lib/session";
import { useStore } from "../lib/store";
import { href, openSheet, setPalette, showTrace, ui, VIEWS } from "../lib/ui";
import { chatModels, useCounts } from "./Chrome";
import { Icon } from "./Icon";

function Sheet({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <Dialog.Portal>
      <Dialog.Overlay className="overlay" />
      <Dialog.Content className="sheet" aria-describedby={undefined}>
        <div className="sheet-head">
          <Dialog.Title asChild><h2>{title}</h2></Dialog.Title>
          <Dialog.Close className="icon-btn" aria-label="Close"><Icon name="close" /></Dialog.Close>
        </div>
        <div className="sheet-body">{children}</div>
      </Dialog.Content>
    </Dialog.Portal>
  );
}

function Notices() {
  const notices = useStore(app, (s) => s.notices);
  const items = [...notices].reverse().slice(0, 30);
  if (!items.length) return <p className="empty-line">Nothing yet. When NACH holds something back, it's listed here with the reason.</p>;
  return (
    <>
      {items.map((n) => (
        <article key={n.id} className="notice" data-priority={n.priority}>
          <div className="n-title">{n.title}</div>
          {n.body ? <p className="n-body">{n.body}</p> : null}
          <p className="n-why">{when(n.ts)} · {n.status}, {n.reason}</p>
          {n.action && n.status !== "accepted" ? (
            <div className="n-act">
              <button type="button" className="btn btn-cyan" onClick={() => { openSheet(null); location.hash = "#/"; void acceptOffer(n.id); }}>Do it</button>
            </div>
          ) : null}
        </article>
      ))}
    </>
  );
}

function Jobs() {
  const jobs = useStore(app, (s) => s.jobs);
  const active = jobs.filter((j) => j.status === "active").sort((a, b) => (a.next_run ?? 0) - (b.next_run ?? 0));
  if (!active.length) return <p className="empty-line">No reminders or scheduled work. Try “remind me every weekday at 9 to plan the day”.</p>;
  return (
    <>
      {active.map((j) => (
        <div key={j.id} className="jobrow">
          <span className="j-name">{j.name}</span>
          <span className="j-when">{when(j.next_run)}</span>
          <span className="j-sched">{j.schedule}</span>
        </div>
      ))}
      <p><a href={href("jobs")} onClick={() => openSheet(null)}>All jobs and runs</a></p>
    </>
  );
}

function System() {
  const sys = useStore(app, (s) => s.system);
  const counts = useCounts();
  return (
    <>
      <section className="sheet-section">
        <h3>Models</h3>
        <dl className="readout">
          {chatModels(sys).map((m) => <Fragment key={m.id}><dt>{m.id}</dt><dd>{m.state}</dd></Fragment>)}
          <dt>Memory free</dt><dd>{sys ? `${sys.free_ram_gb.toFixed(1)} of ${sys.total_ram_gb} GB` : "…"}</dd>
          <dt>Background</dt><dd>{sys ? (sys.daemon ? "running" : "stopped") : "…"}</dd>
        </dl>
      </section>
      <section className="sheet-section">
        <h3>Notices · {counts.notices}</h3>
        <Notices />
      </section>
      <section className="sheet-section">
        <h3>Jobs · {counts.jobs}</h3>
        <Jobs />
      </section>
    </>
  );
}

export function Sheets() {
  const sheet = useStore(ui, (s) => s.sheet);
  return (
    <Dialog.Root open={!!sheet} onOpenChange={(o) => { if (!o) openSheet(null); }}>
      {sheet === "notices" ? <Sheet title="Notices"><Notices /></Sheet> : null}
      {sheet === "jobs" ? <Sheet title="Jobs"><Jobs /></Sheet> : null}
      {sheet === "system" ? <Sheet title="NACH"><System /></Sheet> : null}
    </Dialog.Root>
  );
}

const QUICK = [
  "What's on my screen right now?",
  "What's in my ~/Downloads/Projects folder?",
  "Summarise the PDFs that landed in Downloads today",
  "What do you remember about my projects?",
];

export function CommandPalette() {
  const open = useStore(ui, (s) => s.palette);
  const turns = useStore(app, (s) => s.talk);
  const voice = useStore(app, (s) => s.voice);
  const [q, setQ] = useState("");
  useEffect(() => { if (!open) setQ(""); }, [open]);
  const run = (fn: () => void) => { setPalette(false); fn(); };
  const recent = turns.order.slice(-6).reverse().map((k) => turns.turns[k]).filter((t) => t.rid);
  return (
    <Command.Dialog open={open} onOpenChange={setPalette} label="Command palette" overlayClassName="overlay" contentClassName="palette">
      <Command.Input value={q} onValueChange={setQ} placeholder="Ask NACH, or jump somewhere…" />
      <Command.List>
        <Command.Group heading="Go to">
          {VIEWS.map((v) => (
            <Command.Item key={v.id} value={`go ${v.label}`} onSelect={() => run(() => { location.hash = href(v.id); })}>
              <Icon name={v.icon} /> {v.label}
            </Command.Item>
          ))}
          <Command.Item value="open notices" onSelect={() => run(() => openSheet("notices"))}><Icon name="bell" /> Notices</Command.Item>
        </Command.Group>
        <Command.Group heading="Voice">
          <Command.Item value="voice talk microphone" disabled={!voice.supported} onSelect={() => run(() => void toggleVoice())}>
            <Icon name="mic" /> {voice.state === "off" ? "Start talking" : "Stop voice"}
            <span className="hint">{voice.supported ? "Space" : "Mac only"}</span>
          </Command.Item>
        </Command.Group>
        <Command.Group heading="Quick asks">
          {QUICK.map((s) => (
            <Command.Item key={s} value={`quick ${s}`} onSelect={() => run(() => { location.hash = "#/"; ask(s); })}>
              <Icon name="talk" /> {s}
            </Command.Item>
          ))}
        </Command.Group>
        {recent.length ? (
          <Command.Group heading="Explain a recent request">
            {recent.map((t) => (
              <Command.Item key={t.key} value={`trace ${t.text}`} onSelect={() => run(() => showTrace(t.rid!))}>
                <Icon name="trace" /> {firstLine(t.text, 70)}
              </Command.Item>
            ))}
          </Command.Group>
        ) : null}
        {q.trim() ? (
          <Command.Group heading="Ask NACH">
            <Command.Item value={`ask ${q}`} onSelect={() => run(() => { location.hash = "#/"; ask(q.trim()); })}>
              <Icon name="send" /> Ask NACH “{firstLine(q, 60)}”<span className="hint">↵</span>
            </Command.Item>
          </Command.Group>
        ) : null}
      </Command.List>
    </Command.Dialog>
  );
}
