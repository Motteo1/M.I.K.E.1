import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// No hardcoded URLs: API base comes from build-time env with a same-origin
// default (reverse proxy path), per the P2-T21 acceptance criteria.
// Local dev has no Caddy in front: forward the same surfaces it proxies so
// the SPA's relative /api and /auth requests reach a locally running gateway.
const DEV_API_ORIGIN = process.env.VITE_DEV_API_ORIGIN ?? "http://127.0.0.1:8000";

export default defineConfig({
  plugins: [react()],
  server: {
    host: "0.0.0.0",
    port: Number(process.env.PORT ?? 5173),
    proxy: {
      "/api": DEV_API_ORIGIN,
      "/auth": DEV_API_ORIGIN,
    },
  },
  test: {
    environment: "jsdom",
    globals: true,
    setupFiles: ["./src/test/setup.ts"],
    include: ["src/**/*.test.{ts,tsx}"],
  },
});
