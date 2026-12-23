import adapter from "@sveltejs/adapter-static";
import { sveltekit } from "@sveltejs/kit/vite";
import tailwindcss from "@tailwindcss/vite";
import { defineConfig, loadEnv } from "vite-plus";

export default defineConfig(({ mode }) => ({
  plugins: [
    tailwindcss(),
    sveltekit({
      adapter: adapter({ fallback: "404.html" }),
      paths: { base: (loadEnv(mode, ".", "BASE_").BASE_PATH ?? "") as "" | `/${string}` },
    }),
  ],
  lint: {
    plugins: ["import"],
    rules: { "import/no-cycle": "error" },
    ignorePatterns: [".svelte-kit/**", "build*/**", "static/**"],
  },
  fmt: {
    printWidth: 100,
    singleQuote: false,
    semi: true,
    trailingComma: "all",
    ignorePatterns: [
      ".svelte-kit/**",
      "build*/**",
      "static/**",
      "recorded/*.json",
      "pnpm-lock.yaml",
    ],
  },
}));
