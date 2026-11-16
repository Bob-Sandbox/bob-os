import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

// The server serves the built console at /console/. In development, Vite serves it at the same
// path and forwards the API calls to a running stack (BOBOS_DEV_API, default port 7730).
const api = process.env.BOBOS_DEV_API || "http://127.0.0.1:7730";
const proxied = ["/v1", "/info", "/config", "/health"];

export default defineConfig({
  base: "/console/",
  plugins: [react()],
  server: {
    port: 5173,
    strictPort: true,
    // The console bundles the repository's examples (src/lib/examples.ts).
    fs: { allow: [".", "../examples"] },
    proxy: Object.fromEntries(proxied.map((p) => [p, { target: api, changeOrigin: false }])),
  },
  build: { outDir: "dist", sourcemap: false, chunkSizeWarningLimit: 900 },
  test: { environment: "node", include: ["tests/**/*.test.ts", "tests/**/*.test.tsx"] },
});
