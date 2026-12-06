import { flushSync, mount, unmount } from "svelte";
import { afterEach, beforeEach, describe, expect, it } from "vite-plus/test";
import ProviderMarkHarness from "./ProviderMarkHarness.svelte";

describe("ProviderMark", () => {
  let container: HTMLDivElement;

  beforeEach(() => {
    container = document.createElement("div");
    document.body.appendChild(container);
  });

  afterEach(() => {
    container.remove();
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
});
