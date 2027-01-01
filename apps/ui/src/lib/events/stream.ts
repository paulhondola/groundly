import type { QueryClient, QueryFilters } from "@tanstack/svelte-query";
import type { components } from "#lib/api/schema.js";
import { unreached } from "#lib/api/client.js";
import { FINISHED } from "#lib/jobs/queries.js";
import { readStatus } from "#lib/status/queries.js";

type Schemas = components["schemas"];

/** A job's list and detail are each read at most this often on the word of events. */
const READ_EVERY_MS = 1000;
const REOPEN_MS = 3000;
/** Steps Core keeps per run. */
const STEPS = 50;

const STEP_WORDS = new Map([
  ["outline", "Reading the course outline"],
  ["search", "Searching the course"],
  ["get_page", "Reading a page"],
  ["submit_tree", "Saving the topic map"],
  ["topic", "Reading the topic"],
  ["progress", "Checking your progress"],
  ["submit_questions", "Saving questions"],
  ["answers_to_review", "Reading your answers"],
  ["review_answers", "Saving the reviews"],
]);

/** The page's sentence for a step. A tool's name comes from the agent and is never shown. */
export function runWords(tool: string, state: string): string {
  const words = STEP_WORDS.get(tool) ?? "Using a tool";
  return state === "failed" ? `${words} did not work` : words;
}

/**
 * Keeps the queries true to Core over one `/api/events` stream. Events only say what changed, so
 * the state is read again, and all of it each time the stream opens: nothing is replayed.
 * A hidden tab holds no stream, because a browser opens only six connections to one host.
 */
export function followEvents(client: QueryClient): () => void {
  let source: EventSource | null = null;
  let reopen: ReturnType<typeof setTimeout> | undefined;
  const readAt = new Map<string, number>();
  const waiting = new Map<string, ReturnType<typeof setTimeout>>();

  // A first read still in flight would be reused, though it may predate the change.
  async function reread(filters: QueryFilters) {
    await client.cancelQueries(filters);
    await client.invalidateQueries(filters);
  }

  // The first event reads at once; those within the next second share one read at its end.
  function read(queryKey: (string | number)[]) {
    const name = queryKey.join("/");
    if (waiting.has(name)) return;
    const now = () => {
      waiting.delete(name);
      readAt.set(name, Date.now());
      void reread({ queryKey, exact: true });
    };
    const wait = (readAt.get(name) ?? 0) + READ_EVERY_MS - Date.now();
    if (wait <= 0) now();
    else waiting.set(name, setTimeout(now, wait));
  }

  function onJob(event: MessageEvent<string>) {
    const job: Schemas["JobEvent"] = JSON.parse(event.data);
    read(["jobs"]);
    read(["jobs", job.id]);
    // A finished job changed its subject's files, map, questions or reviews.
    if (FINISHED.has(job.state)) {
      // A job may name its course in another case than the page does.
      const course = job.subject.toLowerCase();
      void reread({
        // A search starts a service: the tab that shows one asks it again itself.
        predicate: ({ queryKey: [kind, name] }) =>
          kind === "subjects" ||
          (kind !== "search" && typeof name === "string" && name.toLowerCase() === course),
      });
    }
  }

  function onRun(event: MessageEvent<string>) {
    const { id, tool, state, summary }: Schemas["RunEvent"] = JSON.parse(event.data);
    client.setQueryData<Schemas["JobDetail"]>(["jobs", id], (job) => {
      if (!job?.run) return job;
      const run =
        tool && state
          ? { ...job.run, steps: [...job.run.steps, { tool, state }].slice(-STEPS) }
          : { ...job.run, summary: summary ?? job.run.summary };
      return { ...job, run };
    });
    // Core's own list wins over one a read in flight may have overwritten or doubled. The list
    // holds a working run's counts.
    read(["jobs"]);
    read(["jobs", id]);
  }

  // Whether nothing is lost that the page hasn't read yet. True before the first stream opens,
  // so that a Core that goes away by then is still said.
  let connected = true;

  function open() {
    source = new EventSource("/api/events");
    source.addEventListener("job", onJob);
    source.addEventListener("run", onRun);
    source.onopen = () => {
      connected = true;
      // A search is asked again only if it never reached Core.
      void reread({
        predicate: ({ queryKey, state }) => queryKey[0] !== "search" || unreached(state.error),
      });
    };
    source.onerror = () => {
      // Once per loss: if Core is gone, the read says so in place of states that may be old.
      if (connected) read(["jobs"]);
      connected = false;
      // At every error, the browser's retries too: a stopping Core can end the stream while it
      // still answers, and only a later read finds it gone.
      void readStatus(client);
      // The browser retries a dropped stream itself, but never one the server refused.
      if (source?.readyState === EventSource.CLOSED) reopen = setTimeout(open, REOPEN_MS);
    };
  }

  function close() {
    clearTimeout(reopen);
    source?.close();
    source = null;
  }

  function watch() {
    if (document.visibilityState === "hidden") close();
    else if (!source) open();
  }

  // A course made outside the page is in no list until its first reading ends: ask for the list
  // once for each such job.
  const askedFor = new Set<number>();
  const unsubscribe = client.getQueryCache().subscribe((event) => {
    if (event.type !== "updated" || event.action.type !== "success") return;
    // Core announces no progress: a working import is followed by reading the list again. A
    // hidden tab holds no stream, and a read that fails repeats nothing.
    const { queryKey } = event.query;
    if (source && queryKey.length === 1 && queryKey[0] === "jobs") {
      const listed = client.getQueryData<Schemas["JobList"]>(["jobs"])?.jobs;
      if (listed?.some((j) => j.kind === "import" && j.state === "running")) read(["jobs"]);
    }
    const jobs = client.getQueryData<Schemas["JobList"]>(["jobs"])?.jobs;
    const list = client.getQueryData<Schemas["SubjectList"]>(["subjects"]);
    if (!jobs || !list) return;
    const known = new Set([...list.subjects, ...list.broken].map((s) => s.name.toLowerCase()));
    const fresh = jobs.filter(
      (j) =>
        j.kind === "index" &&
        !FINISHED.has(j.state) &&
        !askedFor.has(j.id) &&
        !known.has(j.subject.toLowerCase()),
    );
    if (!fresh.length) return;
    for (const job of fresh) askedFor.add(job.id);
    void reread({ queryKey: ["subjects"] });
  });

  document.addEventListener("visibilitychange", watch);
  watch();
  return () => {
    unsubscribe();
    document.removeEventListener("visibilitychange", watch);
    waiting.forEach(clearTimeout);
    close();
  };
}
