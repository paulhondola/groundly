import type { ClientInit } from "@sveltejs/kit/hooks";

/** The browser keeps the visitor's place on the page. SvelteKit would switch that off and scroll there itself, but only once its scripts run, when the visitor may have scrolled on. */
export const init: ClientInit = async () => {
  Object.defineProperty(history, "scrollRestoration", { get: () => "auto", set() {} });
  if (!history.state) return; // through this entry, SvelteKit finds the place it saved
  if (location.hash && navigator.vendor.startsWith("Apple")) {
    // Safari reloads such an address at its section, and holds the page there until everything has loaded. Then SvelteKit may return to the visitor's place.
    if (document.readyState !== "complete")
      await new Promise((loaded) => addEventListener("load", loaded, { once: true }));
    await new Promise((next) => setTimeout(next));
  } else history.replaceState(null, "");
};
