// The shell: the Living Core behind everything, the frame around it, and one view at a time.
import { MotionConfig } from "motion/react";
import { useEffect } from "react";
import { Announcer, InstrumentStrip, TabBar, TopBar } from "./components/Chrome";
import { CommandPalette, Sheets } from "./components/Overlays";
import { LivingCore } from "./core/LivingCore";
import { setPlacement } from "./core/placement";
import { app, toggleVoice } from "./lib/session";
import { useStore } from "./lib/store";
import { setPalette, ui, usePhone, useRoute } from "./lib/ui";
import { Jobs } from "./views/Jobs";
import { Memory } from "./views/Memory";
import { Settings } from "./views/Settings";
import { Talk } from "./views/Talk";
import { Trace } from "./views/Trace";

export function App() {
  const view = useRoute();
  const phone = usePhone();
  const empty = useStore(app, (s) => s.restored && s.talk.order.length === 0);

  useEffect(() => {
    setPlacement(view !== "talk" ? "ambient" : phone ? "header" : empty ? "empty" : "stage");
  }, [view, phone, empty]);

  useEffect(() => {
    const titles = { talk: "NACH", trace: "Trace · NACH", memory: "Memory · NACH", jobs: "Jobs · NACH", settings: "Settings · NACH" };
    document.title = titles[view];
  }, [view]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setPalette(!ui.get().palette);
        return;
      }
      const t = e.target as HTMLElement | null;
      const typing = !!t && (t.isContentEditable || /^(INPUT|TEXTAREA|SELECT|BUTTON|A)$/.test(t.tagName));
      if (e.key === " " && !typing && !ui.get().palette && !ui.get().sheet && location.hash.replace(/^#\/?/, "") === "") {
        e.preventDefault();
        void toggleVoice();
      }
    };
    addEventListener("keydown", onKey);
    return () => removeEventListener("keydown", onKey);
  }, []);

  return (
    <MotionConfig reducedMotion="user">
      <LivingCore />
      <a className="sr" href="#main">Skip to content</a>
      <div className="app" data-view={view}>
        <TopBar view={view} />
        {view === "talk" ? <Talk /> : view === "trace" ? <Trace /> : view === "memory" ? <Memory /> : view === "jobs" ? <Jobs /> : <Settings />}
        <InstrumentStrip />
        <TabBar view={view} />
      </div>
      <Sheets />
      <CommandPalette />
      <Announcer />
    </MotionConfig>
  );
}
