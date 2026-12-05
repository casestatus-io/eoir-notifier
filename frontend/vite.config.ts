import react from "@vitejs/plugin-react";
import litestar from "litestar-vite-plugin";
import { defineConfig } from "vite";

export default defineConfig({
  plugins: [
    react(),
    // the rest comes from .litestar.json, which the app writes in dev mode;
    // these match app.vite_config for builds without it
    litestar({ input: ["index.html"], bundleDir: "dist", staticDir: "public", assetUrl: "/static/" }),
  ],
  build: {
    emptyOutDir: true,
    rolldownOptions: {
      output: {
        // own file, so an app-only deploy keeps its hash and cached copy
        codeSplitting: {
          groups: [{ name: "vendor", test: /node_modules[\\/](react|react-dom|scheduler|@tanstack)[\\/]/ }],
        },
      },
    },
  },
});
