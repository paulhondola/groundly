import { flushSync, mount, unmount } from "svelte";
import { afterEach, beforeEach, describe, expect, it, vi } from "vite-plus/test";
import { runStore } from "../../run.svelte";
import { runSelection } from "../../run-selection.svelte";
import RunAction from "../RunAction.svelte";

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

describe("RunAction", () => {
  const originalFetch = globalThis.fetch;
  let container: HTMLDivElement;

  beforeEach(() => {
    container = document.createElement("div");
    document.body.appendChild(container);
    localStorage.clear();
    runStore.destroy();
    vi.stubGlobal(
      "ResizeObserver",
      class {
        observe() {}
        unobserve() {}
        disconnect() {}
      },
    );
  });

  afterEach(() => {
    container.remove();
    runStore.destroy();
    globalThis.fetch = originalFetch;
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it("renders unavailable hosts as accessible tabs with setup guidance while keeping Run disabled", async () => {
    const posted: unknown[] = [];
    globalThis.fetch = vi.fn(async (request: Request) => {
      const path = new URL(request.url, "http://localhost").pathname;
      if (path === "/api/runs") {
        return jsonResponse({
          available: true,
          providers: [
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
              available: false,
              reason: "no_host",
              supports_default_model: true,
              models: null,
              default_model: null,
            },
            {
              id: "fourth-fixture",
              label: "Fourth Fixture",
              available: true,
              reason: null,
              supports_default_model: false,
              models: [{ id: "fourth-pro", label: "Fourth Pro", efforts: ["medium"] }],
              default_model: "fourth-pro",
            },
          ],
          reason: null,
          target: 10,
          run: null,
          queue: [],
          recent: [],
        });
      }
      if (path.endsWith("/runs") && request.method === "POST") {
        const body = await request.json();
        posted.push(body);
        return jsonResponse(
          {
            id: 1,
            attempt_id: "att-1",
            kind: "map",
            subject: "PDSS",
            topic_id: null,
            selection: body.selection,
            map_written: false,
            status: "done",
            phase: null,
            active_tool: null,
            thought: "",
            thought_channel: null,
            steps: [],
            summary: "Done.",
            error: null,
            host_outcome: { status: "completed", reason: null, detail: null, exit_code: null },
            isolation_result: { status: "clean", denied: [], unasked: [] },
            gate_writes: [],
            started_at: "2026-12-07T10:00:00Z",
          },
          202,
        );
      }
      return jsonResponse({});
    }) as typeof fetch;

    await runStore.attach();
    const inst = mount(RunAction, {
      target: container,
      props: { subject: "PDSS", kind: "map", label: "Create topic map" },
    });
    flushSync();

    // Clicking primary when unconfigured opens the picker in confirmation mode and selects the first available host.
    const primary = Array.from(container.querySelectorAll("button")).find((b) =>
      b.textContent?.includes("Create topic map"),
    );
    expect(primary).toBeTruthy();
    primary?.click();
    flushSync();

    await vi.waitFor(() => {
      expect(document.querySelector('[aria-label="Providers"]')).toBeTruthy();
    });

    const providerGroup = document.querySelector('[aria-label="Providers"]')!;
    const providerButtons = Array.from(providerGroup.querySelectorAll("button"));
    expect(providerButtons.map((b) => b.textContent?.trim())).toEqual([
      "Claude Code",
      "Codex",
      "Fourth Fixture",
    ]);

    // All provider buttons are accessible so unavailable hosts can be inspected.
    expect(providerButtons[0].disabled).toBe(false);
    expect(providerButtons[1].disabled).toBe(false);
    expect(providerButtons[2].disabled).toBe(false);

    // ArrowRight moves across Claude Code -> Codex -> Fourth Fixture, and ArrowLeft / End navigate smoothly.
    providerButtons[0].focus();
    expect(document.activeElement).toBe(providerButtons[0]);
    providerButtons[0].dispatchEvent(
      new KeyboardEvent("keydown", { key: "ArrowRight", bubbles: true }),
    );
    flushSync();
    expect(document.activeElement).toBe(providerButtons[1]);

    providerButtons[1].dispatchEvent(
      new KeyboardEvent("keydown", { key: "ArrowRight", bubbles: true }),
    );
    flushSync();
    expect(document.activeElement).toBe(providerButtons[2]);

    providerButtons[2].dispatchEvent(
      new KeyboardEvent("keydown", { key: "ArrowLeft", bubbles: true }),
    );
    flushSync();
    expect(document.activeElement).toBe(providerButtons[1]);

    // Clicking unavailable Codex shows its setup panel without overwriting the saved available selection, and disables Run.
    providerButtons[1].click();
    flushSync();
    const codexSetup = document.querySelector('[aria-label="Codex setup"]');
    expect(codexSetup?.textContent).toContain("Not installed on this machine");
    expect(runSelection.current?.provider).toBe("claude");
    const runBtnWhileInspecting = Array.from(
      document.querySelector('[aria-label="Agent configuration"]')?.querySelectorAll("button") ??
        [],
    ).find((b) => b.textContent?.trim() === "Run");
    expect(runBtnWhileInspecting?.disabled).toBe(true);

    // End jumps to Fourth Fixture; clicking selects it and clears the inspection panel.
    providerButtons[1].dispatchEvent(new KeyboardEvent("keydown", { key: "End", bubbles: true }));
    flushSync();
    expect(document.activeElement).toBe(providerButtons[2]);
    providerButtons[2].click();
    flushSync();

    // Fourth Fixture has supports_default_model=false: no "Provider default" option is offered and Run stays disabled.
    const modelGroup = document.querySelector('[aria-label="Models"]')!;
    const modelButtons = Array.from(modelGroup.querySelectorAll("button"));
    expect(modelButtons.map((b) => b.textContent?.trim())).toEqual(["Fourth Pro"]);
    const runBtn = Array.from(
      document.querySelector('[aria-label="Agent configuration"]')?.querySelectorAll("button") ??
        [],
    ).find((b) => b.textContent?.trim() === "Run");
    expect(runBtn?.disabled).toBe(true);

    // Selecting "Fourth Pro" enables Run and launches with fourth-fixture selection.
    modelButtons[0].focus();
    modelButtons[0].click();
    flushSync();
    expect(runSelection.current).toEqual({
      provider: "fourth-fixture",
      model: "fourth-pro",
      effort: null,
    });
    expect(runBtn?.disabled).toBe(false);
    runBtn?.click();
    await vi.waitFor(() => {
      expect(posted).toHaveLength(1);
    });
    expect(posted[0]).toEqual({
      kind: "map",
      selection: { provider: "fourth-fixture", model: "fourth-pro", effort: null },
    });

    void unmount(inst);
  });

  it("shows per-provider setup panel with copyable install_command and Re-check when clicking unavailable providers", async () => {
    const adapterHint = "CLI detected (codex) — needs the codex-acp ACP adapter.";
    const installCmd = "npm install -g @agentclientprotocol/codex-acp";
    let runsCalls = 0;
    globalThis.fetch = vi.fn(async (request: Request) => {
      const path = new URL(request.url, "http://localhost").pathname;
      if (path === "/api/runs" || path === "/api/runs/refresh") {
        runsCalls += 1;
        return jsonResponse({
          available: true,
          providers: [
            {
              id: "claude",
              label: "Claude Code",
              available: true,
              reason: null,
              detail: null,
              install_command: null,
              supports_default_model: true,
              models: [{ id: "sonnet", label: "Sonnet", efforts: ["low", "high"] }],
              default_model: "sonnet",
            },
            {
              id: "codex",
              label: "Codex",
              available: false,
              reason: "no_host",
              detail: adapterHint,
              install_command: installCmd,
              supports_default_model: true,
              models: null,
              default_model: null,
            },
            {
              id: "agy",
              label: "Antigravity",
              available: false,
              reason: "incompatible_host",
              detail: null,
              install_command: null,
              supports_default_model: true,
              models: null,
              default_model: null,
            },
          ],
          reason: null,
          target: 10,
          run: null,
          queue: [],
          recent: [],
        });
      }
      return jsonResponse({});
    }) as typeof fetch;

    await runStore.attach();
    runSelection.selectProvider("claude");
    const inst = mount(RunAction, {
      target: container,
      props: { subject: "PDSS", kind: "map", label: "Create topic map" },
    });
    flushSync();

    const trigger = container.querySelector<HTMLButtonElement>(
      'button[aria-label^="Agent configuration"], button[aria-label="Choose agent"]',
    );
    expect(trigger).toBeTruthy();
    trigger?.click();
    flushSync();

    await vi.waitFor(() => {
      expect(document.querySelector('[aria-label="Models"]')).toBeTruthy();
    });
    // Initial view for available Claude Code shows its models without unavailable clutter.
    expect(document.querySelector('[aria-label="Codex setup"]')).toBeNull();

    const providerBtns = Array.from(
      document.querySelector('[aria-label="Providers"]')?.querySelectorAll("button") ?? [],
    );
    const codexBtn = providerBtns.find((b) => b.textContent?.includes("Codex"));
    const agyBtn = providerBtns.find((b) => b.textContent?.includes("Antigravity"));
    expect(codexBtn?.getAttribute("title")).toBe(adapterHint);

    // Click Codex -> renders dedicated setup panel with copyable install_command and Re-check button.
    codexBtn?.click();
    flushSync();
    const codexSetup = document.querySelector('[aria-label="Codex setup"]')!;
    expect(codexSetup).toBeTruthy();
    expect(codexSetup.textContent).toContain("Setup required");
    expect(codexSetup.textContent).toContain(adapterHint);
    expect(codexSetup.textContent).toContain(installCmd);
    const codexButtons = Array.from(codexSetup.querySelectorAll("button")).map((b) =>
      b.textContent?.trim(),
    );
    expect(codexButtons).toEqual(["Copy", "Re-check"]);

    const recheckBtn = Array.from(codexSetup.querySelectorAll("button")).find(
      (b) => b.textContent?.trim() === "Re-check",
    );
    const beforeCalls = runsCalls;
    recheckBtn?.click();
    flushSync();
    expect(recheckBtn?.disabled).toBe(true);
    await vi.waitFor(() => {
      expect(runsCalls).toBeGreaterThan(beforeCalls);
      expect(recheckBtn?.disabled).toBe(false);
    });
    flushSync();

    // Click Antigravity -> renders unavailable message without a Copy button.
    agyBtn?.click();
    flushSync();
    const agySetup = document.querySelector('[aria-label="Antigravity setup"]')!;
    expect(agySetup).toBeTruthy();
    expect(agySetup.textContent).toContain("Unavailable");
    expect(agySetup.textContent).toContain("Incompatible host or adapter");
    const agyButtons = Array.from(agySetup.querySelectorAll("button")).map((b) =>
      b.textContent?.trim(),
    );
    expect(agyButtons).toEqual(["Re-check"]);

    void unmount(inst);
  });

  it("keeps exhausted qualified hosts selectable, disables Run until switching pool or refreshing, and calls /api/runs/refresh", async () => {
    let refreshCount = 0;
    let codexExhausted = true;
    const payload = () => ({
      available: true,
      providers: [
        {
          id: "codex",
          label: "Codex",
          available: true,
          reason: null,
          detail: null,
          install_command: null,
          supports_default_model: true,
          models: [{ id: "gpt-5", label: "GPT 5", efforts: ["medium"] }],
          default_model: "gpt-5",
          usage: {
            exhausted: codexExhausted,
            resets_at: null,
            resets_label: codexExhausted ? "14:55" : null,
            checked_at: "2026-12-08T12:50:00Z",
            pools: [
              {
                id: "default",
                label: null,
                model_labels: [],
                five_hour: {
                  window: "5h",
                  used_percent: codexExhausted ? 100 : 12,
                  resets_at: null,
                  resets_label: codexExhausted ? "14:55" : null,
                },
                weekly: {
                  window: "weekly",
                  used_percent: 28,
                  resets_at: null,
                  resets_label: "Dec 14",
                },
                exhausted: codexExhausted,
                resets_at: null,
                resets_label: codexExhausted ? "14:55" : null,
              },
            ],
          },
        },
        {
          id: "agy",
          label: "Antigravity",
          available: true,
          reason: null,
          detail: null,
          install_command: null,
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
                five_hour: {
                  window: "5h",
                  used_percent: 100,
                  resets_at: null,
                  resets_label: "16:29",
                },
                weekly: null,
                exhausted: true,
                resets_at: null,
                resets_label: "16:29",
              },
              {
                id: "claude_gpt",
                label: "Claude and GPT models",
                model_labels: ["Claude Opus 5.5"],
                five_hour: { window: "5h", used_percent: 0, resets_at: null, resets_label: null },
                weekly: null,
                exhausted: false,
                resets_at: null,
                resets_label: null,
              },
            ],
          },
        },
      ],
      reason: null,
      target: 10,
      run: null,
      queue: [],
      recent: [],
    });

    globalThis.fetch = vi.fn(async (request: Request) => {
      const path = new URL(request.url, "http://localhost").pathname;
      if (path === "/api/runs") {
        return jsonResponse(payload());
      }
      if (path === "/api/runs/refresh" && request.method === "POST") {
        refreshCount += 1;
        codexExhausted = false;
        return jsonResponse(payload());
      }
      return jsonResponse({});
    }) as typeof fetch;

    await runStore.attach();
    runSelection.selectProvider("codex");
    const inst = mount(RunAction, {
      target: container,
      props: { subject: "PDSS", kind: "map", label: "Create topic map" },
    });
    flushSync();

    // Primary click with unconfigured selection opens popover on Codex (exhausted) -> Run disabled
    const primary = Array.from(container.querySelectorAll("button")).find((b) =>
      b.textContent?.includes("Create topic map"),
    );
    primary?.click();
    flushSync();

    await vi.waitFor(() => {
      expect(document.querySelector('[aria-label="Providers"]')).toBeTruthy();
    });

    const pop = document.querySelector('[aria-label="Agent configuration"]')!;
    expect(pop.textContent).toContain("Limit reached");
    expect(pop.textContent).toContain("14:55");
    const runBtn = Array.from(pop.querySelectorAll("button")).find(
      (b) => b.textContent?.trim() === "Run",
    );
    expect(runBtn?.disabled).toBe(true);

    // Refresh via POST /api/runs/refresh unlocks Codex
    const refreshBtn = pop.querySelector<HTMLButtonElement>('button[aria-label="Refresh usage"]');
    refreshBtn?.click();
    await vi.waitFor(() => {
      expect(refreshCount).toBe(1);
      expect(runBtn?.disabled).toBe(false);
    });
    expect(pop.textContent).toContain("12%");

    // Switch to Antigravity: Gemini 4 Neon (default) is blocked, Claude Opus 5.5 is enabled
    const agyTab = Array.from(
      document.querySelectorAll<HTMLButtonElement>('[aria-label="Providers"] button'),
    ).find((b) => b.textContent?.includes("Antigravity"));
    agyTab?.click();
    flushSync();
    expect(pop.textContent).toContain("Gemini Models");
    expect(pop.textContent).toContain("Claude and GPT models");
    expect(runBtn?.disabled).toBe(true);

    const claudeModelBtn = Array.from(
      document.querySelectorAll<HTMLButtonElement>('[aria-label="Models"] button'),
    ).find((b) => b.textContent?.includes("Claude Opus 5.5"));
    claudeModelBtn?.click();
    flushSync();
    expect(runBtn?.disabled).toBe(false);

    void unmount(inst);
  });

  it("opens picker and refreshes providers if POST /runs returns 429 quota_exhausted", async () => {
    let phase = 0;
    globalThis.fetch = vi.fn(async (request: Request) => {
      const path = new URL(request.url, "http://localhost").pathname;
      if (path === "/api/runs") {
        const exhausted = phase > 0;
        return jsonResponse({
          available: true,
          providers: [
            {
              id: "claude",
              label: "Claude Code",
              available: true,
              reason: null,
              supports_default_model: true,
              models: [{ id: "sonnet", label: "Sonnet", efforts: ["low"] }],
              default_model: "sonnet",
              usage: exhausted
                ? {
                    exhausted: true,
                    resets_at: null,
                    resets_label: "17:30",
                    checked_at: "2026-12-08T12:50:00Z",
                    pools: [
                      {
                        id: "default",
                        label: null,
                        model_labels: [],
                        five_hour: {
                          window: "5h",
                          used_percent: 100,
                          resets_at: null,
                          resets_label: "17:30",
                        },
                        weekly: null,
                        exhausted: true,
                        resets_at: null,
                        resets_label: "17:30",
                      },
                    ],
                  }
                : null,
            },
          ],
          reason: null,
          target: 10,
          run: null,
          queue: [],
          recent: [],
        });
      }
      if (path.endsWith("/runs") && request.method === "POST") {
        phase = 1;
        return jsonResponse(
          { error: "quota_exhausted", detail: "Claude Code limit reached — resets 17:30." },
          429,
        );
      }
      return jsonResponse({});
    }) as typeof fetch;

    await runStore.attach();
    runSelection.selectProvider("claude");
    runSelection.rememberLaunch({ provider: "claude", model: "sonnet", effort: null });
    const inst = mount(RunAction, {
      target: container,
      props: { subject: "PDSS", kind: "map", label: "Create topic map" },
    });
    flushSync();

    const primary = Array.from(container.querySelectorAll("button")).find((b) =>
      b.textContent?.includes("Create topic map"),
    );
    primary?.click();
    await vi.waitFor(() => {
      const pop = document.querySelector('[aria-label="Agent configuration"]');
      expect(pop?.textContent).toContain("Limit reached");
    });

    void unmount(inst);
  });
});
