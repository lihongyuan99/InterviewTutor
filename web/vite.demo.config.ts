import path from "node:path";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// Separate entry so public builds never depend on the private workspace or its API.
export default defineConfig({
  root: "demo",
  base: "./",
  envDir: false,
  plugins: [react()],
  server: {
    fs: { allow: [__dirname, path.resolve(__dirname, "../data/knowledge_parsed.json")] },
  },
  build: { outDir: "../dist-demo", emptyOutDir: true },
});
