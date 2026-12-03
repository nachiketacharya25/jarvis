// One exchange: the user's line, NACH's reply streaming in front of the Core, and a one-line activity trail
// that opens into the evidence (progressive disclosure: state → action → details → trace).
import { AnimatePresence, motion } from "motion/react";
import { useId, useState } from "react";
import { actOf, LEVEL, secs, words } from "../lib/format";
import { Markdown } from "../lib/md";
import { answerPrompt, app } from "../lib/session";
import { useStore } from "../lib/store";
import type { Prompt, ToolRun, Turn } from "../lib/turns";
import { showTrace, useNow } from "../lib/ui";
import { Icon } from "./Icon";

export function TurnView({ k }: { k: string }) {
  const turn = useStore(app, (s) => s.talk.turns[k]);
  const prompts = useStore(app, (s) => s.talk.prompts);
  const now = useNow(!turn.done);
  const mine = Object.values(prompts).filter((p) => p.request_id && p.request_id === turn.rid);
  const waiting = mine.find((p) => !p.answer); // permission events can overtake tool events on the wire
  const [userText, att] = splitAttachments(turn.text);
  return (
    <motion.article
      className="turn"
      data-failed={turn.ok ? undefined : ""}
      aria-label={`You asked: ${userText}`}
      initial={turn.replay ? false : { opacity: 0, y: 10 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.5, ease: [0.22, 1, 0.36, 1] }}
    >
      <p className="turn-user">
        {userText}
        {att ? <span className="att"> · {att}</span> : null}
        {turn.channel !== "chat" ? <span className="att"> · by {turn.channel}</span> : null}
      </p>
      {turn.reply ? (
        <div className="turn-reply" aria-live={turn.done ? undefined : "off"}>
          <Markdown text={turn.reply} caret={!turn.done} />
        </div>
      ) : !turn.done ? (
        <p className="turn-doing">
          {waiting ? "Waiting for your permission" : turn.doing ?? "Working"}
          <span className="elapsed num">{secs(now - turn.started)}</span>
        </p>
      ) : null}
      <Trail turn={turn} now={now} waitingTool={waiting?.tool} />
      {turn.banner ? <p className="banner"><b>{turn.banner.label}</b>{turn.banner.text}</p> : null}
      {mine.map((p) => <Consent key={p.id} p={p} />)}
    </motion.article>
  );
}

function splitAttachments(text: string): [string, string | null] {
  const m = text.match(/^([\s\S]*?)\n\[([^\]]+)\]$/);
  return m ? [m[1], m[2]] : [text, null];
}

function toolLabel(r: ToolRun, now: number, waiting: boolean) {
  if (r.state === "running" && waiting) return <>{r.tool} waiting for you<span className="double" aria-hidden="true" /></>;
  if (r.state === "running") return <>{r.tool} running <span className="num">{secs(now - r.started)}</span><span className="dash" aria-hidden="true" /></>;
  if (r.state === "failed") return <><s>{r.tool}</s><span className="reason">{words(r.failure ?? "failed")}</span></>;
  return <>{r.tool}{r.ms != null ? <span className="ms num">{secs(r.ms)}</span> : null}</>;
}

