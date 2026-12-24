import { read, write } from "#lib/storage.js";

export type Mode = "system" | "dark" | "light";

// static/theme.js reads the same key before the first paint.
const KEY = "groundly:theme";

const stored = read(KEY);
let mode = $state<Mode>(stored === "dark" || stored === "light" ? stored : "system");

const computer = () => matchMedia("(prefers-color-scheme: dark)");

function apply() {
  const dark = mode === "dark" || (mode === "system" && computer().matches);
  document.documentElement.classList.toggle("dark", dark);
}

export const theme = {
  get mode() {
    return mode;
  },
  set(next: Mode) {
    mode = next;
    write(KEY, next);
    apply();
  },
  /** Keeps the page true to a change of the computer's setting; returns how to stop. */
  follow(): () => void {
    const query = computer();
    apply();
    query.addEventListener("change", apply);
    return () => query.removeEventListener("change", apply);
  },
};
