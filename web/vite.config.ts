import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  base: "./",
  server: {
    host: "0.0.0.0",
    proxy: {
      "/api": {
        target: process.env.WEB_API_URL ?? "http://web-api:8000",
        changeOrigin: true,
      },
    },
  },
});
