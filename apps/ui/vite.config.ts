import adapter from "@sveltejs/adapter-static";
import { sveltekit } from "@sveltejs/kit/vite";
import tailwindcss from "@tailwindcss/vite";
import { defineConfig } from "vite-plus";
import type { OxlintOverride } from "vite-plus/lint";
import pkg from "./package.json" with { type: "json" };

// A fixed version keeps the committed build byte-identical across rebuilds (CI diffs it).
const { version } = pkg;

const core = {
  target: "http://127.0.0.1:8765",
  changeOrigin: true,
  headers: { host: "127.0.0.1:8765", origin: "http://127.0.0.1:8765" },
};

// Each folder of src/lib may import itself and the folders before it, so none form a circle.
// A new folder is refused until it has its place here.
const FOLDERS = [
  "api",
  "components",
  "status",
  "subjects",
  "activity",
  "jobs",
  "practice",
  "events",
  "courses",
  "runs",
  "map",
  "course",
];
const only = (files: string, allowed: string[], refused: string[] = []): OxlintOverride => ({
  files: [files],
  rules: {
    "no-restricted-imports": [
      "error",
      {
        patterns: [
          {
            group: [
              "#lib/*/**",
              "../**",
              "./../**",
              "/src/lib/**",
              ...refused,
              ...allowed.map((folder) => `!#lib/${folder}/**`),
            ],
            message: "This folder may not import that one: see FOLDERS in vite.config.ts.",
          },
        ],
      },
    ],
  },
});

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
    overrides: [
      // A file at the root of src/lib may not reach into a folder by a relative path either.
      only("src/lib/**", [], ["./*/**"]),
      ...FOLDERS.map((folder, i) => only(`src/lib/${folder}/**`, FOLDERS.slice(0, i + 1))),
    ],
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
