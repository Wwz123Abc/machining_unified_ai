import { fileURLToPath, URL } from "node:url";
import vue from "@vitejs/plugin-vue";
import { defineConfig } from "vite";

export default defineConfig({
  plugins: [vue()],
  resolve: { alias: { "@": fileURLToPath(new URL("./src", import.meta.url)) } },
  server: {
    host: "127.0.0.1",
    port: 5173,
    proxy: {
      "/search": { target: "http://127.0.0.1:8000", changeOrigin: true },
      "/parts": { target: "http://127.0.0.1:8000", changeOrigin: true },
      "/jobs": { target: "http://127.0.0.1:8000", changeOrigin: true },
      "/healthz": { target: "http://127.0.0.1:8000", changeOrigin: true },
      "/metrics": { target: "http://127.0.0.1:8000", changeOrigin: true },
      "/bom": { target: "http://127.0.0.1:8000", changeOrigin: true },
      "/catalog": { target: "http://127.0.0.1:8000", changeOrigin: true },
      "/kg": { target: "http://127.0.0.1:8000", changeOrigin: true },
      "/trend": { target: "http://127.0.0.1:8000", changeOrigin: true },
      "/mesh": { target: "http://127.0.0.1:8000", changeOrigin: true },
    },
  },
  build: { outDir: "dist", sourcemap: false },
});
