import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

// Dev proxies to an isolated NACH server (never the real ~/.nach one): NACH_URL=http://127.0.0.1:7788 by default.
// The server's WebSocket origin check compares Origin with Host; the proxy keeps Host as the dev origin, so it passes.
const NACH = process.env.NACH_URL ?? "http://127.0.0.1:7788";

export default defineConfig(({ command }) => ({
  base: command === "build" ? "/hud/" : "/",
  plugins: [react(), tailwindcss()],
  build: { outDir: "../hud", emptyOutDir: true, target: "es2022", sourcemap: false, chunkSizeWarningLimit: 700 },
  server: {
    port: 5173,
    strictPort: true,
    proxy: {
      "/api": NACH,
      "/pair": NACH,
      "/ws": { target: NACH.replace(/^http/, "ws"), ws: true },
    },
  },
  test: { environment: "node", include: ["src/test/**/*.test.ts?(x)"] },
}));