function Trail({ turn, now, waitingTool }: { turn: Turn; now: number; waitingTool?: string }) {
  const [open, setOpen] = useState(false);
  // Core reports the model's role (fast, general…); show the model itself.
  const model = useStore(app, (s) => (turn.model ? s.system?.models[turn.model]?.id ?? turn.model : undefined));
  const id = useId();
  const lead = turn.steps.length ? `plan · ${turn.steps.length} step${turn.steps.length === 1 ? "" : "s"}` : turn.intent ? words(turn.intent) : null;
  const tools = turn.tools.length > 4 ? turn.tools.slice(-4) : turn.tools;
  const hidden = turn.tools.length - tools.length;
  const expandable = turn.tools.length || turn.steps.length || turn.recalled.length || turn.noted.length;
  if (!lead && !turn.tools.length && !(turn.done && model)) return null;
  const items = (
    <>
      {lead ? <span className="trail-item">{lead}</span> : null}
      {turn.done && model ? <span className="trail-item">{model}</span> : null}
      {hidden > 0 ? <span className="trail-item">+{hidden} earlier</span> : null}
      {tools.map((r, i) => (
        <span key={`${r.key}-${i}`} className="trail-item" data-state={r.state === "running" && r.tool === waitingTool ? "waiting" : r.state}>
          {toolLabel(r, now, r.state === "running" && r.tool === waitingTool)}
        </span>
      ))}
      {turn.recalled.length ? <span className="trail-item">recalled {turn.recalled.length}</span> : null}
      {turn.noted.length ? <span className="trail-item">noted {turn.noted.length}</span> : null}
    </>
  );
  return (
    <>
      <div className="trail">
        {expandable ? (
          <button type="button" className="trail-btn" aria-expanded={open} aria-controls={id} onClick={() => setOpen(!open)}>
            {items}
            <span className="sr">{open ? ", hide what NACH did" : ", show what NACH did"}</span>
          </button>
        ) : items}
      </div>
      <AnimatePresence initial={false}>
        {open ? (
          <motion.div key="detail" initial={{ opacity: 0, height: 0 }} animate={{ opacity: 1, height: "auto" }} exit={{ opacity: 0, height: 0 }}
            transition={{ duration: 0.3, ease: [0.22, 1, 0.36, 1] }} style={{ overflow: "hidden" }}>
            <Detail id={id} turn={turn} now={now} />
          </motion.div>
        ) : null}
      </AnimatePresence>
    </>
  );
}

function Detail({ id, turn, now }: { id: string; turn: Turn; now: number }) {
  return (
    <div className="detail" id={id}>
      {turn.steps.length ? (
        <section>
          <h3>Plan</h3>
          <ol>
            {turn.steps.map((s) => (
              <li key={s.id} className="step" data-state={s.state}>
                <span className="step-mark" aria-hidden="true" />
                <span><span className="step-text">{s.description}</span><span className="agent">{s.agent}</span>
                  {s.note ? <span className="agent"> · {s.note}</span> : null}
                  <span className="sr"> ({s.state})</span></span>
              </li>
            ))}
          </ol>
        </section>
      ) : null}
      {turn.tools.length ? (
        <section>
          <h3>Tools</h3>
          <ul>
            {turn.tools.map((r, i) => (
              <li key={`${r.key}-${i}`} className="tool-row">
                <span className="t-head">{r.tool} <span className="t-meta">{r.state === "running" ? `running ${secs(now - r.started)}` : r.state === "ok" ? `ok · ${secs(r.ms ?? 0)}` : `failed · ${words(r.failure ?? "")}`}</span></span>
                {r.level != null ? <span className="t-meta">level {r.level} {LEVEL[r.level] ?? ""}{r.by ? ` · ${r.by}` : ""}</span> : null}
                {Object.keys(r.args).length ? <span className="t-ev">{JSON.stringify(r.args).slice(0, 240)}</span> : null}
                {r.state === "ok" && r.evidence ? <span className="t-ev">{r.evidence}</span> : null}
                {r.state === "failed" && r.error ? <span className="t-ev">{r.error}</span> : null}
              </li>
            ))}
          </ul>
        </section>
      ) : null}
      {turn.recalled.length ? (
        <section>
          <h3>Remembered</h3>
          <ul>{turn.recalled.map((m, i) => <li key={i}>“{m}”</li>)}</ul>
        </section>
      ) : null}
      {turn.noted.length ? (
        <section>
          <h3>Noted for later</h3>
          <ul>{turn.noted.map((m, i) => <li key={i}>{m.content} <span className="muted">· {m.kind}</span></li>)}</ul>
        </section>
      ) : null}
      {turn.rid ? (
        <p className="detail-foot">
          <button type="button" className="btn btn-text" onClick={() => showTrace(turn.rid!)}>
            Explain this request in Trace <Icon name="send" />
          </button>
        </p>
      ) : null}
    </div>
  );
}

