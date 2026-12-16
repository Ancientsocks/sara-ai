import react from "@vitejs/plugin-react";
import { defineConfig, loadEnv } from "vite";

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), "");
  const target = env.VITE_PROXY_TARGET || "http://127.0.0.1:8000";

  return {
    plugins: [react()],
    server: {
      host: "127.0.0.1",
      port: 5173,
      strictPort: false,
      proxy: {
        "/auth": { target, changeOrigin: false },
        "/api": { target, changeOrigin: false, ws: true },
        "/uploads": { target, changeOrigin: false },
        "/healthz": { target, changeOrigin: false },
        "/readyz": { target, changeOrigin: false },
      },
    },
    preview: {
      host: "127.0.0.1",
    },
    build: {
      outDir: "dist",
      sourcemap: false,
    },
  };
});
