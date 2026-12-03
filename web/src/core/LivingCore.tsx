// NACH's presence: a full-bleed canvas behind everything, driven every frame by NACH's real state.
import { useEffect, useRef, useState } from "react";
import { app } from "../lib/session";
import { useStore } from "../lib/store";
import { runningTools } from "../lib/turns";
import { voiceIO } from "../lib/voice";
import { deriveMode, ease, MODE_PARAMS, stillFrame, targets, type CoreMode, type Params } from "./coreState";
import { layoutFor, placement } from "./placement";
import { CoreRenderer } from "./renderer";

const devParam = (k: string) => (import.meta.env.DEV ? new URLSearchParams(location.search).get(k) : null);

export function LivingCore() {
  const ref = useRef<HTMLCanvasElement>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    const canvas = ref.current;
    if (!canvas) return;
    const r = CoreRenderer.create(canvas);
    if (!r) { setFailed(true); return; }
    const reduce = matchMedia("(prefers-reduced-motion: reduce)");
    const freezeParam = devParam("freeze");
    const freeze = freezeParam != null ? Number(freezeParam) || 0 : null;
    const forced = devParam("core") as CoreMode | null;

    let cur: Params = { ...MODE_PARAMS.idle, bright: 0 }; // light comes up from dark on load
    let last = performance.now();
    let time = 8; // start mid-drift so the first frame already looks settled
    let spinAngle = 0, flowTime = 0, level = 0, lastDraw = 0, raf = 0;
    let stillKey = "";

    const resize = () => {
      const rect = canvas.getBoundingClientRect();
      r.resize(rect.width, rect.height, window.devicePixelRatio || 1);
      stillKey = "";
    };
    const ro = new ResizeObserver(resize);
    ro.observe(canvas);
    resize();

    const frame = (now: number) => {
      raf = requestAnimationFrame(frame);
      const s = app.get();
      const mode = forced ?? deriveMode(s, Date.now());
      const [w, h] = r.cssSize;
      const base = layoutFor(placement.get().kind, w, h);
      // Needs-you lights the interior with amber on every placement (the attention state is the exception to calm).
      const geo = mode === "needs" ? { ...base, heartScale: Math.max(base.heartScale, 0.62) } : base;

      if (reduce.matches || freeze != null) {
        // One still frame per state; redrawn only when the state, size or placement changes.
        const key = `${mode}|${w}x${h}|${placement.get().kind}`;
        if (key === stillKey) return;
        stillKey = key;
        const p = freeze != null ? { ...MODE_PARAMS[mode], time: freeze } : stillFrame(mode);
        r.render({ ...p, spinAngle: p.time * MODE_PARAMS[mode].spin, flowTime: p.time * MODE_PARAMS[mode].flow, level: 0, ...geo });
        return;
      }

      const dt = Math.min(0.1, (now - last) / 1000);
      last = now;
      cur = ease(cur, targets(mode, runningTools(s.talk)), dt);
      time += dt;
      spinAngle += cur.spin * dt;
      flowTime += cur.flow * dt;
      const lv = voiceIO.level();
      level += (lv - level) * (1 - Math.exp(-dt * 14));
      // Calm states don't need 60 fps.
      if ((mode === "idle" || mode === "offline") && now - lastDraw < 32) return;
      lastDraw = now;
      r.render({ ...cur, time, spinAngle, flowTime, level, ...geo });
    };
    raf = requestAnimationFrame(frame);

    const onLost = (e: Event) => { e.preventDefault(); cancelAnimationFrame(raf); setFailed(true); };
    canvas.addEventListener("webglcontextlost", onLost);
    const onMotion = () => { stillKey = ""; };
    reduce.addEventListener("change", onMotion);
    return () => {
      cancelAnimationFrame(raf);
      ro.disconnect();
      canvas.removeEventListener("webglcontextlost", onLost);
      reduce.removeEventListener("change", onMotion);
      r.dispose();
    };
  }, []);

  return failed ? <CoreFallback /> : <canvas ref={ref} className="core-canvas" aria-hidden="true" />;
}

/** Without WebGL: a still drawing of the shell that still changes colour with NACH's state. */
function CoreFallback() {
  const mode = useStore(app, (s) => deriveMode(s));
  return (
    <div className="core-fallback" data-mode={mode} aria-hidden="true">
      <svg viewBox="-110 -100 220 200" fill="none" stroke="currentColor" strokeWidth="0.35">
        {Array.from({ length: 14 }, (_, i) => (
          <ellipse key={`v${i}`} rx={8 + i * 6.6} ry={90} opacity={0.18 + (i / 14) * 0.6} />
        ))}
        {Array.from({ length: 10 }, (_, i) => (
          <ellipse key={`h${i}`} rx={100} ry={8 + i * 8.6} opacity={0.12 + (i / 10) * 0.5} />
        ))}
      </svg>
    </div>
  );
}
