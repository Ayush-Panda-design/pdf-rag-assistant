import react from "@vitejs/plugin-react";
import { loadEnv } from "vite";
import { defineConfig } from "vitest/config";

// The dev server can forward /api to the backend so the browser sees one origin.
// The target comes from API_PROXY_TARGET in .env; nothing about the host is hardcoded here.
export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), "");
  const target = env.API_PROXY_TARGET;
  return {
    plugins: [react()],
    // changeOrigin stays off so the backend still sees the browser's own Host (its same-origin check).
    server: target ? { proxy: { "/api": { target } } } : {},
    test: {
      environment: "jsdom",
      globals: true,
      setupFiles: ["./src/test/setup.ts"],
      css: false,
    },
  };
});
