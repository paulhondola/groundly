import { flushSync, mount, unmount } from "svelte";
import { afterEach, beforeEach, describe, expect, it, vi } from "vite-plus/test";
import type { ProviderInfo } from "../../api/client";
import ProviderUsagePanel from "../ProviderUsagePanel.svelte";

describe("ProviderUsagePanel", () => {
  let container: HTMLDivElement;

  beforeEach(() => {
    container = document.createElement("div");
    document.body.appendChild(container);
  });

  afterEach(() => {
    container.remove();
  });

  it("renders single-pool 5h and Weekly meters and refreshes on demand", () => {
    const onrefresh = vi.fn();
    const provider: ProviderInfo = {
      id: "codex",
      label: "Codex",
      available: true,
      reason: null,
      supports_default_model: true,
      models: [{ id: "gpt-5", label: "GPT 5", efforts: ["medium"] }],
      default_model: "gpt-5",
      usage: {
        exhausted: true,
        resets_at: null,
        resets_label: "14:55",
        checked_at: "2026-12-08T12:50:00Z",
        pools: [
          {
            id: "default",
            label: null,
            model_labels: [],
            five_hour: { window: "5h", used_percent: 100, resets_at: null, resets_label: "14:55" },
            weekly: { window: "weekly", used_percent: 28, resets_at: null, resets_label: "Dec 14" },
            exhausted: true,
            resets_at: null,
            resets_label: "14:55",
          },
        ],
      },
    };

    const inst = mount(ProviderUsagePanel, {
      target: container,
      props: { provider, selectedModelId: "gpt-5", refreshing: false, onrefresh },
    });
    flushSync();

    expect(container.textContent).toContain("5h");
    expect(container.textContent).toContain("100%");
    expect(container.textContent).toContain("Weekly");
    expect(container.textContent).toContain("28%");
    expect(container.textContent).toContain("Limit reached");
    expect(container.textContent).toContain("14:55");

    const refreshBtn = container.querySelector<HTMLButtonElement>(
      'button[aria-label="Refresh usage"]',
    );
    expect(refreshBtn).toBeTruthy();
    refreshBtn?.click();
    expect(onrefresh).toHaveBeenCalledTimes(1);

    void unmount(inst);
  });

  it("renders both Antigravity pools side by side and escapes untrusted labels", () => {
    const provider: ProviderInfo = {
      id: "agy",
      label: "Antigravity",
      available: true,
      reason: null,
      supports_default_model: true,
      models: [
        { id: "gemini-4-neon", label: "Gemini 4 Neon", efforts: ["low"] },
        { id: "claude-opus-5-5", label: "Claude Opus 5.5", efforts: ["low"] },
      ],
      default_model: "gemini-4-neon",
      usage: {
        exhausted: false,
        resets_at: null,
        resets_label: null,
        checked_at: "2026-12-08T12:50:00Z",
        pools: [
          {
            id: "gemini",
            label: "Gemini Models",
            model_labels: ["Gemini 4 Neon"],
            five_hour: { window: "5h", used_percent: 100, resets_at: null, resets_label: "16:29" },
            weekly: { window: "weekly", used_percent: 82, resets_at: null, resets_label: "Dec 13" },
            exhausted: true,
            resets_at: null,
            resets_label: "16:29",
          },
          {
            id: "claude_gpt",
            label: "<img src=x onerror=alert(1)>Claude and GPT models",
            model_labels: ["Claude Opus 5.5"],
            five_hour: { window: "5h", used_percent: 5, resets_at: null, resets_label: null },
            weekly: { window: "weekly", used_percent: 12, resets_at: null, resets_label: null },
            exhausted: false,
            resets_at: null,
            resets_label: null,
          },
        ],
      },
    };

    const inst = mount(ProviderUsagePanel, {
      target: container,
      props: { provider, selectedModelId: "gemini-4-neon", refreshing: false, onrefresh: () => {} },
    });
    flushSync();

    const poolGrid = container.querySelector('[data-usage-pools="grid"]');
    expect(poolGrid).toBeTruthy();
    expect(container.textContent).toContain("Gemini Models");
    expect(container.textContent).toContain("Claude and GPT models");
    expect(container.textContent).toContain("82%");
    expect(container.textContent).toContain("5%");
    expect(container.textContent).toContain("Switch model pool or refresh");
    expect(container.querySelector("img")).toBeNull();

    void unmount(inst);
  });

  it("renders quiet unavailable fallback when usage is null", () => {
    const provider: ProviderInfo = {
      id: "claude",
      label: "Claude Code",
      available: true,
      reason: null,
      supports_default_model: true,
      models: [],
      default_model: null,
      usage: null,
    };

    const inst = mount(ProviderUsagePanel, {
      target: container,
      props: { provider, selectedModelId: null, refreshing: false, onrefresh: () => {} },
    });
    flushSync();

    expect(container.textContent).toContain("Usage unavailable");
    void unmount(inst);
  });
});
