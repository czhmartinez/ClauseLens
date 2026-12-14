import { fileURLToPath, URL } from "node:url";

import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

export default defineConfig({
  // 内网 k3s 入口是 http://127.0.0.1:30080/contract-review/（traefik strip 前缀转发），
  // 资源引用必须带同样的前缀，否则 index.html 能开、/assets/* 全 404。
  // 公网单站部署保持默认 "/"：构建时 --build-arg VITE_BASE_PATH=/contract-review/ 切换。
  base: process.env.VITE_BASE_PATH ?? "/",
  plugins: [react()],
  build: { target: ['chrome111', 'edge111', 'firefox111', 'safari16.4'] },
  resolve: {
    alias: { "@": fileURLToPath(new URL("./src", import.meta.url)) },
  },
  server: { host: "127.0.0.1", port: 5178, strictPort: true },
});
