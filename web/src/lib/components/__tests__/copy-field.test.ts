import { flushSync, mount, unmount } from "svelte";
import { afterEach, describe, expect, it, vi } from "vite-plus/test";
import CopyField from "../CopyField.svelte";

describe("CopyField", () => {
  afterEach(() => {
    document.body.replaceChildren();
  });

  it("selects the text when the page has no clipboard (plain HTTP on a paired phone)", async () => {
    // jsdom, like a page served over plain HTTP, has no clipboard API.
    expect(navigator.clipboard).toBeUndefined();
    const container = document.createElement("div");
    document.body.appendChild(container);
    const inst = mount(CopyField, { target: container, props: { text: "Map my apd course." } });
    flushSync();

    container.querySelector("button")?.click();
    await vi.waitFor(() => {
      flushSync();
      expect(container.querySelector("button")?.textContent?.trim()).toBe("Selected, copy it");
    });
    expect(window.getSelection()?.toString()).toBe("Map my apd course.");

    void unmount(inst);
  });
});
