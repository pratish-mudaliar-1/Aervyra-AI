import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  server: {
    host: "0.0.0.0",
    port: 5173,
    proxy: {
      "/auth": "http://127.0.0.1:8000",
      "/users": "http://127.0.0.1:8000",
      "/system": "http://127.0.0.1:8000",
      "/audit": "http://127.0.0.1:8000",
      "/health": "http://127.0.0.1:8000",
      "/runs": "http://127.0.0.1:8000",
      "/cost": "http://127.0.0.1:8000",
      "/model": "http://127.0.0.1:8000",
      "/tariff": "http://127.0.0.1:8000",
      "/mv": "http://127.0.0.1:8000",
      "/tiers": "http://127.0.0.1:8000",
      "/tests": "http://127.0.0.1:8000",
      "/experiments": "http://127.0.0.1:8000",
      "/imports": "http://127.0.0.1:8000",
      "/heatmap": "http://127.0.0.1:8000",
      "/spatial": "http://127.0.0.1:8000",
    },
  },
  build: {
    outDir: "dist",
    assetsDir: "assets",
    sourcemap: false,
    emptyOutDir: true,
    rollupOptions: {
      output: {
        manualChunks: {
          three: ["three"],
          react: ["react", "react-dom"],
        },
      },
    },
  },
});
