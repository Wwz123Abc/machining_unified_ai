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
      "/api": { target: "http://127.0.0.1:8010", changeOrigin: true },
      "/search": { target: "http://127.0.0.1:8010", changeOrigin: true },
      "/parts": { target: "http://127.0.0.1:8010", changeOrigin: true },
      "/jobs": { target: "http://127.0.0.1:8010", changeOrigin: true },
      "/healthz": { target: "http://127.0.0.1:8010", changeOrigin: true },
      "/metrics": { target: "http://127.0.0.1:8010", changeOrigin: true },
      "/bom": { target: "http://127.0.0.1:8010", changeOrigin: true },
      "/feedback": { target: "http://127.0.0.1:8010", changeOrigin: true },
      // 裸路径 "/catalog" 同时是零件库页面路由（router/index.ts）和这里
      // 要代理的 API 前缀（/catalog/rows 等）——与 api/service.py 的
      // _FRONTEND_EXACT_ROUTES 是同一个坑的另一层：Vite 的代理按前缀匹配，
      // 用 "/catalog" 当键会把裸页面路由也转发给后端，后端再把自己构建产物
      // 的 dist/index.html（带生产哈希文件名）发回来，Vite dev 环境里根本
      // 没有那些哈希文件，页面因此空白。用 "^/catalog/.+" 正则键只匹配带
      // 子路径的请求，裸 "/catalog" 留给 Vite 自己的 SPA 历史回退处理。
      "^/catalog/.+": { target: "http://127.0.0.1:8010", changeOrigin: true },
      "/kg": { target: "http://127.0.0.1:8010", changeOrigin: true },
      "/trend": { target: "http://127.0.0.1:8010", changeOrigin: true },
      "/mesh": { target: "http://127.0.0.1:8010", changeOrigin: true },
    },
  },
  build: {
    outDir: "dist",
    sourcemap: false,
    rollupOptions: {
      output: {
        manualChunks(id) {
          if (!id.includes("node_modules")) return undefined;
          if (id.includes("three")) return "vendor-three";
          if (id.includes("element-plus") || id.includes("@element-plus")) return "vendor-element";
          if (id.includes("vue") || id.includes("pinia")) return "vendor-vue";
          return "vendor-misc";
        },
      },
    },
  },
});
