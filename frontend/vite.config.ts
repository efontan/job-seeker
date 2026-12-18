import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

export default defineConfig({
  plugins: [react()],
  server: {
    // In dev, the API runs separately; in production it serves this build.
    proxy: { "/api": process.env.API_URL ?? "http://localhost:8000" },
  },
});
