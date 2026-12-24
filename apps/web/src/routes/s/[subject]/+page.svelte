<script lang="ts">
  import { createQuery } from "@tanstack/svelte-query";
  import { tick, untrack } from "svelte";
  import { MediaQuery } from "svelte/reactivity";
  import { api } from "#lib/api/client.js";
  import { message } from "#lib/api/errors.js";
  import { Button } from "#lib/components/ui/button/index.js";
  import { jobsOf } from "#lib/courses/line.js";
  import { markSeen, openCourse } from "#lib/courses/seen.svelte.js";
  import { jobsQuery } from "#lib/jobs/queries.js";
  import TopicMap from "#lib/map/TopicMap.svelte";
  import TopicPanel from "#lib/map/TopicPanel.svelte";
  import PastTests from "#lib/practice/PastTests.svelte";
  import { progressQuery, attemptsQuery, treeQuery } from "#lib/practice/queries.js";
  import RunButton from "#lib/runs/RunButton.svelte";
  import RunStrip from "#lib/runs/RunStrip.svelte";
  import { stripOf } from "#lib/runs/visit.svelte.js";
  import FilesDrawer from "#lib/subjects/FilesDrawer.svelte";
  import { subjectsQuery } from "#lib/subjects/queries.js";
  import type { PageProps } from "./$types.js";

  let { params }: PageProps = $props();

  const outline = createQuery(() => ({
    queryKey: ["outline", params.subject],
    queryFn: async () => {
      const { data, error } = await api.GET("/api/subjects/{subject}/outline", {
        params: { path: { subject: params.subject } },
      });
      if (error) throw new Error(message(error, `could not load ${params.subject}`));
      return data;
    },
  }));
  const tree = createQuery(() => treeQuery(params.subject));
  const progress = createQuery(() => progressQuery(params.subject));
  const attempts = createQuery(() => attemptsQuery(params.subject));
  const subjects = createQuery(() => subjectsQuery());
  // Core's word that there is indexed material; false while that is unknown.
  const indexed = $derived(
    !subjects.isError &&
      subjects.data?.subjects.find((s) => s.name === params.subject)?.indexed === true,
  );

  const jobs = createQuery(() => jobsQuery());
  const courseJobs = $derived(jobsOf(params.subject, subjects.data, jobs.data?.jobs ?? []));
  // The time kept before this opening. It changes only with the course, not as jobs are marked.
  const course = $derived(params.subject);
  const opened = $derived.by(() => {
    const name = course;
    return untrack(() => openCourse(name));
  });
  $effect(() => {
    void opened; // read before anything is marked
    const name = course;
    const latest = courseJobs
      .flatMap((j) => j.finished_at ?? [])
      .sort()
      .at(-1);
    if (latest) untrack(() => markSeen(name, latest));
  });

  // The drawer sits beside the map from 768px. The panel needs room of its own beside the map,
  // so with the drawer open it waits for a wider window and is a sheet until then.
  const wide = new MediaQuery("min-width: 768px");
  const roomy = new MediaQuery("min-width: 70rem");

  const topics = $derived(tree.data?.topics ?? []);
  let selectedId = $state<number | null>(null);
  let lastId: number | null = null;
  const selected = $derived(
    topics.flatMap((t) => [t, ...t.subtopics]).find((t) => t.id === selectedId),
  );

  // A wide window remembers the drawer per subject; a narrow one always starts closed.
  const storageKey = $derived(`groundly:files:${params.subject}`);
  let choice = $derived(readChoice(storageKey));
  let sheetOpen = $state(false);
  const filesOpen = $derived(
    wide.current
      ? choice === "open" ||
          (choice !== "closed" && (tree.data ? tree.data.topics.length === 0 : tree.isError))
      : sheetOpen,
  );

  function readChoice(key: string): string | null {
    try {
      return localStorage.getItem(key);
    } catch {
      return null;
    }
  }

  function setFiles(open: boolean) {
    if (!wide.current) {
      sheetOpen = open;
      return;
    }
    choice = open ? "open" : "closed";
    try {
      localStorage.setItem(storageKey, choice);
    } catch {
      // Storage is refused: the choice lasts for this visit.
    }
  }

  const panelBeside = $derived(wide.current && (!filesOpen || roomy.current));

  // A write run of a topic that isn't open shows above the topics, so it can always be found.
  const strips = $derived.by(() => {
    const byTopic = new Map<number, typeof courseJobs>();
    for (const job of courseJobs) {
      const id = job.run?.flow === "write" ? job.run.topic_id : null;
      if (id === null || id === selected?.id) continue;
      byTopic.set(id, [...(byTopic.get(id) ?? []), job]);
    }
    return [...byTopic].flatMap(([id, runs]) => {
      const run = stripOf(runs, opened);
      return run ? [{ id, run }] : [];
    });
  });
  // No title until the map was read: only then can a topic be said to be gone.
  const titleOf = (id: number) =>
    tree.data &&
    (topics.flatMap((t) => [t, ...t.subtopics]).find((t) => t.id === id)?.title ?? "Removed topic");

  async function select(id: number) {
    selectedId = lastId = id;
    if (!panelBeside) return; // the sheet focuses its own heading when it opens
    await tick();
    document.getElementById("topic-panel-title")?.focus();
  }

  function focusTopic() {
    (
      document.getElementById(`topic-${lastId}`) ?? document.getElementById("topic-filter")
    )?.focus();
  }

  async function close() {
    selectedId = null;
    if (!panelBeside) return; // the sheet returns focus once it has released it
    await tick();
    focusTopic();
  }

  // A new map may not have the open topic.
  $effect(() => {
    if (selectedId !== null && tree.data && !selected) void close();
  });

  // TanStack Query refetches when the tab is shown again, not when a visible window gets focus,
  // which is how a student comes back from the agent beside it.
  function refresh() {
    void outline.refetch();
    void tree.refetch();
    void progress.refetch();
    void attempts.refetch();
    void subjects.refetch();
  }

  // Mastery by topic id, for the map and the panel.
  const mastery = $derived(
    new Map((progress.isError ? [] : progress.data?.topics ?? []).flatMap((t) => [t, ...t.subtopics]).map((t) => [t.id, t])),
  );

  const attemptsNotFound = $derived(
    attempts.data && "notFound" in attempts.data ? new Error(attempts.data.notFound) : null,
  );
  const pastAttempts = $derived(
    attempts.data && !("notFound" in attempts.data) ? attempts.data.attempts : [],
  );

  // Each message is shown once and is retryable if any query with that message needs a retry.
  const groupedErrors = $derived.by(() => {
    const shown = new Map<string, { text: string; retry: boolean }>();
    const add = (error: Error | null, retry: boolean, prefix = "") => {
      if (!error) return;
      const existing = shown.get(error.message);
      if (existing) existing.retry ||= retry;
      else shown.set(error.message, { text: prefix + error.message, retry });
    };
    add(tree.error, !tree.data);
    add(outline.error, !outline.data, "Files: ");
    add(progress.error, false);
    add(attempts.error ?? attemptsNotFound, false);
    return shown;
  });
  const drawerRetry = $derived(!!outline.error && !!groupedErrors.get(outline.error.message)?.retry);
  const alerts = $derived(
    [...groupedErrors]
      .filter(([message]) => !filesOpen || message !== outline.error?.message)
      .map(([, alert]) => alert),
  );
  const usableAnywhere = $derived(topics.some((t) => t.question_count > t.changed_question_count));
