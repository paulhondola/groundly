import { afterEach, beforeEach, describe, expect, it, vi } from "vite-plus/test";
import type { RunSnapshot } from "../api/client";
import { createAppQueryClient } from "../api/queries";
import { type EventSourceLike, setEventStreamFactory } from "../api/sse";
import { authStore } from "../auth.svelte";
import { createRunStore, runStore } from "../run.svelte";

class MockEventSource implements EventSourceLike {
  static instances: MockEventSource[] = [];

  readonly url: string;
  closed = false;
  onerror: ((ev: Event) => void) | null = null;
  private listeners = new Map<string, Array<(ev: MessageEvent<string>) => void>>();

  constructor(url: string) {
    this.url = url;
    MockEventSource.instances.push(this);
  }

  addEventListener(type: string, cb: (ev: MessageEvent<string>) => void): void {
    const existing = this.listeners.get(type) ?? [];
    existing.push(cb);
    this.listeners.set(type, existing);
  }

  close(): void {
    this.closed = true;
  }

  emit(type: string, data: unknown): void {
    const event = { data: JSON.stringify(data) } as MessageEvent<string>;
    for (const cb of this.listeners.get(type) ?? []) {
      cb(event);
    }
  }

  triggerError(): void {
    this.onerror?.(new Event("error"));
  }
}

function makeSnapshot(overrides: Partial<RunSnapshot> = {}): RunSnapshot {
  return {
    selection: { provider: "claude" },
    map_written: false,
    id: 1,
    attempt_id: "attempt-1",
    kind: "write",
    subject: "PDSS",
    topic_id: 7,
    status: "running",
    phase: "starting",
    active_tool: null,
    thought: "",
    thought_channel: null,
    steps: [],
    summary: null,
    error: null,
    host_outcome: null,
    isolation_result: { status: "pending", denied: [], unasked: [] },
    gate_writes: [],
    started_at: "2026-11-24T10:00:00+00:00",
    ...overrides,
  };
}

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function deferredResponse() {
  let resolve!: (response: Response) => void;
  const promise = new Promise<Response>((complete) => {
    resolve = complete;
  });
  return { promise, resolve };
}

