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
const IDLE_POLL_MS = 3000;
type RunIdentity = Pick<RunSnapshot, "id" | "started_at">;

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
  let stoppingRun = $state.raw<RunIdentity | null>(null);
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
  let runRevision = 0;
  let queueRevision = 0;
  let sessionSeq = 0;
  let startTail: Promise<RunSnapshot | null> | null = null;
  let idlePoll: ReturnType<typeof setInterval> | null = null;
  let wakeEnabled = true;

  function closeStream(): void {
    if (source) {
      source.close();
      source = null;
    }
  }

  function setQueue(info: { queue?: RunSnapshot[]; recent?: RunSnapshot[] }): void {
    queueRevision += 1;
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

  function applySettled(settled: RunSnapshot): void {
    runRevision += 1;
    run = settled;
    if (watched === null || watched === settled.id) {
      watched = settled.id;
      if (!dismissed) message = outcomeText(settled);
    }
    notifyEnd(settled.id, settled.subject);
    if (settled.kind === "map") {
      void qc.invalidateQueries({ queryKey: queryKeys.subjects() });
    }
  }

  function openStream(idleProbe = false): void {
    closeStream();
    const es = createEventStream("/api/runs/stream");
    if (!es) {
      return;
    }
    source = es;
    let awaitingQueueBaseline = true;
    let idleBaseline = false;

    es.addEventListener("snapshot", (ev: MessageEvent<string>) => {
      if (source !== es) {
        return;
      }
      idleBaseline = false;
      const snap = parseEventJSON<RunSnapshot | null>(ev.data);
      if (snap === null) {
        if (ev.data.trim() === "null") {
          runRevision += 1;
          run = null;
        }
        return;
      }
      runRevision += 1;
      const sameRun = run?.id === snap.id && run.started_at === snap.started_at;
      if (run?.id === snap.id && !sameRun) {
        endedRunId = null;
        watched = null;
      }
      if (snap.status !== "running") {
        if (snap.id === endedRunId || (sameRun && watched === null && !working)) {
          run = snap;
        } else {
          applySettled(snap);
        }
        return;
      }
      run = snap;
      if (queue.some((r) => r.id === snap.id)) {
        queueRevision += 1;
        queue = queue.filter((r) => r.id !== snap.id);
      }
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
      idleBaseline = idleProbe && awaitingQueueBaseline && !working && queue.length === 0;
      if (awaitingQueueBaseline && !working && watched !== null && endedRunId !== watched) {
        const outcome = recent.find((item) => item.id === watched);
        if (outcome) {
          applySettled(outcome);
        } else {
          message = "Lost track of the run — the page server restarted.";
          notifyEnd(watched);
          watched = null;
        }
      }
      awaitingQueueBaseline = false;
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
      runRevision += 1;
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
      runRevision += 1;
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
      runRevision += 1;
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
        return;
      }
      streamErrors = 0;
      applySettled(snap);
    });

    es.onerror = () => {
      if (source !== es) {
        return;
      }
      closeStream();
      // An idle probe's baseline is complete. Its expected EOF needs no discovery request.
      if (idleBaseline) return;
      streamErrors += 1;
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
    const seq = ++stateSeq;
    const runAtRequest = runRevision;
    const queueAtRequest = queueRevision;
    let info: RunsInfo;
    try {
      info = unwrap(await apiClient.GET("/api/runs"));
    } catch {
      if (seq !== stateSeq || runAtRequest !== runRevision || queueAtRequest !== queueRevision) {
        return;
      }
      run = null;
      message = "Lost the page server — reload the page when it is back.";
      return;
    }
    if (seq !== stateSeq || runAtRequest !== runRevision || queueAtRequest !== queueRevision) {
      return;
    }
    available = info.available;
    providers = info.providers ?? [];
    reason = info.reason;
    target = info.target;
    setQueue(info);
    runRevision += 1;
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
    const runAtRequest = runRevision;
    const queueAtRequest = queueRevision;
    let info: RunsInfo;
    try {
      info = unwrap(await apiClient.GET("/api/runs"));
    } catch {
      if (
        seq === stateSeq &&
        runAtRequest === runRevision &&
        queueAtRequest === queueRevision &&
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
    available = info.available;
    providers = info.providers ?? [];
    reason = info.reason;
    target = info.target;
    if (runAtRequest !== runRevision || queueAtRequest !== queueRevision) {
      if (options?.fromWake) void qc.invalidateQueries({ queryKey: queryKeys.allSubjects() });
      return info;
    }
    if (options?.fromWake) {
      streamErrors = 0;
    }
    if (message?.startsWith("Lost ")) {
      message = null;
    }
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
      runRevision += 1;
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
        runRevision += 1;
        run = incoming;
        message = "Lost track of the run — the page server restarted.";
        notifyEnd(watched);
        watched = null;
        invalidatedAllSubjects = true;
      }
    } else {
      runRevision += 1;
      run = incoming;
    }
    if (options?.fromWake && !working && queue.length === 0) {
      closeStream();
    } else if (queue.length > 0 && !source) {
      openStream();
    }
    if (options?.fromWake && !invalidatedAllSubjects) {
      void qc.invalidateQueries({ queryKey: queryKeys.allSubjects() });
    }
    return info;
  }

  async function refreshProviders(): Promise<RunsInfo | null> {
    const seq = ++stateSeq;
    let info: RunsInfo;
    try {
      info = unwrap(await apiClient.POST("/api/runs/refresh", { body: {} }));
    } catch {
      return null;
    }
    if (seq !== stateSeq) {
      return info;
    }
    available = info.available;
    providers = info.providers ?? [];
    reason = info.reason;
    target = info.target;
    setQueue(info);
    return info;
  }

  function start(subject: string, body: StartRunBody): Promise<RunSnapshot | null> {
    const session = sessionSeq;
    const send = () => postStart(subject, body, session);
    starting = true;
    const next = (startTail ? startTail.then(send, send) : send()).finally(() => {
      if (startTail === next) {
        startTail = null;
        starting = false;
      }
    });
    startTail = next;
    return next;
  }

  async function postStart(
    subject: string,
    body: StartRunBody,
    session: number,
  ): Promise<RunSnapshot | null> {
    if (session !== sessionSeq) {
      return null;
    }
    // A click while a run works queues behind it; the strip keeps following the working run.
    // The last outcome stays until a run actually starts.
    if (!working) {
      watched = null;
      dismissed = false;
    }
    startError = null;
    const runAtRequest = runRevision;
    const queueAtRequest = queueRevision;
    try {
      const started = unwrap(
        await apiClient.POST("/api/subjects/{subject}/runs", {
          params: { path: { subject } },
          body,
        }),
      );
      if (session !== sessionSeq) {
        return null;
      }
      if (started.status === "queued") {
        if (
          queueAtRequest === queueRevision &&
          run?.id !== started.id &&
          !recent.some((r) => r.id === started.id) &&
          !queue.some((r) => r.id === started.id)
        ) {
          queueRevision += 1;
          queue = [...queue, started];
        }
        if (!source) {
          openStream();
        }
        return started;
      }
      if (runAtRequest !== runRevision) {
        const alreadyObserved = run?.id === started.id && run.started_at === started.started_at;
        if (!source || (!working && !alreadyObserved)) {
          streamErrors = 0;
          openStream();
        }
        return started;
      }
      runRevision += 1;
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
      if (session !== sessionSeq) {
        return null;
      }
      const detail = err instanceof Error ? err.message : "unknown error";
      message = "Could not start: " + detail;
      if (err instanceof ApiError) {
        startError = err.code;
        if (err.code === "map_already_exists") {
          void qc.invalidateQueries({ queryKey: queryKeys.subjects() });
          void qc.invalidateQueries({ queryKey: queryKeys.subject(subject) });
        }
        if (err.status === 409 || err.status === 429) await attach();
      }
      return null;
    }
  }

  async function remove(id: number): Promise<void> {
    const session = sessionSeq;
    try {
      unwrap(await apiClient.POST("/api/runs/queue/remove", { body: { id } }));
      if (session === sessionSeq) {
        queueRevision += 1;
        queue = queue.filter((item) => item.id !== id);
      }
    } catch (err) {
      if (session !== sessionSeq) return;
      const detail = err instanceof Error ? err.message : "unknown error";
      message = "Could not remove: " + detail;
    }
  }

  async function stop(requested: RunIdentity): Promise<void> {
    const { id, started_at } = requested;
    const matches = (candidate: RunIdentity | null) =>
      candidate?.id === id && candidate.started_at === started_at;
    if (!matches(watchedRun) || !working || matches(stoppingRun)) {
      return;
    }
    const session = sessionSeq;
    const stillCurrent = () => session === sessionSeq && matches(watchedRun) && working;
    stoppingRun = requested;
    try {
      const { run: stopped } = unwrap(
        await apiClient.POST("/api/runs/stop", { body: { id, started_at } }),
      );
      if (stillCurrent() && stopped && matches(stopped) && stopped.status !== "running") {
        applySettled(stopped);
      }
    } catch (err) {
      if (!stillCurrent()) return;
      const detail = err instanceof Error ? err.message : "unknown error";
      message = "Could not stop: " + detail;
    } finally {
      if (stoppingRun === requested) stoppingRun = null;
    }
  }

  function dismiss(): void {
    dismissed = true;
    message = null;
  }

  function disconnect(): void {
    stateSeq += 1;
    sessionSeq += 1;
    wakeEnabled = false;
    startTail = null;
    starting = false;
    stoppingRun = null;
    if (idlePoll !== null) {
      clearInterval(idlePoll);
      idlePoll = null;
    }
    closeStream();
  }

  function observe(): () => void {
    wakeEnabled = true;
    let initializing = true;
    void attach().finally(() => {
      initializing = false;
    });
    idlePoll = setInterval(() => {
      if (
        authStore.ready &&
        authStore.paired &&
        !source &&
        !starting &&
        !initializing &&
        document.visibilityState === "visible"
      ) {
        openStream(true);
      }
    }, IDLE_POLL_MS);
    return disconnect;
  }

  function onWake(): void {
    // Check authStore lazily to avoid top-level circular ESM access with auth.svelte.ts.
    if (!wakeEnabled || !authStore.ready || !authStore.paired) {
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
    disconnect();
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
      return (
        stoppingRun !== null &&
        stoppingRun.id === watchedRun?.id &&
        stoppingRun.started_at === watchedRun.started_at
      );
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
    refreshProviders,
    observe,
    start,
    stop,
    remove,
    dismiss,
    disconnect,
    destroy,
  };
}

export const runStore = createRunStore(queryClient);
