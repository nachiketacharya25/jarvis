// Settings: how NACH sounds, how voice listens, how to pair the phone, what macOS lets it do.
import * as Slider from "@radix-ui/react-slider";
import { useEffect, useState } from "react";
import { api } from "../lib/api";
import { app, setVoiceMode } from "../lib/session";
import { useStore } from "../lib/store";

const HINT: Record<string, string> = {
  humor: "How often a dry line shows up",
  sarcasm: "Deadpan edge, never at your expense",
  formality: "Friend to formal register",
  directness: "Softened to blunt",
  verbosity: "Terse to thorough",
  proactivity: "How readily NACH offers next steps and notices",
};

export function Settings() {
  const sys = useStore(app, (s) => s.system);
  const voice = useStore(app, (s) => s.voice);
  const [traits, setTraits] = useState<Record<string, number> | null>(null);
  const [status, setStatus] = useState("");
  const [qr, setQr] = useState<{ url: string; svg: string } | null>(null);

  useEffect(() => { if (sys && !traits) setTraits(sys.personality); }, [sys, traits]);
  useEffect(() => { api.pairQr().then(setQr).catch(() => setQr(null)); }, []);

  const save = async () => {
    if (!traits) return;
    try { await api.personality(traits); setStatus("Saved. NACH sounds like this from the next reply."); }
    catch (e) { setStatus(`Couldn't save: ${(e as Error).message}`); }
  };

  return (
    <main className="page" id="main">
      <div className="page-inner">
        <header className="page-head">
          <div>
            <h1>Settings</h1>
            <p>NACH's character, how it listens, and the devices that can reach it.</p>
          </div>
        </header>
        <div className="settings">
          <section aria-labelledby="pers-h">
            <h2 id="pers-h">Personality</h2>
            <p className="lede">Style only. These never change facts, safety or what NACH is allowed to do.</p>
            {traits ? Object.entries(traits).map(([k, v]) => (
              <div key={k} className="trait">
                <label id={`t-${k}`}>{k}</label>
                <Slider.Root className="slider" value={[Math.round(v)]} min={0} max={100} step={5} aria-labelledby={`t-${k}`}
                  onValueChange={([n]) => { setTraits((t) => ({ ...t!, [k]: n })); setStatus(""); }}>
                  <Slider.Track className="slider-track"><Slider.Range className="slider-range" /></Slider.Track>
                  <Slider.Thumb className="slider-thumb" aria-labelledby={`t-${k}`} />
                </Slider.Root>
                <output className="num" aria-hidden="true">{Math.round(v)}</output>
                <p className="hint">{HINT[k] ?? ""}</p>
              </div>
            )) : <p className="empty-line">Loading…</p>}
            <div className="save-row">
              <button type="button" className="btn btn-cyan" onClick={save} disabled={!traits}>Save personality</button>
              <span className="muted" role="status">{status}</span>
            </div>
          </section>
          <div>
            <section aria-labelledby="voice-h">
              <h2 id="voice-h">Voice</h2>
              <p className="lede">{voice.supported ? "How NACH listens when you talk to it here." : "Voice works on the Mac itself: browsers only allow the microphone on localhost or HTTPS."}</p>
              <div className="radio-row" role="radiogroup" aria-labelledby="voice-h">
                <label className="radio">
                  <input type="radio" name="vm" checked={voice.mode === "conversation"} onChange={() => setVoiceMode("conversation")} />
                  <span><b>Conversation</b><span>Listens continuously once you start. Talk over NACH to interrupt it.</span></span>
                </label>
                <label className="radio">
                  <input type="radio" name="vm" checked={voice.mode === "wake"} onChange={() => setVoiceMode("wake")} />
                  <span><b>Wake word</b><span>Waits for “NACH…” before it listens.</span></span>
                </label>
              </div>
            </section>
            <section aria-labelledby="pair-h">
              <h2 id="pair-h" className="section-title">Pair your phone</h2>
              <div className="pair">
                <div className="pair-qr" aria-label="Pairing code">{qr ? <span dangerouslySetInnerHTML={{ __html: qr.svg }} /> : <span className="muted">…</span>}</div>
                <div>
                  <p>Scan this on your phone, on the same Wi-Fi. Anyone with this code can talk to NACH, so keep it to yourself.</p>
                  {qr ? <code>{qr.url}</code> : null}
                </div>
              </div>
            </section>
            {sys?.mac ? (
              <section aria-labelledby="mac-h">
                <h2 id="mac-h" className="section-title">What macOS allows</h2>
                <ul className="perm-list">
                  <li><span>Screen Recording, so NACH can see your screen</span><span>{label(sys.mac.screen_recording)}</span></li>
                  <li><span>Accessibility, so NACH can click and type for you</span><span>{label(sys.mac.accessibility)}</span></li>
                </ul>
              </section>
            ) : null}
          </div>
        </div>
      </div>
    </main>
  );
}

const label = (v: boolean | null) => (v === null ? "unknown" : v ? "allowed" : "not allowed");
