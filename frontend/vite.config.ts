import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

export default defineConfig({
  plugins: [react()],
  server: {
    // In dev, the API runs separately; in production it serves this build.
    // The API compares Origin with Host, so the browser's Host must reach it unchanged.
    proxy: {
      "/api": {
        target: process.env.API_URL ?? "http://localhost:8347",
        changeOrigin: false,
        ws: true, // the chat
      },
    },
  },
});
