import { defineConfig } from "vite";

/** Origin of the tile server started by `python -m tilecraft`. */
const API_ORIGIN = "http://127.0.0.1:8766";

export default defineConfig({
  server: {
    host: "127.0.0.1",
    port: 5173,
    strictPort: true,
    proxy: {
      "/tiles": API_ORIGIN,
      "/meta": API_ORIGIN,
      "/healthz": API_ORIGIN,
    },
  },
});
