import { describe, expect, it } from "vite-plus/test";
import type { ProviderInfo } from "../api/client";
import { createRunSelectionStore, providerLabel, selectionLabel } from "../run-selection.svelte";

const providers: ProviderInfo[] = [
  {
    id: "claude",
    label: "Claude Code",
    available: true,
    reason: null,
    supports_default_model: true,
    models: [{ id: "sonnet", label: "Sonnet", efforts: ["low", "high"] }],
    default_model: "sonnet",
  },
  {
    id: "codex",
    label: "Codex",
    available: true,
    reason: null,
    supports_default_model: true,
    models: [{ id: "sample", label: "Sample", efforts: ["medium"] }],
    default_model: null,
  },
  {
    id: "agy",
    label: "Antigravity",
    available: true,
    reason: null,
    supports_default_model: true,
    models: [{ id: "gemini-2.5-pro", label: "Gemini 2.5 Pro", efforts: ["high"] }],
    default_model: "gemini-2.5-pro",
  },
  {
    id: "fourth-fixture",
    label: "Fourth Fixture",
    available: true,
    reason: null,
    supports_default_model: true,
    models: [{ id: "fourth-pro", label: "Fourth Pro", efforts: ["low", "high"] }],
    default_model: "fourth-pro",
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
          available: true,
          reason: null,
          supports_default_model: true,
          models: [{ id: "other-model", label: "Other", efforts: ["high"] }],
          default_model: null,
        },
      ]),
    ).toBe("invalid_selection");
    expect(
      reloaded.issue([
        {
          id: "agy",
          label: "Antigravity",
          available: true,
          reason: null,
          supports_default_model: true,
          models: [{ id: "gemini-2.5-pro", label: "Gemini 2.5 Pro", efforts: ["low"] }],
          default_model: "gemini-2.5-pro",
        },
      ]),
    ).toBe("invalid_selection");
  });

  it("marks stale valid active providers as provider_unavailable while preserving valid stored entries", () => {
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
    expect(state.configured).toBe(true);
    expect(state.current).toEqual({ provider: "unknown", model: "mystery", effort: "low" });
    expect(state.issue(providers)).toBe("provider_unavailable");

    state.selectProvider("claude");
    expect(state.current).toEqual({ provider: "claude", model: "sonnet", effort: "high" });
    expect(state.issue(providers)).toBeNull();
  });

  it("supports a fourth fixture provider round-trip without hardcoded Svelte allowlists", () => {
    const memory = memoryStorage();
    const state = createRunSelectionStore(memory);
    state.selectProvider("fourth-fixture");
    state.selectModel("fourth-pro", ["low", "high"]);
    state.selectEffort("high");
    state.rememberLaunch({ provider: "fourth-fixture", model: "fourth-pro", effort: "high" });

    const reloaded = createRunSelectionStore(memory);
    expect(reloaded.configured).toBe(true);
    expect(reloaded.current).toEqual({
      provider: "fourth-fixture",
      model: "fourth-pro",
      effort: "high",
    });
    expect(reloaded.issue(providers)).toBeNull();
    expect(selectionLabel(reloaded.current!, providers[3])).toBe(
      "Fourth Fixture · Fourth Pro · High",
    );
  });

  it("rejects malformed IDs and inherited object keys while preserving valid stored entries", () => {
    const memory = memoryStorage();
    memory.setItem(
      "groundly-run-selection",
      JSON.stringify({
        version: 1,
        active: "constructor",
        byProvider: {
          claude: { model: "sonnet", effort: "high" },
          BadId: { model: "x", effort: null },
          "-bad": { model: "x", effort: null },
          "has space": { model: "x", effort: null },
          ["a".repeat(33)]: { model: "x", effort: null },
          __proto__: { model: "x", effort: null },
          toString: { model: "x", effort: null },
        },
      }),
    );

    const state = createRunSelectionStore(memory);
    expect(state.configured).toBe(false);
    expect(state.current).toBeNull();

    // Selecting "constructor" without a stored own entry must not read Object.prototype.constructor.
    state.selectProvider("constructor");
    expect(state.current).toEqual({ provider: "constructor", model: null, effort: null });
    expect(state.issue(providers)).toBe("provider_unavailable");

    // Malformed IDs passed directly cannot become active or get saved.
    for (const bad of ["BadId", "-bad", "__proto__", "has space", "", "a".repeat(33), "claude\n"]) {
      state.selectProvider(bad);
      expect(state.current?.provider).toBe("constructor");
      state.rememberLaunch({ provider: bad, model: null, effort: null });
    }
    state.selectProvider("claude");
    expect(state.current).toEqual({ provider: "claude", model: "sonnet", effort: "high" });
  });

  it("treats an unavailable saved provider as requiring reselection", () => {
    const memory = memoryStorage();
    const state = createRunSelectionStore(memory);
    state.rememberLaunch({ provider: "fourth-fixture", model: "fourth-pro", effort: "high" });

    const unavailableProviders = providers.map((entry) =>
      entry.id === "fourth-fixture"
        ? { ...entry, available: false, reason: "no_host", models: null, default_model: null }
        : entry,
    );
    expect(state.issue(unavailableProviders)).toBe("provider_unavailable");
  });

  it("enforces supports_default_model, preserves explicit false, and distinguishes unknown confirmation", () => {
    const state = createRunSelectionStore(memoryStorage());
    state.rememberLaunch({ provider: "fourth-fixture", model: null, effort: null });

    // Explicit supports_default_model=false is preserved even when default_model is non-null.
    const noDefaultProvider: ProviderInfo = {
      id: "fourth-fixture",
      label: "Fourth Fixture",
      available: true,
      reason: null,
      supports_default_model: false,
      models: [{ id: "fourth-pro", label: "Fourth Pro", efforts: ["low", "high"] }],
      default_model: "fourth-pro",
    };
    expect(state.issue([noDefaultProvider])).toBe("invalid_selection");
    expect(state.issue([{ ...noDefaultProvider, models: null }])).toBe("catalog_unavailable");

    state.selectModel("fourth-pro", ["low", "high"]);
    expect(state.issue([noDefaultProvider])).toBeNull();

    // Missing catalog never accepts arbitrary model strings.
    state.selectModel("arbitrary-unlisted-model", []);
    expect(state.issue([{ ...providers[3], models: null }])).toBe("catalog_unavailable");

    // Unknown confirmation (default_model=null) allows model=null with effort=null, rejects explicit effort.
    state.selectModel(null, []);
    state.selectEffort("high");
    expect(
      state.issue([{ ...providers[3], supports_default_model: true, default_model: null }]),
    ).toBe("invalid_selection");
    expect(
      state.issue([{ ...providers[3], supports_default_model: true, default_model: "fourth-pro" }]),
    ).toBeNull();
  });

  it("provides a safe textual label when history outlives discovery or ids are unknown", () => {
    expect(providerLabel("fourth-fixture")).toBe("fourth-fixture");
    expect(providerLabel("constructor")).toBe("constructor");
    expect(providerLabel("__proto__")).toBe("Unknown provider");
    expect(providerLabel("<script>alert(1)</script>")).toBe("Unknown provider");
    expect(selectionLabel({ provider: "retired-host", model: "old-model", effort: "high" })).toBe(
      "retired-host · old-model · High",
    );
    expect(selectionLabel({ provider: "<bad>", model: null, effort: null })).toBe(
      "Unknown provider · Provider default · Default",
    );
  });
});