function Consent({ p }: { p: Prompt }) {
  const now = useNow(!p.answer, 1000);
  const question = p.kind === "plan" ? (p.summary ? `Run this plan: ${p.summary}?` : "Run this plan?") : `Allow NACH to ${actOf(p.tool ?? "act")}?`;
  if (p.answer) {
    const said = p.answer === "deny" ? "You denied this" : p.answer === "session" ? "Allowed for this session" : "Allowed once";
    return (
      <section className="consent" data-resolved="" aria-label="Permission answered">
        <h3>{said} · <span className="muted">{question}</span></h3>
      </section>
    );
  }
  const left = Math.max(0, Math.round((p.deadline - now) / 1000));
  const target = consentTarget(p);
  const reason = consentReason(p.reason, target);
  const args = p.kind !== "plan" && p.args && Object.keys(p.args).length ? JSON.stringify(p.args, null, 2).slice(0, 1200) : null;
  return (
    <motion.section className="consent" data-level={p.level} role="group" aria-labelledby={`q-${p.id}`}
      initial={{ opacity: 0, y: 8, scale: 0.985 }} animate={{ opacity: 1, y: 0, scale: 1 }} transition={{ type: "spring", stiffness: 380, damping: 30 }}
      ref={(el) => { if (el && !el.dataset.seen) { el.dataset.seen = "1"; el.scrollIntoView({ block: "center", behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" }); } }}>
      <h3 id={`q-${p.id}`}>{question}</h3>
      <p className="c-meta">Level {p.level} · {LEVEL[p.level] ?? ""} · denies in <span className="num">{left}</span> s</p>
      {target ? <p className="c-target">{target}</p> : null}
      {reason ? <p className="c-reason">{reason}</p> : null}
      {args ? <details className="c-details"><summary>All arguments</summary><pre className="c-args">{args}</pre></details> : null}
      <div className="c-actions">
        <button type="button" className="btn btn-primary" onClick={() => answerPrompt(p.id, "once")}>Allow once</button>
        {p.level === 3 && p.kind === "tool" ? <button type="button" className="btn btn-ghost" onClick={() => answerPrompt(p.id, "session")}>This session</button> : null}
        <button type="button" className="btn btn-text" onClick={() => answerPrompt(p.id, "deny")}>Deny</button>
      </div>
    </motion.section>
  );
}

/** The one thing a prompt acts on, in a line (the full arguments stay one click away). */
function consentTarget(p: Prompt): string | null {
  if (p.kind === "plan") return null;
  const a = (p.args ?? {}) as Record<string, unknown>;
  const v = a.path ?? a.paths ?? a.command ?? a.url ?? a.app ?? a.name ?? a.query ?? a.text;
  if (Array.isArray(v)) return v.map(String).join(", ");
  return typeof v === "string" ? v : null;
}

/** The reason, minus what the prompt already shows: no "fs_trash is level 3", no repeat of the target path. */
function consentReason(reason: string, target: string | null): string | null {
  if (/^\w+ is level \d/.test(reason)) return null;
  const trimmed = target ? reason.replace(/:\s*[~/]\S*$/, "") : reason;
  return trimmed ? trimmed[0].toUpperCase() + trimmed.slice(1) : null;
}

/** A prompt whose request isn't on screen (another client's, or a background job's). */
export function LoosePrompts() {
  const prompts = useStore(app, (s) => s.talk.prompts);
  const byRid = useStore(app, (s) => s.talk.byRid);
  const loose = Object.values(prompts).filter((p) => !p.answer && !(p.request_id && byRid[p.request_id]));
  return <>{loose.map((p) => <Consent key={p.id} p={p} />)}</>;
}
