import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// `base` matches the mount point in `src/admin_static.py` and in the Caddyfile,
// so built asset URLs resolve whether the SPA is served by Caddy or by the API
// process itself.
export default defineConfig({
  base: "/admin/",
  plugins: [react(), tailwindcss()],
  server: {
    // Dev only: `npm run dev` talks to a locally running API. Production serves
    // both from one origin and needs no proxy.
    proxy: {
      "/api": { target: "http://localhost:8000", changeOrigin: true },
    },
  },
  build: { outDir: "dist", emptyOutDir: true, sourcemap: false },
});