describe("createRunStore", () => {
  const originalFetch = globalThis.fetch;
  let fetchMock: ReturnType<typeof vi.fn>;
  let createdStores: Array<ReturnType<typeof createRunStore>> = [];

  function makeStore(qc = createAppQueryClient()) {
    const store = createRunStore(qc);
    createdStores.push(store);
    return store;
  }

  beforeEach(() => {
    runStore.destroy();
    authStore.resetForTests();
    createdStores = [];
    MockEventSource.instances = [];
    fetchMock = vi.fn();
    globalThis.fetch = fetchMock as unknown as typeof fetch;
    setEventStreamFactory((url) => new MockEventSource(url));
  });

  afterEach(() => {
    for (const store of createdStores) {
      store.destroy();
    }
    createdStores = [];
    authStore.resetForTests();
    setEventStreamFactory(null);
    globalThis.fetch = originalFetch;
    vi.restoreAllMocks();
  });

  it("streams snapshot, phase, coalesced deltas capped at 2000 chars, subject-scoped step refresh, query invalidation, and done", async () => {
    const qc = createAppQueryClient();
    const invalidateSpy = vi.spyOn(qc, "invalidateQueries");
    const store = createRunStore(qc);

    const initial = makeSnapshot({ id: 10, subject: "PDSS" });
    fetchMock.mockResolvedValueOnce(jsonResponse(initial, 202));

    await store.start("PDSS", { kind: "write", topic_id: 7 });

    expect(fetchMock).toHaveBeenCalledTimes(1);
    const startReq = fetchMock.mock.calls[0][0] as Request;
    expect(startReq.method).toBe("POST");
    expect(new URL(startReq.url).pathname).toBe("/api/subjects/PDSS/runs");
    expect(await startReq.json()).toEqual({ kind: "write", topic_id: 7 });

    expect(MockEventSource.instances).toHaveLength(1);
    const es = MockEventSource.instances[0];
    expect(es.url).toBe("/api/runs/stream");

    es.emit("snapshot", initial);
    expect(store.run?.id).toBe(10);

    es.emit("phase", { id: 10, phase: "writing", active_tool: "Drafting questions" });
    expect(store.run?.phase).toBe("writing");
    expect(store.run?.active_tool).toBe("Drafting questions");

    es.emit("delta", { id: 10, channel: "thinking", text: "Initial plan", reset: true });
    expect(store.run?.thought).toBe("Initial plan");
    expect(store.run?.thought_channel).toBe("thinking");

    const overflow = "x".repeat(2050);
    es.emit("delta", { id: 10, channel: "text", text: overflow, reset: false });
    expect(store.run?.thought).toHaveLength(2000);
    expect(store.run?.thought).toBe(overflow.slice(-2000));
    expect(store.run?.thought_channel).toBe("text");

    es.emit("step", { id: 10, step: "Submitting 1 questions", refresh: false });
    expect(store.run?.steps).toEqual(["Submitting 1 questions"]);
    expect(invalidateSpy).not.toHaveBeenCalled();

    es.emit("step", { id: 10, step: "1 stored, 0 rejected", refresh: true });
    expect(invalidateSpy).toHaveBeenCalledTimes(1);
    expect(invalidateSpy).toHaveBeenLastCalledWith({ queryKey: ["subject", "PDSS"] });

    es.emit("step", { id: 10, step: "2 stored, 0 rejected", refresh: true });
    expect(invalidateSpy).toHaveBeenCalledTimes(2);
    expect(invalidateSpy).toHaveBeenLastCalledWith({ queryKey: ["subject", "PDSS"] });

    const settled = makeSnapshot({
      id: 10,
      subject: "PDSS",
      status: "done",
      phase: null,
      active_tool: null,
      thought: "",
      thought_channel: null,
      steps: ["Submitting 1 questions", "1 stored, 0 rejected", "2 stored, 0 rejected"],
      summary: "Stored 2 questions.",
    });
    es.emit("done", settled);

    // The server, not the page, ends the stream once nothing works or waits.
    expect(es.closed).toBe(false);
    expect(invalidateSpy).toHaveBeenCalledTimes(3);
    expect(invalidateSpy).toHaveBeenLastCalledWith({ queryKey: ["subject", "PDSS"] });
    expect(store.message).toBe("Stored 2 questions.");
    expect(store.working).toBe(false);

    fetchMock.mockResolvedValueOnce(
      jsonResponse({ available: true, reason: null, target: 10, run: settled }),
    );
    es.triggerError();
    await vi.waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2));
    await new Promise((r) => setTimeout(r, 0));
    expect(es.closed).toBe(true);
    expect(MockEventSource.instances).toHaveLength(1);
    expect(store.message).toBe("Stored 2 questions.");
    expect(invalidateSpy).toHaveBeenCalledTimes(3);
    store.destroy();
  });

  it("invalidates subject query once on done and never twice for the same settled run ID", async () => {
    const qc = createAppQueryClient();
    const invalidateSpy = vi.spyOn(qc, "invalidateQueries");
    const store = createRunStore(qc);

    fetchMock.mockResolvedValueOnce(jsonResponse(makeSnapshot({ id: 15, subject: "PDSS" }), 202));
    await store.start("PDSS", { kind: "write", topic_id: 7 });

    const es = MockEventSource.instances[0];
    const settled = makeSnapshot({
      id: 15,
      subject: "PDSS",
      status: "done",
      phase: null,
      summary: "Stored 4 questions.",
    });

    es.emit("done", settled);
    expect(invalidateSpy).toHaveBeenCalledTimes(1);
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ["subject", "PDSS"] });

    // Duplicate settlement for the same run ID (e.g. an in-flight stop() resolving after done)
    fetchMock.mockResolvedValueOnce(jsonResponse({ run: settled }));
    await store.stop(settled);

    expect(invalidateSpy).toHaveBeenCalledTimes(1);
    store.destroy();
  });

  it.each(["running", "done"] as const)(
    "adopts a %s replacement run with a reused ID on wake",
    async (status) => {
      const store = createRunStore(createAppQueryClient());
      const first = makeSnapshot({ id: 1, subject: "PDSS" });
      try {
        fetchMock.mockResolvedValueOnce(jsonResponse(first, 202));
        await store.start("PDSS", { kind: "write", topic_id: 7 });
        MockEventSource.instances[0].emit("done", {
          ...first,
          status: "done",
          summary: "Old outcome",
        });
        const replacement = makeSnapshot({
          id: 1,
          subject: "APD",
          started_at: "2026-11-25T12:00:00Z",
          status,
          summary: "New outcome",
        });
        fetchMock.mockResolvedValueOnce(jsonResponse({ run: replacement }));
        await store.attach({ fromWake: true });
        expect(store.watchedRun?.subject).toBe("APD");
        expect(store.message).toBe(status === "running" ? null : "New outcome");
        expect(MockEventSource.instances).toHaveLength(status === "running" ? 2 : 1);
      } finally {
        store.destroy();
      }
    },
  );

  it("invalidates all subject queries and reports restart when snapshot is null while watching a running job", async () => {
    const qc = createAppQueryClient();
    const invalidateSpy = vi.spyOn(qc, "invalidateQueries");
    const store = createRunStore(qc);

    fetchMock.mockResolvedValueOnce(jsonResponse(makeSnapshot({ id: 19, subject: "PDSS" }), 202));
    await store.start("PDSS", { kind: "write", topic_id: 7 });

    const es = MockEventSource.instances[0];
    es.emit("snapshot", null);

    expect(es.closed).toBe(false);
    expect(store.message).toBeNull();
    es.emit("queue", { queue: [], recent: [] });
    expect(store.run).toBeNull();
    expect(store.message).toBe("Lost track of the run — the page server restarted.");
    expect(invalidateSpy).toHaveBeenCalledTimes(1);
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ["subject"] });
    store.destroy();
  });

  it("keeps the stream open for the queue baseline after an already-settled snapshot", async () => {
    const qc = createAppQueryClient();
    const invalidateSpy = vi.spyOn(qc, "invalidateQueries");
    const store = createRunStore(qc);

    fetchMock.mockResolvedValueOnce(jsonResponse(makeSnapshot({ id: 21 }), 202));
    await store.start("PDSS", { kind: "write", topic_id: 7 });

    const es = MockEventSource.instances[0];
    es.emit(
      "snapshot",
      makeSnapshot({
        id: 21,
        status: "done",
        phase: null,
        summary: "Stored 5.",
      }),
    );

    const waiting = makeSnapshot({ id: 22, status: "queued" });
    es.emit("queue", { queue: [waiting], recent: [] });
    expect(es.closed).toBe(false);
    expect(store.queue).toEqual([waiting]);
    expect(invalidateSpy).toHaveBeenCalledTimes(1);
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ["subject", "PDSS"] });
    expect(store.message).toBe("Stored 5.");
    store.destroy();
  });

  it("attaches to an active run when start() receives 409 conflict", async () => {
    const qc = createAppQueryClient();
    const store = createRunStore(qc);
    const active = makeSnapshot({ id: 33, kind: "grade", subject: "ALGO", topic_id: null });

    fetchMock
      .mockResolvedValueOnce(
        jsonResponse(
          { error: "already_queued", detail: "this chore is already working or waiting" },
          409,
        ),
      )
      .mockResolvedValueOnce(
        jsonResponse({
          available: true,
          reason: null,
          target: 10,
          run: active,
        }),
      );

    await store.start("PDSS", { kind: "write", topic_id: 7 });

    expect(store.message).toContain("Could not start:");
    expect(store.watched).toBe(33);
    expect(store.run?.id).toBe(33);
    expect(MockEventSource.instances).toHaveLength(1);
    expect(MockEventSource.instances[0].url).toBe("/api/runs/stream");
    store.destroy();
  });

  it("closes EventSource on error, probes GET /api/runs once, and reports lost server on failure (Review Focus #5)", async () => {
    const qc = createAppQueryClient();
    const invalidateSpy = vi.spyOn(qc, "invalidateQueries");
    const store = createRunStore(qc);

    fetchMock
      .mockResolvedValueOnce(jsonResponse(makeSnapshot({ id: 44 }), 202))
      .mockRejectedValueOnce(new TypeError("NetworkError"));

    await store.start("PDSS", { kind: "write", topic_id: 7 });
    const es = MockEventSource.instances[0];

    es.triggerError();
    await vi.waitFor(() => {
      expect(store.message).toBe("Lost the page server — reload the page when it is back.");
    });

    expect(es.closed).toBe(true);
    expect(store.run).toBeNull();
    expect(fetchMock).toHaveBeenCalledTimes(2);
    const probeReq = fetchMock.mock.calls[1][0] as Request;
    expect(probeReq.method).toBe("GET");
    expect(new URL(probeReq.url).pathname).toBe("/api/runs");
    expect(MockEventSource.instances).toHaveLength(1);
    expect(invalidateSpy).not.toHaveBeenCalled();
    store.destroy();
  });

  it("reconciles settled run when EventSource errors after backend stopped the run", async () => {
    const qc = createAppQueryClient();
    const invalidateSpy = vi.spyOn(qc, "invalidateQueries");
    const store = createRunStore(qc);

    fetchMock
      .mockResolvedValueOnce(jsonResponse(makeSnapshot({ id: 55 }), 202))
      .mockResolvedValueOnce(
        jsonResponse({
          available: true,
          reason: null,
          target: 10,
          run: makeSnapshot({ id: 55, status: "stopped", phase: null }),
        }),
      );

    await store.start("PDSS", { kind: "write", topic_id: 7 });
    const es = MockEventSource.instances[0];
    es.triggerError();

    await vi.waitFor(() => {
      expect(invalidateSpy).toHaveBeenCalledTimes(1);
    });

    expect(es.closed).toBe(true);
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ["subject", "PDSS"] });
    expect(store.message).toBe("Stopped. What was already stored stays.");
    store.destroy();
  });

  it("attach() preserves active SSE stream state and ignores stale running response after SSE settlement", async () => {
    const qc = createAppQueryClient();
    const invalidateSpy = vi.spyOn(qc, "invalidateQueries");
    const store = createRunStore(qc);

    fetchMock.mockResolvedValueOnce(jsonResponse(makeSnapshot({ id: 66 }), 202));
    await store.start("PDSS", { kind: "write", topic_id: 7 });
    const es = MockEventSource.instances[0];
    es.emit("delta", { id: 66, channel: "thinking", text: "Live SSE tokens", reset: true });
    es.emit("step", { id: 66, step: "Reading the course", refresh: false });

    // 1. Mid-run route change triggers attach(), which gets an older GET /api/runs snapshot:
    fetchMock.mockResolvedValueOnce(
      jsonResponse({
        available: true,
        reason: null,
        target: 10,
        run: makeSnapshot({ id: 66, thought: "", steps: [] }),
      }),
    );
    await store.attach();

    expect(store.run?.thought).toBe("Live SSE tokens");
    expect(store.run?.steps).toEqual(["Reading the course"]);
    expect(MockEventSource.instances).toHaveLength(1);

    // 2. Race: attach() is in flight while SSE delivers `done`, then stale attach() resolves with status "running":
    let resolveAttach!: (res: Response) => void;
    fetchMock.mockImplementationOnce(
      () =>
        new Promise<Response>((resolve) => {
          resolveAttach = resolve;
        }),
    );
    const pendingAttach = store.attach();
    await vi.waitFor(() => {
      expect(fetchMock).toHaveBeenCalledTimes(3);
    });

    es.emit(
      "done",
      makeSnapshot({
        id: 66,
        status: "done",
        phase: null,
        summary: "Stored 3.",
      }),
    );
    resolveAttach(
      jsonResponse({
        available: true,
        reason: null,
        target: 10,
        run: makeSnapshot({ id: 66, status: "running" }),
      }),
    );
    await pendingAttach;

    expect(store.run?.status).toBe("done");
    expect(store.working).toBe(false);
    expect(invalidateSpy).toHaveBeenCalledTimes(1);
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ["subject", "PDSS"] });
    expect(MockEventSource.instances).toHaveLength(1);
    store.destroy();
  });

  it("caps repeated EventSource error reconnects when GET /api/runs remains running", async () => {
    const qc = createAppQueryClient();
    const store = createRunStore(qc);

    fetchMock.mockResolvedValueOnce(jsonResponse(makeSnapshot({ id: 88 }), 202));
    await store.start("PDSS", { kind: "write", topic_id: 7 });

    const runningInfo = () =>
      jsonResponse({
        available: true,
        reason: null,
        target: 10,
        run: makeSnapshot({ id: 88, status: "running" }),
      });

    for (let i = 0; i < 4; i++) {
      const currentEs = MockEventSource.instances[MockEventSource.instances.length - 1];
      if (currentEs.closed) {
        break;
      }
      fetchMock.mockResolvedValueOnce(runningInfo());
      currentEs.triggerError();
      await vi.waitFor(() => {
        expect(fetchMock).toHaveBeenCalledTimes(i + 2);
      });
      await new Promise((r) => setTimeout(r, 0));
    }

    // Initial connect (1) + capped retries (2) = exactly 3 EventSource connections total
    expect(MockEventSource.instances).toHaveLength(3);
    expect(store.message).toContain("Lost live stream connection");
    store.destroy();
  });

  it("invalidates the settled run subject and guards duplicate stop() calls", async () => {
    const qc = createAppQueryClient();
    const invalidateSpy = vi.spyOn(qc, "invalidateQueries");
    const store = createRunStore(qc);

    fetchMock.mockResolvedValueOnce(jsonResponse(makeSnapshot({ id: 90, subject: "PDSS" }), 202));
    await store.start("PDSS", { kind: "write", topic_id: 7 });

    let resolveStop!: (res: Response) => void;
    fetchMock.mockImplementationOnce(
      () =>
        new Promise<Response>((resolve) => {
          resolveStop = resolve;
        }),
    );

    const requested = makeSnapshot({ id: 90 });
    const p1 = store.stop(requested);
    const p2 = store.stop(requested);
    expect(store.stopping).toBe(true);
    await vi.waitFor(() => {
      expect(fetchMock).toHaveBeenCalledTimes(2);
    });
    const stopReq = fetchMock.mock.calls[1][0] as Request;
    expect(stopReq.method).toBe("POST");
    expect(new URL(stopReq.url).pathname).toBe("/api/runs/stop");
    expect(await stopReq.json()).toEqual({ id: 90, started_at: requested.started_at });

    resolveStop(
      jsonResponse({
        run: makeSnapshot({ id: 90, subject: "PDSS", status: "stopped", phase: null }),
      }),
    );
    await Promise.all([p1, p2]);

    expect(store.stopping).toBe(false);
    expect(invalidateSpy).toHaveBeenCalledTimes(1);
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ["subject", "PDSS"] });
    store.destroy();
  });

  it("resets retry state and re-attaches SSE on visibilitychange/online wake-up, skips when unpaired, and stops after destroy()", async () => {
    authStore.resetForTests({ ready: true });
    const qc = createAppQueryClient();
    const invalidateSpy = vi.spyOn(qc, "invalidateQueries");
    const store = createRunStore(qc);

    fetchMock.mockResolvedValueOnce(jsonResponse(makeSnapshot({ id: 99 }), 202));
    await store.start("PDSS", { kind: "write", topic_id: 7 });

    const runningInfo = () =>
      jsonResponse({
        available: true,
        reason: null,
        target: 10,
        run: makeSnapshot({ id: 99, status: "running" }),
      });

    const exhaustRetries = async () => {
      for (let i = 0; i < 4; i++) {
        const currentEs = MockEventSource.instances[MockEventSource.instances.length - 1];
        if (currentEs.closed) {
          break;
        }
        const beforeCalls = fetchMock.mock.calls.length;
        fetchMock.mockResolvedValueOnce(runningInfo());
        currentEs.triggerError();
        await vi.waitFor(() => {
          expect(fetchMock).toHaveBeenCalledTimes(beforeCalls + 1);
        });
        await new Promise((r) => setTimeout(r, 0));
      }
    };

    await exhaustRetries();
    expect(MockEventSource.instances).toHaveLength(3);
    expect(store.message).toContain("Lost live stream connection");

    // Hidden visibilitychange must not wake up
    const visibilitySpy = vi.spyOn(document, "visibilityState", "get").mockReturnValue("hidden");
    const callsBeforeHidden = fetchMock.mock.calls.length;
    document.dispatchEvent(new Event("visibilitychange"));
    await new Promise((r) => setTimeout(r, 0));
    expect(fetchMock).toHaveBeenCalledTimes(callsBeforeHidden);
    expect(MockEventSource.instances).toHaveLength(3);

    // Visible visibilitychange resets retries, clears Lost message, probes GET /api/runs, opens SSE, invalidates queries
    visibilitySpy.mockReturnValue("visible");
    fetchMock.mockResolvedValueOnce(runningInfo());
    document.dispatchEvent(new Event("visibilitychange"));

    await vi.waitFor(() => {
      expect(MockEventSource.instances).toHaveLength(4);
    });
    expect(fetchMock).toHaveBeenCalledTimes(callsBeforeHidden + 1);
    const wakeReq1 = fetchMock.mock.calls[callsBeforeHidden][0] as Request;
    expect(wakeReq1.method).toBe("GET");
    expect(new URL(wakeReq1.url).pathname).toBe("/api/runs");
    expect(store.message).toBeNull();
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ["subject"] });

    // Exhaust retries again, then wake via window "online"
    await exhaustRetries();
    expect(MockEventSource.instances).toHaveLength(6);
    expect(store.message).toContain("Lost live stream connection");

    const callsBeforeOnline = fetchMock.mock.calls.length;
    fetchMock.mockResolvedValueOnce(runningInfo());
    window.dispatchEvent(new Event("online"));

    await vi.waitFor(() => {
      expect(MockEventSource.instances).toHaveLength(7);
    });
    expect(fetchMock).toHaveBeenCalledTimes(callsBeforeOnline + 1);
    expect(store.message).toBeNull();

    // Unpaired state skips wake-up resync
    authStore.handleUnpaired();
    const callsWhileUnpaired = fetchMock.mock.calls.length;
    document.dispatchEvent(new Event("visibilitychange"));
    window.dispatchEvent(new Event("online"));
    await new Promise((r) => setTimeout(r, 0));
    expect(fetchMock).toHaveBeenCalledTimes(callsWhileUnpaired);

    // After destroy(), wake listeners no longer fire even when paired
    authStore.resetForTests({ ready: true });
    store.destroy();
    const callsAfterDestroy = fetchMock.mock.calls.length;
    const esCountAfterDestroy = MockEventSource.instances.length;
    const invalidatesAfterDestroy = invalidateSpy.mock.calls.length;

    document.dispatchEvent(new Event("visibilitychange"));
    window.dispatchEvent(new Event("online"));
    await new Promise((r) => setTimeout(r, 0));

    expect(fetchMock).toHaveBeenCalledTimes(callsAfterDestroy);
    expect(MockEventSource.instances).toHaveLength(esCountAfterDestroy);
    expect(invalidateSpy).toHaveBeenCalledTimes(invalidatesAfterDestroy);
  });

  it("reconciles settled watched run on wake-up: calls applySettled, updates message, closes stream, and invalidates subject queries", async () => {
    authStore.resetForTests({ ready: true });
    const qc = createAppQueryClient();
    const invalidateSpy = vi.spyOn(qc, "invalidateQueries");
    const store = makeStore(qc);

    fetchMock.mockResolvedValueOnce(jsonResponse(makeSnapshot({ id: 101, subject: "PDSS" }), 202));
    await store.start("PDSS", { kind: "write", topic_id: 7 });

    const es = MockEventSource.instances[0];
    expect(es.closed).toBe(false);
    expect(store.watched).toBe(101);

    const visibilitySpy = vi.spyOn(document, "visibilityState", "get").mockReturnValue("visible");
    fetchMock.mockResolvedValueOnce(
      jsonResponse({
        available: true,
        reason: null,
        target: 10,
        run: makeSnapshot({
          id: 101,
          subject: "PDSS",
          status: "done",
          phase: null,
          summary: "Stored 6 questions.",
        }),
      }),
    );

    document.dispatchEvent(new Event("visibilitychange"));

    await vi.waitFor(() => {
      expect(store.message).toBe("Stored 6 questions.");
    });
    expect(es.closed).toBe(true);
    expect(MockEventSource.instances).toHaveLength(1);
    expect(store.run?.status).toBe("done");
    expect(store.watched).toBe(101);
    expect(store.working).toBe(false);
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ["subject", "PDSS"] });

    visibilitySpy.mockRestore();
  });

  it("handles server restart on wake-up when watched run disappears: sets restart message, clears watched, and invalidates queries", async () => {
    authStore.resetForTests({ ready: true });
    const qc = createAppQueryClient();
    const invalidateSpy = vi.spyOn(qc, "invalidateQueries");
    const store = makeStore(qc);

    fetchMock.mockResolvedValueOnce(jsonResponse(makeSnapshot({ id: 102, subject: "PDSS" }), 202));
    await store.start("PDSS", { kind: "write", topic_id: 7 });

    const es = MockEventSource.instances[0];
    expect(store.watched).toBe(102);

    const visibilitySpy = vi.spyOn(document, "visibilityState", "get").mockReturnValue("visible");
    fetchMock.mockResolvedValueOnce(
      jsonResponse({
        available: true,
        reason: null,
        target: 10,
        run: null,
      }),
    );

    document.dispatchEvent(new Event("visibilitychange"));

    await vi.waitFor(() => {
      expect(store.message).toBe("Lost track of the run — the page server restarted.");
    });
    expect(es.closed).toBe(true);
    expect(store.run).toBeNull();
    expect(store.watched).toBeNull();
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ["subject"] });

    // A fresh attach with watched === null must not show a stale restart banner
    fetchMock.mockResolvedValueOnce(
      jsonResponse({
        available: true,
        reason: null,
        target: 10,
        run: null,
      }),
    );
    await store.attach();
    expect(store.message).toBeNull();

    visibilitySpy.mockRestore();
  });

  it("preserves or restores Lost error banner when wake-up GET /api/runs probe rejects", async () => {
    authStore.resetForTests({ ready: true });
    const qc = createAppQueryClient();
    const store = makeStore(qc);

    fetchMock.mockResolvedValueOnce(jsonResponse(makeSnapshot({ id: 103, subject: "PDSS" }), 202));
    await store.start("PDSS", { kind: "write", topic_id: 7 });

    const runningInfo = () =>
      jsonResponse({
        available: true,
        reason: null,
        target: 10,
        run: makeSnapshot({ id: 103, status: "running" }),
      });

    for (let i = 0; i < 4; i++) {
      const currentEs = MockEventSource.instances[MockEventSource.instances.length - 1];
      if (currentEs.closed) {
        break;
      }
      const beforeCalls = fetchMock.mock.calls.length;
      fetchMock.mockResolvedValueOnce(runningInfo());
      currentEs.triggerError();
      await vi.waitFor(() => {
        expect(fetchMock).toHaveBeenCalledTimes(beforeCalls + 1);
      });
      await new Promise((r) => setTimeout(r, 0));
    }

    expect(store.message).toContain("Lost live stream connection");

    // Wake-up while server is unreachable must NOT clear the "Lost " banner or leave stale running state
    const visibilitySpy = vi.spyOn(document, "visibilityState", "get").mockReturnValue("visible");
    const callsBeforeWake = fetchMock.mock.calls.length;
    fetchMock.mockRejectedValueOnce(new TypeError("NetworkError"));

    document.dispatchEvent(new Event("visibilitychange"));
    await vi.waitFor(() => {
      expect(fetchMock).toHaveBeenCalledTimes(callsBeforeWake + 1);
    });
    await new Promise((r) => setTimeout(r, 0));

    expect(store.message).toContain("Lost ");
    expect(store.run).toBeNull();
    expect(store.working).toBe(false);

    // Also: waking up offline from an active stream with no prior message sets "Lost the page server..."
    store.destroy();
    const store2 = makeStore(qc);
    fetchMock.mockResolvedValueOnce(jsonResponse(makeSnapshot({ id: 104, subject: "PDSS" }), 202));
    await store2.start("PDSS", { kind: "write", topic_id: 7 });
    const es2 = MockEventSource.instances[MockEventSource.instances.length - 1];
    expect(store2.message).toBeNull();

    const callsBeforeWake2 = fetchMock.mock.calls.length;
    fetchMock.mockRejectedValueOnce(new TypeError("NetworkError"));
    document.dispatchEvent(new Event("visibilitychange"));
    await vi.waitFor(() => {
      expect(fetchMock).toHaveBeenCalledTimes(callsBeforeWake2 + 1);
    });
    await new Promise((r) => setTimeout(r, 0));

    expect(store2.message).toBe("Lost the page server — reload the page when it is back.");
    expect(store2.run).toBeNull();
    expect(store2.working).toBe(false);
    expect(es2.closed).toBe(true);

    visibilitySpy.mockRestore();
  });

  it("replaces an active SSE stream and applies fresh snapshot steps on visibilitychange wake-up", async () => {
    authStore.resetForTests({ ready: true });
    const qc = createAppQueryClient();
    const invalidateSpy = vi.spyOn(qc, "invalidateQueries");
    const store = makeStore(qc);

    fetchMock.mockResolvedValueOnce(
      jsonResponse(
        makeSnapshot({ id: 105, subject: "PDSS", steps: ["Checking the subject"] }),
        202,
      ),
    );
    await store.start("PDSS", { kind: "write", topic_id: 7 });
    expect(MockEventSource.instances).toHaveLength(1);
    const es1 = MockEventSource.instances[0];
    expect(es1.closed).toBe(false);

    const visibilitySpy = vi.spyOn(document, "visibilityState", "get").mockReturnValue("visible");
    fetchMock.mockResolvedValueOnce(
      jsonResponse({
        available: true,
        reason: null,
        target: 10,
        run: makeSnapshot({
          id: 105,
          subject: "PDSS",
          status: "running",
          phase: "reading",
          active_tool: "Reading the course",
          steps: ["Checking the subject", "Reading the course"],
        }),
      }),
    );

    document.dispatchEvent(new Event("visibilitychange"));

    await vi.waitFor(() => {
      expect(MockEventSource.instances).toHaveLength(2);
    });
    expect(es1.closed).toBe(true);
    expect(MockEventSource.instances[1].closed).toBe(false);
    expect(store.run?.steps).toEqual(["Checking the subject", "Reading the course"]);
    expect(store.run?.phase).toBe("reading");
    expect(store.run?.active_tool).toBe("Reading the course");
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ["subject"] });

    visibilitySpy.mockRestore();
  });

  it("skips wake-up probes while authStore.ready is false", async () => {
    authStore.resetForTests();
    const qc = createAppQueryClient();
    makeStore(qc);

    const visibilitySpy = vi.spyOn(document, "visibilityState", "get").mockReturnValue("visible");
    document.dispatchEvent(new Event("visibilitychange"));
    window.dispatchEvent(new Event("online"));
    await new Promise((r) => setTimeout(r, 0));

    expect(fetchMock).not.toHaveBeenCalled();
    visibilitySpy.mockRestore();
  });

  describe("queue", () => {
    function runsInfo(overrides: Record<string, unknown> = {}) {
      return {
        available: true,
        providers: [],
        reason: null,
        target: 10,
        run: null,
        queue: [],
        recent: [],
        ...overrides,
      };
    }

    async function working(store: ReturnType<typeof createRunStore>, id = 1) {
      fetchMock.mockResolvedValueOnce(
        jsonResponse(makeSnapshot({ id, kind: "map", subject: "A", topic_id: null }), 202),
      );
      await store.start("A", { kind: "map" });
      const es = MockEventSource.instances[MockEventSource.instances.length - 1];
      es.emit("snapshot", makeSnapshot({ id, kind: "map", subject: "A", topic_id: null }));
      return es;
    }

    it("a start while working returns the queued snapshot and keeps watching the working run", async () => {
      const store = makeStore();
      const es = await working(store);
      const queued = makeSnapshot({
        id: 2,
        kind: "map",
        subject: "B",
        topic_id: null,
        status: "queued",
        phase: null,
      });
      fetchMock.mockResolvedValueOnce(jsonResponse(queued, 202));

      const started = await store.start("B", { kind: "map" });

      expect(started?.status).toBe("queued");
      expect(store.watched).toBe(1);
      expect(store.run?.id).toBe(1);
      expect(store.queue.map((r) => r.id)).toEqual([2]);
      expect(store.working).toBe(true);
      expect(es.closed).toBe(false);
      expect(MockEventSource.instances).toHaveLength(1);
      expect(store.message).toBeNull();
    });

    it("sends a second Start only after the first admission finishes", async () => {
      const store = makeStore();
      const first = deferredResponse();
      const second = deferredResponse();
      fetchMock.mockReturnValueOnce(first.promise).mockReturnValueOnce(second.promise);

      const startingA = store.start("A", { kind: "map" });
      const startingB = store.start("B", { kind: "map" });
      await vi.waitFor(() => expect(fetchMock).toHaveBeenCalled());
      expect(fetchMock).toHaveBeenCalledTimes(1);
      expect(new URL((fetchMock.mock.calls[0][0] as Request).url).pathname).toBe(
        "/api/subjects/A/runs",
      );

      first.resolve(jsonResponse(makeSnapshot({ subject: "A" }), 202));
      await startingA;
      expect(store.starting).toBe(true);
      await vi.waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2));
      expect(new URL((fetchMock.mock.calls[1][0] as Request).url).pathname).toBe(
        "/api/subjects/B/runs",
      );
      second.resolve(jsonResponse(makeSnapshot({ id: 2, subject: "B", status: "queued" }), 202));
      await startingB;
      expect(store.starting).toBe(false);
    });

    it("reconnects immediately when Start races an idle stream baseline", async () => {
      const store = makeStore();
      const waiting = makeSnapshot({ id: 1, status: "queued" });
      fetchMock.mockResolvedValueOnce(jsonResponse(runsInfo({ queue: [waiting] })));
      await store.attach();

      const admission = deferredResponse();
      fetchMock.mockReturnValueOnce(admission.promise);
      const starting = store.start("B", { kind: "map" });
      await vi.waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2));
      const [old] = MockEventSource.instances;
      old.emit("snapshot", null);
      old.emit("queue", { queue: [], recent: [] });
      const active = makeSnapshot({ id: 2, kind: "map", subject: "B", topic_id: null });
      admission.resolve(jsonResponse(active, 202));
      await starting;

      expect(old.closed).toBe(true);
      expect(MockEventSource.instances).toHaveLength(2);
      MockEventSource.instances[1].emit("snapshot", active);
      expect(store.run?.id).toBe(2);
    });

    it("does not restore a job promoted by SSE before its queued response arrives", async () => {
      const store = makeStore();
      const es = await working(store);
      const admission = deferredResponse();
      fetchMock.mockReturnValueOnce(admission.promise);
      const start = store.start("B", { kind: "map" });
      await vi.waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2));

      const active = makeSnapshot({ id: 2, kind: "map", subject: "B", topic_id: null });
      es.emit("snapshot", active);
      es.emit("queue", { queue: [], recent: [] });
      admission.resolve(jsonResponse({ ...active, status: "queued" }, 202));
      await start;

      expect(store.run?.id).toBe(2);
      expect(store.queue).toEqual([]);
    });

    it("keeps the newer queue and current run when an older wake GET arrives", async () => {
      const store = makeStore();
      const es = await working(store);
      const probe = deferredResponse();
      fetchMock.mockReturnValueOnce(probe.promise);
      const wake = store.attach({ fromWake: true });
      await vi.waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2));

      const active = makeSnapshot({ id: 2, kind: "map", subject: "B", topic_id: null });
      const waiting = makeSnapshot({ id: 3, kind: "map", subject: "C", status: "queued" });
      es.emit("snapshot", active);
      es.emit("queue", { queue: [waiting], recent: [] });
      probe.resolve(jsonResponse(runsInfo({ run: makeSnapshot() })));
      await wake;

      expect(store.run?.id).toBe(2);
      expect(store.queue).toEqual([waiting]);
    });

    it("a queue event replaces queue and recent", async () => {
      const store = makeStore();
      const es = await working(store);
      const waiting = makeSnapshot({
        id: 3,
        kind: "map",
        subject: "C",
        topic_id: null,
        status: "queued",
      });
      const failed = makeSnapshot({
        id: 2,
        kind: "map",
        subject: "B",
        topic_id: null,
        status: "failed",
        error: { reason: "nothing_to_map", detail: "no materials" },
      });

      es.emit("queue", { queue: [waiting], recent: [failed] });

      expect(store.queue).toEqual([waiting]);
      expect(store.recent).toEqual([failed]);
      expect(es.closed).toBe(false);
    });

    it("a snapshot of a new running id after done switches watched to it and keeps the stream open", async () => {
      const qc = createAppQueryClient();
      const invalidateSpy = vi.spyOn(qc, "invalidateQueries");
      const store = makeStore(qc);
      const es = await working(store);
      const next = makeSnapshot({ id: 2, kind: "map", subject: "B", topic_id: null });
      es.emit("queue", { queue: [{ ...next, status: "queued" }], recent: [] });

      es.emit(
        "done",
        makeSnapshot({
          id: 1,
          kind: "map",
          subject: "A",
          topic_id: null,
          status: "done",
          summary: "Mapped A.",
        }),
      );
      expect(es.closed).toBe(false);
      expect(store.message).toBe("Mapped A.");
      expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ["subject", "A"] });

      es.emit("snapshot", next);
      es.emit("queue", { queue: [], recent: [] });
      expect(store.watched).toBe(2);
      expect(store.watchedRun?.subject).toBe("B");
      expect(store.message).toBeNull();
      expect(es.closed).toBe(false);

      es.emit("done", { ...next, status: "done", summary: "Mapped B." });
      expect(es.closed).toBe(false);
      expect(store.message).toBe("Mapped B.");
      expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ["subject", "B"] });
    });

    it("follows a run queued elsewhere that starts after done arrived with an empty local queue", async () => {
      const qc = createAppQueryClient();
      const invalidateSpy = vi.spyOn(qc, "invalidateQueries");
      const store = makeStore(qc);
      const es = await working(store);
      expect(store.queue).toEqual([]);

      es.emit(
        "done",
        makeSnapshot({
          id: 1,
          kind: "map",
          subject: "A",
          topic_id: null,
          status: "done",
          summary: "Mapped A.",
        }),
      );
      expect(es.closed).toBe(false);

      const next = makeSnapshot({ id: 2, kind: "map", subject: "B", topic_id: null });
      es.emit("queue", { queue: [{ ...next, status: "queued" }], recent: [] });
      es.emit("snapshot", next);
      es.emit("queue", { queue: [], recent: [] });

      expect(MockEventSource.instances).toHaveLength(1);
      expect(store.watched).toBe(2);
      expect(store.working).toBe(true);
      expect(store.chorePosition("map", "B")).toBe("running");

      es.emit("done", { ...next, status: "done", summary: "Mapped B." });
      expect(store.message).toBe("Mapped B.");
      expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ["subject", "B"] });
    });

    it("chorePosition reports running, the 1-based queue position, or null", async () => {
      const store = makeStore();
      const es = await working(store);
      es.emit("queue", {
        queue: [
          makeSnapshot({ id: 2, kind: "map", subject: "B", topic_id: null, status: "queued" }),
          makeSnapshot({ id: 3, kind: "write", subject: "A", topic_id: 7, status: "queued" }),
        ],
        recent: [],
      });

      expect(store.chorePosition("map", "A")).toBe("running");
      expect(store.chorePosition("map", "B")).toBe(1);
      expect(store.chorePosition("write", "A", 7)).toBe(2);
      expect(store.chorePosition("write", "A", 8)).toBeNull();
      expect(store.chorePosition("grade", "A")).toBeNull();
    });

    it("remove posts the id and keeps jobs added to the queue during the request", async () => {
      const store = makeStore();
      const es = await working(store);
      const keep = makeSnapshot({
        id: 3,
        kind: "map",
        subject: "C",
        topic_id: null,
        status: "queued",
      });
      es.emit("queue", {
        queue: [
          makeSnapshot({ id: 2, kind: "map", subject: "B", topic_id: null, status: "queued" }),
          keep,
        ],
        recent: [],
      });
      const removal = deferredResponse();
      fetchMock.mockReturnValueOnce(removal.promise);
      const remove = store.remove(2);
      await vi.waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2));
      const added = makeSnapshot({ id: 4, subject: "D", status: "queued" });
      es.emit("queue", { queue: [keep, added], recent: [] });

      removal.resolve(jsonResponse({ queue: [keep] }));
      await remove;

      const req = fetchMock.mock.calls[fetchMock.mock.calls.length - 1][0] as Request;
      expect(req.method).toBe("POST");
      expect(new URL(req.url).pathname).toBe("/api/runs/queue/remove");
      expect(await req.json()).toEqual({ id: 2 });
      expect(store.queue).toEqual([keep, added]);
    });

    it("ignores an old stop response after the successor also finished", async () => {
      const store = makeStore();
      const es = await working(store);
      const next = makeSnapshot({ id: 2, kind: "map", subject: "B", topic_id: null });
      es.emit("queue", { queue: [{ ...next, status: "queued" }], recent: [] });
      let resolveStop!: (res: Response) => void;
      fetchMock.mockImplementationOnce(
        () =>
          new Promise<Response>((resolve) => {
            resolveStop = resolve;
          }),
      );

      const stopping = store.stop(makeSnapshot());
      await vi.waitFor(() => {
        expect(resolveStop).toBeTypeOf("function");
      });
      const stopped = makeSnapshot({
        id: 1,
        kind: "map",
        subject: "A",
        topic_id: null,
        status: "stopped",
        phase: null,
      });
      es.emit("done", stopped);
      es.emit("snapshot", next);
      const done = { ...next, status: "done" as const, summary: "Mapped B." };
      es.emit("done", done);
      es.emit("queue", { queue: [], recent: [done, stopped] });
      resolveStop(jsonResponse({ run: stopped }));
      await stopping;

      expect(store.run?.id).toBe(2);
      expect(store.watched).toBe(2);
      expect(store.working).toBe(false);
      expect(store.message).toBe("Mapped B.");
      expect(es.closed).toBe(false);
    });

    it("a remove response with an empty queue leaves the stream open for the next run", async () => {
      const store = makeStore();
      const es = await working(store);
      const next = makeSnapshot({ id: 2, kind: "map", subject: "B", topic_id: null });
      es.emit("queue", {
        queue: [
          { ...next, status: "queued" },
          makeSnapshot({ id: 3, kind: "map", subject: "C", topic_id: null, status: "queued" }),
        ],
        recent: [],
      });
      es.emit(
        "done",
        makeSnapshot({ id: 1, kind: "map", subject: "A", topic_id: null, status: "done" }),
      );
      fetchMock.mockResolvedValueOnce(jsonResponse({ queue: [] }));

      await store.remove(3);

      expect(es.closed).toBe(false);
      es.emit("snapshot", next);
      expect(store.watched).toBe(2);
      expect(store.working).toBe(true);
    });

    it("on wake, a watched run the queue moved past shows its outcome from recent", async () => {
      authStore.resetForTests({ ready: true });
      const store = makeStore();
      await working(store);
      const outcome = makeSnapshot({
        id: 1,
        kind: "map",
        subject: "A",
        topic_id: null,
        status: "done",
        phase: null,
        summary: "Mapped A.",
      });
      const later = makeSnapshot({
        id: 2,
        kind: "map",
        subject: "B",
        topic_id: null,
        status: "failed",
        phase: null,
        error: { reason: "host_exit", detail: "claude exited with code 1" },
      });
      fetchMock.mockResolvedValueOnce(
        jsonResponse(runsInfo({ run: later, recent: [later, outcome] })),
      );

      await store.attach({ fromWake: true });

      expect(store.message).toBe("Mapped A.");
      expect(store.recent).toEqual([later, outcome]);
    });

    it("a stream end with a watched run the queue moved past shows its outcome from recent", async () => {
      const store = makeStore();
      const es = await working(store);
      const outcome = makeSnapshot({
        id: 1,
        kind: "map",
        subject: "A",
        topic_id: null,
        status: "stopped",
        phase: null,
      });
      const later = makeSnapshot({
        id: 2,
        kind: "map",
        subject: "B",
        topic_id: null,
        status: "done",
        phase: null,
        summary: "Mapped B.",
      });
      fetchMock.mockResolvedValueOnce(
        jsonResponse(runsInfo({ run: later, recent: [later, outcome] })),
      );

      es.triggerError();

      await vi.waitFor(() => {
        expect(store.message).toBe("Stopped. What was already stored stays.");
      });
    });

    it("a click that queues keeps the last outcome, and a stream end does not announce it again", async () => {
      const qc = createAppQueryClient();
      const invalidateSpy = vi.spyOn(qc, "invalidateQueries");
      const store = makeStore(qc);
      const es = await working(store);
      const settled = makeSnapshot({
        id: 1,
        kind: "map",
        subject: "A",
        topic_id: null,
        status: "done",
        phase: null,
        summary: "Mapped A.",
      });
      es.emit("done", settled);
      expect(store.message).toBe("Mapped A.");
      fetchMock.mockResolvedValueOnce(
        jsonResponse(
          makeSnapshot({ id: 2, kind: "map", subject: "B", topic_id: null, status: "queued" }),
          202,
        ),
      );

      await store.start("B", { kind: "map" });

      expect(store.message).toBe("Mapped A.");
      store.dismiss();
      invalidateSpy.mockClear();
      fetchMock.mockResolvedValueOnce(jsonResponse(runsInfo({ run: settled, recent: [settled] })));
      es.triggerError();
      await vi.waitFor(() => {
        expect(fetchMock).toHaveBeenCalledTimes(3);
      });
      await Promise.resolve();
      await Promise.resolve();

      expect(store.message).toBeNull();
      expect(invalidateSpy).not.toHaveBeenCalled();
    });

    it("attach shows a queue started elsewhere", async () => {
      const store = makeStore();
      const waiting = makeSnapshot({
        id: 4,
        kind: "map",
        subject: "D",
        topic_id: null,
        status: "queued",
      });
      fetchMock.mockResolvedValueOnce(jsonResponse(runsInfo({ queue: [waiting] })));

      await store.attach();

      expect(store.queue).toEqual([waiting]);
      expect(store.chorePosition("map", "D")).toBe(1);
      expect(MockEventSource.instances).toHaveLength(1);
      MockEventSource.instances[0].emit("snapshot", null);
      expect(store.message).toBeNull();
      expect(MockEventSource.instances[0].closed).toBe(false);
    });
  });
});
