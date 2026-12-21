import { defineConfig } from "vite";

// Local development and built preview only. No public API, project routes or auth proxy.
const proxy = {
  "/api/v1/monitoring": {
    target: "http://127.0.0.1:8000",
    changeOrigin: true,
    ws: false,
  },
};
export default defineConfig({
  server: { host: "127.0.0.1", port: 5173, strictPort: true, cors: false, proxy },
  preview: { host: "127.0.0.1", port: 4173, strictPort: true, cors: false, proxy },
});
