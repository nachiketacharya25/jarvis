// Where the Core sits. Views set the kind; geometry follows the canvas size.
import { createStore } from "../lib/store";

export type PlacementKind = "stage" | "empty" | "header" | "ambient";
export const placement = createStore<{ kind: PlacementKind }>({ kind: "stage" });
export const setPlacement = (kind: PlacementKind) => placement.set((p) => (p.kind === kind ? p : { kind }));


export function layoutFor(kind: PlacementKind, w: number, h: number) {
  switch (kind) {
    case "header": {
      // Phone: the Core holds its own band under the top bar (CSS --core-band mirrors this geometry).
      const r = Math.min(w * 0.24, 100);
      const cy = 56 + 22 + r;
      return { cx: w / 2, cy, r, stretch: 1, heartScale: 0.85, dim: 1, fadeY: cy + r + 14 };
    }
    case "ambient": {
      const r = Math.min(h * 0.34, w * 0.3);
      return { cx: w * 0.9, cy: h * 0.14, r, stretch: 1, heartScale: 0, dim: 0.34, fadeY: 0 };
    }
    default: {
      // The ambient stage: a shell that frames the reading column (approved comp: 1536×1024 → r 410, centre y 46%).
      const r = Math.min(h * 0.4, w * 0.27);
      const stretch = Math.max(1, Math.min(1.04, w / h / 1.45));
      return { cx: w / 2, cy: h * 0.459, r, stretch, heartScale: kind === "empty" ? 0.55 : 0, dim: 1, fadeY: 0 };
    }
  }
}
