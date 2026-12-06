import { describe, expect, it } from "vite-plus/test";
import type { ProviderInfo } from "../api/client";
import { createRunSelectionStore, providerLabel, selectionLabel } from "../run-selection.svelte";

const providers: ProviderInfo[] = [
  {
    id: "claude",
    label: "Claude Code",
    models: [{ id: "sonnet", label: "Sonnet", efforts: ["low", "high"] }],
  },
  {
    id: "codex",
    label: "Codex",
    models: [{ id: "sample", label: "Sample", efforts: ["medium"] }],
  },
  {
    id: "agy",
    label: "Antigravity",
    models: [{ id: "gemini-2.5-pro", label: "Gemini 2.5 Pro", efforts: ["high"] }],
  },
];

function memoryStorage() {
  const items = new Map<string, string>();
  return {
    getItem: (key: string) => items.get(key) ?? null,
    setItem: (key: string, value: string) => items.set(key, value),
  };
}

describe("run selection", () => {
  it("restores the last launched configuration for each provider", () => {
    const memory = memoryStorage();
    const state = createRunSelectionStore(memory);
    state.selectProvider("claude");
    state.selectModel("sonnet", ["low", "high"]);
    state.selectEffort("high");
    state.rememberLaunch({ provider: "claude", model: "sonnet", effort: "high" });
    state.selectProvider("codex");
    expect(state.current).toEqual({ provider: "codex", model: null, effort: null });
    state.rememberLaunch({ provider: "codex", model: "sample", effort: "medium" });
    const reloaded = createRunSelectionStore(memory);
    expect(reloaded.current).toEqual({ provider: "codex", model: "sample", effort: "medium" });
    reloaded.selectProvider("claude");
    expect(reloaded.current).toEqual({ provider: "claude", model: "sonnet", effort: "high" });
  });

  it("distinguishes temporarily missing metadata from a removed explicit model", () => {
    const state = createRunSelectionStore(memoryStorage());
    state.rememberLaunch({ provider: "claude", model: "sonnet", effort: "high" });
    expect(state.issue([{ ...providers[0], models: null }])).toBe("catalog_unavailable");
    expect(state.issue([{ ...providers[0], models: [] }])).toBe("invalid_selection");
    expect(state.current?.model).toBe("sonnet");
    state.selectModel(null, []);
    expect(state.current?.effort).toBeNull();
    expect(state.issue([{ ...providers[0], models: null }])).toBeNull();
  });

  it("keeps staged edits out of storage until a launch is accepted", () => {
    const memory = memoryStorage();
    const state = createRunSelectionStore(memory);
    state.rememberLaunch({ provider: "claude", model: "sonnet", effort: "high" });
    state.selectEffort("low");
    expect(createRunSelectionStore(memory).current?.effort).toBe("high");
  });

  it("supports agy labels, persistence round-trip, and validation issues", () => {
    expect(providerLabel("agy")).toBe("Antigravity");
    expect(selectionLabel({ provider: "agy", model: null, effort: null })).toBe(
      "Antigravity · Provider default · Default",
    );

    const memory = memoryStorage();
    const state = createRunSelectionStore(memory);
    state.selectProvider("agy");
    expect(state.current).toEqual({ provider: "agy", model: null, effort: null });
    state.selectModel("gemini-2.5-pro", ["high"]);
    state.selectEffort("high");
    state.rememberLaunch({ provider: "agy", model: "gemini-2.5-pro", effort: "high" });

    const reloaded = createRunSelectionStore(memory);
    expect(reloaded.current).toEqual({
      provider: "agy",
      model: "gemini-2.5-pro",
      effort: "high",
    });
    expect(reloaded.issue(providers)).toBeNull();
    expect(reloaded.issue(providers.filter((entry) => entry.id !== "agy"))).toBe(
      "provider_unavailable",
    );
    expect(
      reloaded.issue([
        {
          id: "agy",
          label: "Antigravity",
          models: [{ id: "other-model", label: "Other", efforts: ["high"] }],
        },
      ]),
    ).toBe("invalid_selection");
    expect(
      reloaded.issue([
        {
          id: "agy",
          label: "Antigravity",
          models: [{ id: "gemini-2.5-pro", label: "Gemini 2.5 Pro", efforts: ["low"] }],
        },
      ]),
    ).toBe("invalid_selection");
  });

  it("ignores unknown active providers while preserving valid stored provider entries", () => {
    const memory = memoryStorage();
    memory.setItem(
      "groundly-run-selection",
      JSON.stringify({
        version: 1,
        active: "unknown",
        byProvider: {
          claude: { model: "sonnet", effort: "high" },
          unknown: { model: "mystery", effort: "low" },
        },
      }),
    );

    const state = createRunSelectionStore(memory);
    expect(state.configured).toBe(false);
    expect(state.current).toBeNull();

    state.selectProvider("claude");
    expect(state.current).toEqual({ provider: "claude", model: "sonnet", effort: "high" });
  });
});
