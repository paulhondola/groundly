import adapter from "@sveltejs/adapter-static";
import { sveltekit } from "@sveltejs/kit/vite";
import tailwindcss from "@tailwindcss/vite";
import { defineConfig } from "vite-plus";
import pkg from "./package.json" with { type: "json" };

// A fixed version keeps the committed build byte-identical across rebuilds (CI diffs it).
const { version } = pkg;

const core = {
  target: "http://127.0.0.1:8765",
  changeOrigin: true,
  headers: { host: "127.0.0.1:8765", origin: "http://127.0.0.1:8765" },
};

export default defineConfig({
  plugins: [
    tailwindcss(),
    // The page is a static SPA served by Core; the build lands in the server package.
    sveltekit({
      version: { name: version },
      adapter: adapter({
        pages: "../server/src/groundly_server/static",
        assets: "../server/src/groundly_server/static",
        fallback: "index.html",
      }),
    }),
  ],
  lint: {
    plugins: ["import"],
    rules: { "import/no-cycle": "error" },
    ignorePatterns: [".svelte-kit/**", "src/lib/api/schema.d.ts"],
  },
  fmt: {
    printWidth: 100,
    singleQuote: false,
    semi: true,
    trailingComma: "all",
    ignorePatterns: ["openapi.json", ".svelte-kit/**"],
  },
  server: { proxy: { "/api": core } },
});
