import { flushSync, mount, unmount } from "svelte";
import { afterEach, beforeEach, describe, expect, it, vi } from "vite-plus/test";
import ProviderMarkHarness from "./ProviderMarkHarness.svelte";

describe("ProviderMark", () => {
  let container: HTMLDivElement;

  beforeEach(() => {
    container = document.createElement("div");
    document.body.appendChild(container);
  });

  afterEach(() => {
    container.remove();
    vi.restoreAllMocks();
  });

  it("resets failed fallback state when the provider prop changes", () => {
    const inst = mount(ProviderMarkHarness, {
      target: container,
      props: { provider: "claude" },
    });
    flushSync();

    const firstImg = container.querySelector("img");
    expect(firstImg?.getAttribute("src")).toBe("/static/providers/claude.svg");

    firstImg?.dispatchEvent(new Event("error"));
    flushSync();

    expect(container.querySelector("img")).toBeNull();
    expect(container.querySelector("svg")).not.toBeNull();

    inst.setProvider("agy");
    flushSync();

    const nextImg = container.querySelector("img");
    expect(nextImg).not.toBeNull();
    expect(nextImg?.getAttribute("src")).toBe("/static/providers/agy.svg");
    expect(container.querySelector("svg")).toBeNull();

    void unmount(inst);
  });

  it("renders a generic icon with zero network fetch for any new provider ID", () => {
    const fetchSpy = vi.spyOn(globalThis, "fetch");
    const inst = mount(ProviderMarkHarness, {
      target: container,
      props: { provider: "fourth-fixture" },
    });
    flushSync();

    expect(container.querySelector("img")).toBeNull();
    expect(container.querySelector("svg")).not.toBeNull();
    expect(fetchSpy).not.toHaveBeenCalled();

    for (const id of ["goose", "constructor", "__proto__", "custom_agent"]) {
      inst.setProvider(id);
      flushSync();
      expect(container.querySelector("img")).toBeNull();
      expect(container.querySelector("svg")).not.toBeNull();
      expect(fetchSpy).not.toHaveBeenCalled();
    }

    inst.setProvider("codex");
    flushSync();
    expect(container.querySelector("img")?.getAttribute("src")).toBe("/static/providers/codex.svg");

    void unmount(inst);
  });
});
