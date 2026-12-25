// Sets the theme before the first paint. $lib/theme.svelte.ts keeps it true afterwards.
(() => {
  let mode = null;
  try {
    mode = localStorage.getItem("groundly:theme");
  } catch {
    // Storage is refused: the computer's setting applies.
  }
  const dark =
    mode === "dark" || (mode !== "light" && matchMedia("(prefers-color-scheme: dark)").matches);
  document.documentElement.classList.toggle("dark", dark);
})();
