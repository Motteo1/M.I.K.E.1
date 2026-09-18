import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// No hardcoded URLs: API base comes from build-time env with a same-origin
// default (reverse proxy path), per the P2-T21 acceptance criteria.
export default defineConfig({
  plugins: [react()],
  server: {
    host: "0.0.0.0",
    port: Number(process.env.PORT ?? 5173),
  },
  test: {
    environment: "jsdom",
    globals: true,
    setupFiles: ["./src/test/setup.ts"],
    include: ["src/**/*.test.{ts,tsx}"],
  },
});
