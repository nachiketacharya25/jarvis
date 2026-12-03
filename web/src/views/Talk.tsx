// The stage: the conversation happens inside the Core's light.
import { useEffect, useRef, useState } from "react";
import { Composer } from "../components/Composer";
import { LoosePrompts, TurnView } from "../components/Turn";
import { app, ask, toggleVoice } from "../lib/session";
import { useStore } from "../lib/store";

const SUGGESTIONS = [
  "What's in my ~/Downloads/Projects folder?",
  "What's on my screen right now?",
  "Summarise what changed in my vault today",
  "Remind me in 30 minutes to stretch",
];

function greeting() {
  const h = new Date().getHours();
  return h < 5 ? "Still up?" : h < 12 ? "Good morning." : h < 18 ? "Good afternoon." : "Good evening.";
}

export function Talk() {
  const order = useStore(app, (s) => s.talk.order);
  const restored = useStore(app, (s) => s.restored);
  const link = useStore(app, (s) => s.link);
  const voiceOk = useStore(app, (s) => s.voice.supported);
  const scroller = useRef<HTMLDivElement>(null);
  const pinned = useRef(true);
  const [dense, setDense] = useState(false);

  // Stay with the newest words while the user is at the bottom; leave them alone when they've scrolled up.
  useEffect(() => {
    const el = scroller.current;
    if (!el) return;
    el.scrollTop = el.scrollHeight;
    // Once the conversation overflows, text crosses the Core's brightest light: deepen the reading band.
    const measure = () => setDense(el.scrollHeight > el.clientHeight + 8);
    const ro = new ResizeObserver(measure);
    ro.observe(el);
    measure();
    const off = app.subscribe(() => {
      requestAnimationFrame(() => {
        if (pinned.current) el.scrollTop = el.scrollHeight;
        measure();
      });
    });
    return () => { off(); ro.disconnect(); };
  }, []);

  const empty = restored && order.length === 0;
  return (
    <main className="stage" id="main" aria-label="Conversation with NACH" data-dense={dense ? "" : undefined}>
      <div className="reading-band" aria-hidden="true" />
      <div
        className="scroller"
        ref={scroller}
        onScroll={(e) => {
          const el = e.currentTarget;
          pinned.current = el.scrollHeight - el.scrollTop - el.clientHeight < 140;
        }}
      >
        <div className="column" data-empty={empty ? "" : undefined}>
          {link === "unpaired" ? (
            <div className="unpaired">
              <h1>This device isn't paired with NACH.</h1>
              <p>On your Mac, run <code>nach pair</code> and scan the code, or open the link it prints.</p>
            </div>
          ) : empty ? (
            <div className="empty">
              <button type="button" className="core-hit" onClick={() => void toggleVoice()}
                aria-label={voiceOk ? "Talk to NACH by voice" : "Voice works on the Mac itself"} />
              <h1>{greeting()}</h1>
              <p>{voiceOk ? "Ask me anything, or tap the core and talk." : "Ask me anything. Voice works on the Mac itself."}</p>
              <div className="suggestions">
                {SUGGESTIONS.map((s) => <button key={s} type="button" className="suggestion" onClick={() => ask(s)}>{s}</button>)}
              </div>
            </div>
          ) : (
            order.map((k) => <TurnView key={k} k={k} />)
          )}
          <LoosePrompts />
        </div>
      </div>
      <Composer />
    </main>
  );
}
