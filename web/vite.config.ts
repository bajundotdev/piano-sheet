import tailwindcss from "@tailwindcss/vite";
import { defineConfig } from "vite";

const apiTarget = process.env.API_URL ?? "http://localhost:8000";
const apiProxy = { "/api": { target: apiTarget, changeOrigin: true } };

// `npm run dev` serves the UI on :5173 and forwards the API to the FastAPI server
// (docker compose up, or uvicorn on :8000). `npm run build` writes web/dist, which FastAPI serves.
export default defineConfig({
  plugins: [tailwindcss()],
  server: {
    proxy: apiProxy,
  },
  preview: {
    proxy: apiProxy,
  },
  build: {
    target: "baseline-widely-available",
    modulePreload: { polyfill: false },
    outDir: "dist",
    emptyOutDir: true,
  },
});
