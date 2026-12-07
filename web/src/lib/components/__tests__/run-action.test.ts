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

  it("renders unavailable hosts disabled with their reason and preserves keyboard selection across available hosts", async () => {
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

    // Unavailable Codex button is disabled and its reason is surfaced in the popover.
    expect(providerButtons[0].disabled).toBe(false);
    expect(providerButtons[1].disabled).toBe(true);
    expect(providerButtons[2].disabled).toBe(false);
    const popoverText =
      document.querySelector('[aria-label="Agent configuration"]')?.textContent ?? "";
    expect(popoverText).toContain("Codex");
    expect(popoverText).toMatch(/not installed|no_host/i);

    // ArrowRight from Claude skips disabled Codex and focuses Fourth Fixture!
    providerButtons[0].focus();
    expect(document.activeElement).toBe(providerButtons[0]);
    providerButtons[0].dispatchEvent(
      new KeyboardEvent("keydown", { key: "ArrowRight", bubbles: true }),
    );
    flushSync();
    expect(document.activeElement).toBe(providerButtons[2]);

    // ArrowLeft wraps back over disabled Codex to Claude!
    providerButtons[2].dispatchEvent(
      new KeyboardEvent("keydown", { key: "ArrowLeft", bubbles: true }),
    );
    flushSync();
    expect(document.activeElement).toBe(providerButtons[0]);

    // End jumps to last enabled host (Fourth Fixture); clicking selects it.
    providerButtons[0].dispatchEvent(new KeyboardEvent("keydown", { key: "End", bubbles: true }));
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
});
