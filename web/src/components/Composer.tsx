// One field between two hairlines: attach, ask, talk. Enter sends; Shift+Enter breaks the line.
import { useRef, useState } from "react";
import { api } from "../lib/api";
import { announce, app, ask, toggleVoice } from "../lib/session";
import { useStore } from "../lib/store";
import type { Attachment } from "../lib/types";
import { Icon } from "./Icon";

type Chip = { id: number; name: string; state: "uploading" | "ready"; att?: Attachment };
let chipId = 0;

export function Composer() {
  const [text, setText] = useState("");
  const [chips, setChips] = useState<Chip[]>([]);
  const [drag, setDrag] = useState(false);
  const area = useRef<HTMLTextAreaElement>(null);
  const file = useRef<HTMLInputElement>(null);
  const voice = useStore(app, (s) => s.voice);
  const link = useStore(app, (s) => s.link);

  const autosize = () => {
    const el = area.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, innerHeight * 0.34)}px`;
  };

  const upload = async (f: File) => {
    const id = ++chipId;
    setChips((c) => [...c, { id, name: f.name, state: "uploading" }]);
    try {
      const att = await api.upload(f);
      setChips((c) => c.map((x) => (x.id === id ? { ...x, state: "ready", att } : x)));
    } catch (err) {
      setChips((c) => c.filter((x) => x.id !== id));
      announce(`Couldn't attach ${f.name}: ${(err as Error).message}`, true);
    }
  };

  const submit = () => {
    const t = text.trim();
    if (!t || chips.some((c) => c.state === "uploading")) return;
    if (!ask(t, chips.flatMap((c) => (c.att ? [c.att] : [])))) return;
    setText("");
    setChips([]);
    requestAnimationFrame(autosize);
  };

  const listening = voice.state !== "off";
  return (
    <form
      className="composer"
      data-drag={drag ? "" : undefined}
      onSubmit={(e) => { e.preventDefault(); submit(); }}
      onDragOver={(e) => { e.preventDefault(); setDrag(true); }}
      onDragLeave={() => setDrag(false)}
      onDrop={(e) => { e.preventDefault(); setDrag(false); [...e.dataTransfer.files].forEach(upload); }}
    >
      {listening ? <p className="voice-note" aria-live="polite">{voice.label}</p> : null}
      {chips.length ? (
        <div className="chips">
          {chips.map((c) => (
            <span key={c.id} className="chip" data-state={c.state}>
              {c.state === "uploading" ? `${c.name}, uploading` : c.name}
              <button type="button" aria-label={`Remove ${c.name}`} onClick={() => setChips((x) => x.filter((y) => y.id !== c.id))}><Icon name="close" /></button>
            </span>
          ))}
        </div>
      ) : null}
      <div className="composer-row">
        <button type="button" className="attach" aria-label="Attach a file" onClick={() => file.current?.click()}><Icon name="clip" /></button>
        <input ref={file} type="file" multiple hidden onChange={(e) => { [...(e.target.files ?? [])].forEach(upload); e.target.value = ""; }} />
        <label htmlFor="ask" className="sr">Ask NACH</label>
        <textarea
          id="ask"
          ref={area}
          rows={1}
          value={text}
          placeholder={link === "unpaired" ? "Pair this device to talk to NACH" : "Ask NACH, or drop a file"}
          disabled={link === "unpaired"}
          onChange={(e) => { setText(e.target.value); autosize(); }}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); submit(); }
          }}
        />
        {text.trim() ? (
          <button type="submit" className="send" aria-label="Send to NACH" disabled={chips.some((c) => c.state === "uploading")}><Icon name="send" /></button>
        ) : null}
        <button
          type="button"
          className="mic"
          aria-pressed={listening}
          data-state={voice.state}
          aria-label={!voice.supported ? "Voice works on the Mac itself" : listening ? `Stop voice (${voice.label})` : "Talk to NACH"}
          title={!voice.supported ? "Voice works on the Mac itself: browsers only allow the microphone on localhost or HTTPS." : undefined}
          onClick={() => void toggleVoice()}
        >
          <Icon name="mic" />
        </button>
      </div>
    </form>
  );
}
