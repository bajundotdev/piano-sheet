import tailwindcss from "@tailwindcss/vite";
import { defineConfig } from "vite";

// `npm run dev` serves the UI on :5173 and forwards the API to the FastAPI server
// (docker compose up, or uvicorn on :8000). `npm run build` writes web/dist, which FastAPI serves.
export default defineConfig({
  plugins: [tailwindcss()],
  server: {
    proxy: { "/api": process.env.API_URL ?? "http://localhost:8000" },
  },
  build: {
    outDir: "dist",
    emptyOutDir: true,
  },
});
