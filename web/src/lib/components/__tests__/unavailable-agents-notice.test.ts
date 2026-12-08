import { flushSync, mount, unmount } from "svelte";
import { afterEach, beforeEach, describe, expect, it, vi } from "vite-plus/test";
import { runStore } from "../../run.svelte";
import UnavailableAgentsNotice from "../UnavailableAgentsNotice.svelte";

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

describe("UnavailableAgentsNotice", () => {
  const originalFetch = globalThis.fetch;
  let container: HTMLDivElement;

  beforeEach(() => {
    container = document.createElement("div");
    document.body.appendChild(container);
    runStore.destroy();
  });

  afterEach(() => {
    container.remove();
    runStore.destroy();
    globalThis.fetch = originalFetch;
    vi.restoreAllMocks();
  });

  it("renders nothing before discovery or when at least one host is available", async () => {
    const inst = mount(UnavailableAgentsNotice, { target: container, props: { open: true } });
    flushSync();
    expect(container.textContent?.trim()).toBe("");

    globalThis.fetch = vi.fn(async () =>
      jsonResponse({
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
            models: [],
            default_model: null,
          },
        ],
        reason: null,
        target: 10,
        run: null,
        queue: [],
        recent: [],
      }),
    ) as typeof fetch;

    await runStore.attach();
    flushSync();
    expect(container.textContent?.trim()).toBe("");

    void unmount(inst);
  });

  it("renders per-provider setup details and copyable install chips as text nodes and re-checks on demand", async () => {
    let calls = 0;
    const claudeDetail = "CLI detected (claude) — needs the claude-agent-acp ACP adapter.";
    const claudeCmd = "npm install -g @agentclientprotocol/claude-agent-acp";
    const codexDetail = "CLI detected (codex) — needs the codex-acp ACP adapter.";
    const codexCmd = "npm install -g @agentclientprotocol/codex-acp";
    const agyDetail = "CLI detected (agy) — not yet qualified for darwin/arm64 page runs.";
    const untrustedHtmlDetail = "<img src=x onerror=alert(1)>";

    globalThis.fetch = vi.fn(async () => {
      calls += 1;
      if (calls === 1) {
        return jsonResponse({
          available: false,
          providers: [
            {
              id: "claude",
              label: "Claude Code",
              available: false,
              reason: "no_host",
              detail: claudeDetail,
              install_command: claudeCmd,
              supports_default_model: true,
              models: null,
              default_model: null,
            },
            {
              id: "codex",
              label: "Codex",
              available: false,
              reason: "no_host",
              detail: codexDetail,
              install_command: codexCmd,
              supports_default_model: true,
              models: null,
              default_model: null,
            },
            {
              id: "agy",
              label: "Antigravity",
              available: false,
              reason: "incompatible_host",
              detail: agyDetail,
              install_command: null,
              supports_default_model: true,
              models: null,
              default_model: null,
            },
            {
              id: "custom-agent",
              label: "<b>Custom</b>",
              available: false,
              reason: "incompatible_host",
              detail: untrustedHtmlDetail,
              install_command: null,
              supports_default_model: false,
              models: null,
              default_model: null,
            },
          ],
          reason: "incompatible_host",
          target: 10,
          run: null,
          queue: [],
          recent: [],
        });
      }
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
            models: [{ id: "sonnet", label: "Sonnet", efforts: [] }],
            default_model: "sonnet",
          },
        ],
        reason: null,
        target: 10,
        run: null,
        queue: [],
        recent: [],
      });
    }) as typeof fetch;

    await runStore.attach();
    const inst = mount(UnavailableAgentsNotice, { target: container, props: { open: true } });
    flushSync();

    expect(container.textContent).toContain("Local agent runs unavailable — why?");
    const items = Array.from(
      container.querySelectorAll('[aria-label="Unavailable page-run agents"] li'),
    );
    expect(items).toHaveLength(4);
    expect(items[0]?.textContent).toContain("Claude Code");
    expect(items[0]?.textContent).toContain(claudeDetail);
    expect(items[0]?.textContent).toContain(claudeCmd);
    expect(items[0]?.querySelector("button")?.textContent?.trim()).toBe("Copy");
    expect(items[1]?.textContent).toContain("Codex");
    expect(items[1]?.textContent).toContain(codexDetail);
    expect(items[1]?.textContent).toContain(codexCmd);
    expect(items[1]?.querySelector("button")?.textContent?.trim()).toBe("Copy");
    expect(items[2]?.textContent).toContain("Antigravity");
    expect(items[2]?.textContent).toContain(agyDetail);
    expect(items[2]?.querySelector("button")).toBeNull();
    expect(items[3]?.textContent).toContain("<b>Custom</b>");
    expect(items[3]?.textContent).toContain(untrustedHtmlDetail);
    expect(container.querySelector("b")).toBeNull();
    expect(container.querySelector('img[src="x"]')).toBeNull();

    const recheckBtn = Array.from(container.querySelectorAll("button")).find((b) =>
      b.textContent?.includes("Re-check agents"),
    );
    expect(recheckBtn).toBeTruthy();
    recheckBtn?.click();

    await vi.waitFor(() => {
      expect(calls).toBe(2);
      expect(container.textContent?.trim()).toBe("");
    });

    void unmount(inst);
  });
});
