import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";

import adapter from "@sveltejs/adapter-static";
import { sveltekit } from "@sveltejs/kit/vite";
import tailwindcss from "@tailwindcss/vite";
import type { PreprocessorGroup } from "svelte/compiler";
import { defineConfig, loadEnv } from "vite-plus";

/** Reads the file that `<style src="./X.css">` names. Svelte ignores src, and scopes what this returns. */
const styleFile: PreprocessorGroup = {
  name: "style-file",
  style({ content, attributes, filename }) {
    if (typeof attributes.src !== "string" || !filename) return;
    if (content.trim())
      throw new Error("A <style src> must be empty: its own rules would be lost.");
    const file = resolve(dirname(filename), attributes.src);
    return { code: readFileSync(file, "utf8"), dependencies: [file] };
  },
};

export default defineConfig(({ mode }) => ({
  plugins: [
    tailwindcss(),
    sveltekit({
      preprocess: styleFile,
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
