import type { QueryClient } from "@tanstack/svelte-query";
import {
  ApiError,
  type ProviderInfo,
  type RunKind,
  type RunSnapshot,
  type RunsInfo,
  type StartRunBody,
  apiClient,
  unwrap,
} from "./api/client";
import { queryClient, queryKeys } from "./api/queries";
import {
  type EventSourceLike,
  type SSEDeltaEvent,
  type SSEPhaseEvent,
  type SSEStepEvent,
  createEventStream,
} from "./api/sse";
import { authStore } from "./auth.svelte";

export const MAX_STREAM_CHARS = 2000;
export const MAX_STEPS = 50;
export const MAX_STREAM_RETRIES = 2;

export function outcomeText(run: RunSnapshot): string {
  if (run.status === "done") {
    return run.summary || "Done.";
  }
  if (run.status === "stopped") {
    return "Stopped. What was already stored stays.";
  }
  return "Failed: " + (run.error ? run.error.detail : "the run ended without a result");
}

function parseEventJSON<T>(raw: string): T | null {
  try {
    return JSON.parse(raw) as T;
  } catch {
    return null;
  }
}

export function createRunStore(qc: QueryClient = queryClient) {
  let available = $state(false);
  let providers = $state<ProviderInfo[]>([]);
  let startError = $state<string | null>(null);
  let reason = $state<string | null>(null);
  let target = $state(0);
  let run = $state<RunSnapshot | null>(null);
  let watched = $state<number | null>(null);
  let starting = $state(false);
  let stopping = $state(false);
  let message = $state<string | null>(null);
  let dismissed = $state(false);
  let queue = $state<RunSnapshot[]>([]);
  let recent = $state<RunSnapshot[]>([]);

  const working = $derived(Boolean(run && run.status === "running"));
  const watchedRun = $derived(run && run.id === watched ? run : null);

  let source: EventSourceLike | null = null;
  let endedRunId: number | null = null;
  let streamErrors = 0;
  let stateSeq = 0;

  function closeStream(): void {
    if (source) {
      source.close();
      source = null;
    }
  }

  // The server ends the stream once nothing works or waits; closing first avoids a reconnect.
  function closeStreamIfIdle(): void {
    if (!working && queue.length === 0) {
      closeStream();
    }
  }

  function setQueue(info: { queue?: RunSnapshot[]; recent?: RunSnapshot[] }): void {
    queue = info.queue ?? [];
    recent = info.recent ?? [];
  }

  function chorePosition(
    kind: RunKind,
    subject: string,
    topicId: number | null = null,
  ): "running" | number | null {
    const same = (r: RunSnapshot) =>
      r.kind === kind && r.subject === subject && r.topic_id === topicId;
    if (run && run.status === "running" && same(run)) {
      return "running";
    }
    const index = queue.findIndex(same);
    return index < 0 ? null : index + 1;
  }

  function notifyEnd(runId: number | null, runSubject: string | null = null): void {
    if (runId !== null && endedRunId === runId) {
      return;
    }
    if (runId !== null) {
      endedRunId = runId;
    }
    if (runSubject !== null) {
      void qc.invalidateQueries({ queryKey: queryKeys.subject(runSubject) });
    } else {
      void qc.invalidateQueries({ queryKey: queryKeys.allSubjects() });
    }
  }

  // A stream frame or a stop response never closes the stream: the server ends it once nothing
  // works or waits, and that end (an error event) reconciles through GET /api/runs.
  function applySettled(settled: RunSnapshot, keepStream = false): void {
    // A late answer about an earlier run never replaces the run the queue started since.
    if (!(run && run.id !== settled.id && run.status === "running")) {
      run = settled;
    }
    if (watched === null || watched === settled.id) {
      watched = settled.id;
      message = outcomeText(settled);
    }
    if (!keepStream) {
      closeStreamIfIdle();
    }
    notifyEnd(settled.id, settled.subject);
    if (settled.kind === "map") {
      void qc.invalidateQueries({ queryKey: queryKeys.subjects() });
    }
  }

  function openStream(): void {
    closeStream();
    const es = createEventStream("/api/runs/stream");
    if (!es) {
      return;
    }
    source = es;

    es.addEventListener("snapshot", (ev: MessageEvent<string>) => {
      if (source !== es) {
        return;
      }
      const snap = parseEventJSON<RunSnapshot | null>(ev.data);
      if (snap === null) {
        if (watched !== null) {
          run = null;
          closeStream();
          message = "Lost track of the run — the page server restarted.";
          notifyEnd(watched);
          return;
        }
        run = null;
        closeStreamIfIdle();
        return;
      }
      if (snap.status !== "running") {
        if (snap.id === endedRunId) {
          run = snap;
          closeStreamIfIdle();
        } else {
          applySettled(snap);
        }
        return;
      }
      run = snap;
      queue = queue.filter((r) => r.id !== snap.id);
      if (watched !== snap.id) {
        // The next queued run started: follow it.
        watched = snap.id;
        message = null;
        dismissed = false;
      }
    });

    es.addEventListener("queue", (ev: MessageEvent<string>) => {
      if (source !== es) {
        return;
      }
      const data = parseEventJSON<{ queue: RunSnapshot[]; recent: RunSnapshot[] }>(ev.data);
      if (!data) {
        return;
      }
      setQueue(data);
    });

    es.addEventListener("phase", (ev: MessageEvent<string>) => {
      if (source !== es) {
        return;
      }
      const data = parseEventJSON<SSEPhaseEvent>(ev.data);
      if (!data || !run || run.id !== data.id) {
        return;
      }
      streamErrors = 0;
      run = {
        ...run,
        phase: data.phase,
        active_tool: data.active_tool,
      };
    });

    es.addEventListener("delta", (ev: MessageEvent<string>) => {
      if (source !== es) {
        return;
      }
      const data = parseEventJSON<SSEDeltaEvent>(ev.data);
      if (!data || !run || run.id !== data.id) {
        return;
      }
      streamErrors = 0;
      const nextThought = data.reset
        ? data.text.slice(-MAX_STREAM_CHARS)
        : (run.thought + data.text).slice(-MAX_STREAM_CHARS);
      run = {
        ...run,
        thought: nextThought,
        thought_channel: data.channel,
      };
    });

    es.addEventListener("step", (ev: MessageEvent<string>) => {
      if (source !== es) {
        return;
      }
      const data = parseEventJSON<SSEStepEvent>(ev.data);
      if (!data || !run || run.id !== data.id) {
        return;
      }
      streamErrors = 0;
      run = {
        ...run,
        steps: [...run.steps, data.step].slice(-MAX_STEPS),
      };
      if (data.refresh) {
        void qc.invalidateQueries({ queryKey: queryKeys.subject(run.subject) });
        if (run.kind === "map") void qc.invalidateQueries({ queryKey: queryKeys.subjects() });
      }
    });

    es.addEventListener("done", (ev: MessageEvent<string>) => {
      if (source !== es) {
        return;
      }
      const snap = parseEventJSON<RunSnapshot>(ev.data);
      if (!snap) {
        closeStream();
        return;
      }
      streamErrors = 0;
      applySettled(snap, true);
    });

    es.onerror = () => {
      if (source !== es) {
        return;
      }
      streamErrors += 1;
      closeStream();
      void reconcileAfterStreamError();
    };
  }

  // The queue can move past the watched run while the page is away; its outcome then sits in
  // `recent`. Only a watched id found in neither means the page server restarted.
  function watchedOutcome(info: RunsInfo): RunSnapshot | undefined {
    if (info.run && info.run.id === watched) {
      return info.run;
    }
    return (info.recent ?? []).find((r) => r.id === watched);
  }

  async function reconcileAfterStreamError(): Promise<void> {
    const seq = stateSeq;
    let info: RunsInfo;
    try {
      info = unwrap(await apiClient.GET("/api/runs"));
    } catch {
      if (seq !== stateSeq) {
        return;
      }
      run = null;
      message = "Lost the page server — reload the page when it is back.";
      return;
    }
    if (seq !== stateSeq) {
      return;
    }
    available = info.available;
    providers = info.providers ?? [];
    reason = info.reason;
    target = info.target;
    setQueue(info);
    const current = info.run;
    if (current && current.status === "running") {
      run = current;
      watched = current.id;
      dismissed = false;
      if (streamErrors <= MAX_STREAM_RETRIES) {
        openStream();
      } else {
        message = "Lost live stream connection — reload the page to reconnect.";
      }
      return;
    }
    if (watched === null) {
      // Show a settled run only if this tab has not shown it already.
      if (current && current.id !== endedRunId) {
        applySettled(current);
      } else {
        run = current;
      }
    } else {
      const outcome = watchedOutcome(info);
      if (!outcome) {
        run = current;
        message = "Lost track of the run — the page server restarted.";
        notifyEnd(watched);
      } else if (outcome.id !== endedRunId) {
        applySettled(outcome);
      }
    }
    if (queue.length > 0 && streamErrors <= MAX_STREAM_RETRIES) {
      openStream();
    }
  }

  async function attach(options?: { fromWake?: boolean }): Promise<RunsInfo | null> {
    const seq = ++stateSeq;
    let info: RunsInfo;
    try {
      info = unwrap(await apiClient.GET("/api/runs"));
    } catch {
      if (
        seq === stateSeq &&
        options?.fromWake &&
        (run?.status === "running" || (watched !== null && endedRunId !== watched))
      ) {
        run = null;
        closeStream();
        if (!message) {
          message = "Lost the page server — reload the page when it is back.";
        }
      }
      return null;
    }
    if (seq !== stateSeq) {
      return info;
    }
    if (options?.fromWake) {
      streamErrors = 0;
    }
    if (message?.startsWith("Lost ")) {
      message = null;
    }
    available = info.available;
    providers = info.providers ?? [];
    reason = info.reason;
    target = info.target;
    setQueue(info);
    const incoming = info.run;
    let invalidatedAllSubjects = false;
    if (incoming && incoming.id === endedRunId && incoming.started_at !== run?.started_at) {
      // A restarted page server can reuse the ID of a run this tab already saw finish.
      message = null;
      endedRunId = null;
      dismissed = false;
    }
    if (incoming && incoming.id === endedRunId) {
      // Already settled locally; keep current view state and let the wake check below refresh subjects.
    } else if (
      !options?.fromWake &&
      incoming &&
      incoming.status === "running" &&
      source !== null &&
      watched === incoming.id &&
      run?.id === incoming.id &&
      run.status === "running"
    ) {
      return info;
    } else if (incoming && incoming.status === "running") {
      run = incoming;
      dismissed = false;
      if (watched !== incoming.id || !source || options?.fromWake) {
        watched = incoming.id;
        endedRunId = null;
        streamErrors = 0;
        openStream();
      }
    } else if (watched !== null && endedRunId !== watched) {
      const outcome = watchedOutcome(info);
      if (outcome) {
        applySettled(outcome);
      } else {
        run = incoming;
        closeStream();
        message = "Lost track of the run — the page server restarted.";
        notifyEnd(watched);
        watched = null;
        invalidatedAllSubjects = true;
      }
    } else {
      run = incoming;
    }
    if (queue.length > 0 && !source) {
      openStream();
    }
    if (options?.fromWake && !invalidatedAllSubjects) {
      void qc.invalidateQueries({ queryKey: queryKeys.allSubjects() });
    }
    return info;
  }

  async function start(subject: string, body: StartRunBody): Promise<RunSnapshot | null> {
    // A click while a run works queues behind it; the strip keeps following the working run.
    // The last outcome stays until a run actually starts.
    if (!working) {
      stateSeq += 1;
      watched = null;
      dismissed = false;
    }
    starting = true;
    startError = null;
    try {
      const started = unwrap(
        await apiClient.POST("/api/subjects/{subject}/runs", {
          params: { path: { subject } },
          body,
        }),
      );
      if (started.status === "queued") {
        queue = [...queue.filter((r) => r.id !== started.id), started];
        if (!source) {
          openStream();
        }
        return started;
      }
      stateSeq += 1;
      endedRunId = null;
      streamErrors = 0;
      message = null;
      run = started;
      watched = started.id;
      dismissed = false;
      if (started.status === "running") {
        openStream();
      } else {
        applySettled(started);
      }
      return started;
    } catch (err) {
      const detail = err instanceof Error ? err.message : "unknown error";
      message = "Could not start: " + detail;
      if (err instanceof ApiError) {
        startError = err.code;
        if (err.code === "map_already_exists") {
          void qc.invalidateQueries({ queryKey: queryKeys.subjects() });
          void qc.invalidateQueries({ queryKey: queryKeys.subject(subject) });
        }
        if (err.status === 409) await attach();
      }
      return null;
    } finally {
      starting = false;
    }
  }

  async function remove(id: number): Promise<void> {
    try {
      const res = unwrap(await apiClient.POST("/api/runs/queue/remove", { body: { id } }));
      queue = res.queue;
    } catch (err) {
      const detail = err instanceof Error ? err.message : "unknown error";
      message = "Could not remove: " + detail;
    }
  }

  async function stop(): Promise<void> {
    if (stopping) {
      return;
    }
    stopping = true;
    try {
      const res = unwrap(await apiClient.POST("/api/runs/stop", { body: {} }));
      if (res.run && res.run.status !== "running") {
        applySettled(res.run, true);
      }
    } catch (err) {
      const detail = err instanceof Error ? err.message : "unknown error";
      message = "Could not stop: " + detail;
    } finally {
      stopping = false;
    }
  }

  function dismiss(): void {
    dismissed = true;
    message = null;
  }

  function disconnect(): void {
    stateSeq += 1;
    closeStream();
  }

  function onWake(): void {
    // Check authStore lazily to avoid top-level circular ESM access with auth.svelte.ts.
    if (!authStore.ready || !authStore.paired) {
      return;
    }
    void attach({ fromWake: true });
  }

  function onVisibilityChange(): void {
    if (document.visibilityState === "visible") {
      onWake();
    }
  }

  if (typeof document !== "undefined") {
    document.addEventListener("visibilitychange", onVisibilityChange);
  }
  if (typeof window !== "undefined") {
    window.addEventListener("online", onWake);
  }

  function destroy(): void {
    closeStream();
    if (typeof document !== "undefined") {
      document.removeEventListener("visibilitychange", onVisibilityChange);
    }
    if (typeof window !== "undefined") {
      window.removeEventListener("online", onWake);
    }
  }

  return {
    get available() {
      return available;
    },
    get providers() {
      return providers;
    },
    get startError() {
      return startError;
    },
    get reason() {
      return reason;
    },
    get target() {
      return target;
    },
    get run() {
      return run;
    },
    get watched() {
      return watched;
    },
    get watchedRun() {
      return watchedRun;
    },
    get starting() {
      return starting;
    },
    get stopping() {
      return stopping;
    },
    get message() {
      return message;
    },
    get working() {
      return working;
    },
    get queue() {
      return queue;
    },
    get recent() {
      return recent;
    },
    chorePosition,
    get dismissed() {
      return dismissed;
    },
    attach,
    start,
    stop,
    remove,
    dismiss,
    disconnect,
    destroy,
  };
}

export const runStore = createRunStore(queryClient);