</script>

<svelte:head>
  <title>{outline.data?.title || params.subject} · Groundly</title>
</svelte:head>

<svelte:window onfocus={refresh} />

<main class="mx-auto flex max-w-6xl flex-col gap-6 p-4 md:p-8">
  <header class="flex items-center justify-between gap-3">
    <nav aria-label="Breadcrumb">
      <a href="/" class="flex items-center gap-2 text-sm text-muted-foreground hover:text-foreground">
        <img src="/groundly-mark-light.svg" alt="" class="size-6 dark:hidden" />
        <img src="/groundly-mark-dark.svg" alt="" class="hidden size-6 dark:block" />
        <span>Groundly</span>
      </a>
    </nav>
    <div class="flex items-center gap-2">
      {#if usableAnywhere}
        <Button href={`/s/${encodeURIComponent(params.subject)}/test?n=10`} size="sm">
          Test the whole course
        </Button>
      {/if}
      <Button
        id="files-button"
        variant="outline"
        size="sm"
        aria-expanded={filesOpen}
        onclick={() => setFiles(!filesOpen)}
      >
        Files
      </Button>
    </div>
  </header>

  <div class="flex flex-col gap-1 [overflow-wrap:anywhere]">
    <h1 class="text-xl font-semibold">{outline.data?.title || params.subject}</h1>
    {#if outline.data?.title}
      <p class="font-mono text-xs text-muted-foreground">{params.subject}</p>
    {/if}
  </div>

  <div class="flex items-start gap-4 lg:gap-6">
    <FilesDrawer
      outline={outline.data}
      error={outline.error?.message}
      retry={drawerRetry}
      wide={wide.current}
      open={filesOpen}
      onclose={() => setFiles(false)}
      onretry={refresh}
      returnFocus={() => document.getElementById("files-button")?.focus()}
    />
    <div class="flex min-w-0 flex-1 flex-nowrap items-start gap-4 lg:gap-6">
      <div class="flex min-w-0 flex-1 flex-col gap-3">
        {#if alerts.length > 0}
          <div class="flex flex-col items-start gap-2">
            {#each alerts as alert (alert.text)}
              <p class="text-destructive" role="alert">{alert.text}</p>
            {/each}
            {#if alerts.some((alert) => alert.retry)}
              <Button variant="outline" size="sm" onclick={refresh}>Try again</Button>
            {/if}
          </div>
        {/if}
        {#key params.subject}
          <RunButton
            subject={params.subject}
            {opened}
            flow="map"
            offer={indexed && !tree.isError && tree.data !== undefined && topics.length === 0}
            label="Create topic map"
            sentence={`map my ${params.subject} course`}
          />
        {/key}
        {#each strips as strip (`${params.subject}/${strip.id}`)}
          <div
            tabindex="-1"
            data-run-host
            role="status"
            aria-live="polite"
            aria-label={`Question run for ${params.subject}`}
            class="rounded-md text-sm [overflow-wrap:anywhere] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-foreground"
          >
            <RunStrip subject={params.subject} run={strip.run} title={titleOf(strip.id)} />
          </div>
        {/each}
        {#if tree.isPending}
          <p class="text-muted-foreground">Loading…</p>
        {:else if tree.data && topics.length === 0 && !indexed}
          <div class="flex flex-col gap-2 rounded-xl border border-border bg-card p-6 text-sm [overflow-wrap:anywhere]">
            <p>
              No map yet. Tell your agent:
              <code class="font-mono">map my {params.subject} course</code>
            </p>
            <p class="text-muted-foreground">
              This needs the Groundly skill. Install it with
              <code class="font-mono text-foreground">groundly skill install</code>
            </p>
          </div>
        {:else if tree.data && topics.length > 0}
          <TopicMap {topics} {selectedId} progress={mastery} onselect={select} />
        {/if}
        <PastTests subject={params.subject} attempts={pastAttempts} />
      </div>
      <TopicPanel
        subject={params.subject}
        {opened}
        topic={selected}
        progress={selected ? mastery.get(selected.id) : undefined}
        wide={panelBeside}
        onclose={close}
        returnFocus={focusTopic}
      />
    </div>
  </div>
</main>
