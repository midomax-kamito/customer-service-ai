import { defineConfig } from "vite";

// One file, no code splitting, no module preload: the widget is dropped into a
// shop's page with a single <script> tag and must not assume a bundler, a
// module loader or any framework on the host page.
export default defineConfig({
  // `public/demo.html` is copied verbatim into `dist`, so the built bundle and
  // the page that embeds it ship together and `/widget/demo.html` works the
  // moment the API mounts the directory.
  publicDir: "public",
  build: {
    target: "es2019",
    outDir: "dist",
    emptyOutDir: true,
    lib: {
      entry: "src/index.ts",
      name: "CsaiWidget",
      formats: ["iife"],
      fileName: () => "widget.js",
    },
    rollupOptions: {
      output: {
        // Styles are injected from TypeScript, so there is no CSS asset to emit
        // and the shop's page pays for exactly one request.
        inlineDynamicImports: true,
      },
    },
    cssCodeSplit: false,
    // The plan's budget is 40 kB gzip; warn far below it so a careless import
    // shows up in the build log rather than in a customer's data plan.
    chunkSizeWarningLimit: 100,
  },
});
