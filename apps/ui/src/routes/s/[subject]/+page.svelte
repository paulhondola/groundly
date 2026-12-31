<script lang="ts">
  import { createQueries, createQuery, useQueryClient } from "@tanstack/svelte-query";
  import CircleAlert from "@lucide/svelte/icons/circle-alert";
  import { untrack } from "svelte";
  import { page } from "$app/state";
  import { Button } from "#lib/components/ui/button/index.js";
  import { unreached } from "#lib/api/client.js";
  import { candidates, failedFiles } from "#lib/course/failed.js";
  import ImportState from "#lib/course/ImportState.svelte";
  import MapTab from "#lib/course/MapTab.svelte";
  import MaterialTab from "#lib/course/MaterialTab.svelte";
  import PracticeTab from "#lib/course/PracticeTab.svelte";
  import ShareDialog from "#lib/course/ShareDialog.svelte";
  import { endedReading, importOf, jobsOf } from "#lib/courses/line.js";
  import { markSeen, openCourse } from "#lib/courses/seen.svelte.js";
  import { endedBadly, type JobInfo, jobQuery, jobsQuery } from "#lib/jobs/queries.js";
  import { progressQuery, attemptsQuery, treeQuery } from "#lib/practice/queries.js";
  import { stripOf } from "#lib/runs/visit.svelte.js";
  import { down, type Failed, lost, said, statusSeen } from "#lib/status/queries.js";
  import { write } from "#lib/storage.js";
  import { indexesQuery, outlineQuery, subjectsQuery } from "#lib/subjects/queries.js";
  import type { PageProps } from "./$types.js";

  let { params }: PageProps = $props();

  const TABS = [
    { id: "map", name: "Map", query: "" },
    { id: "practice", name: "Practice", query: "?tab=practice" },
    { id: "material", name: "Material", query: "?tab=material" },
  ] as const;
  const tab = $derived(TABS.find((t) => t.id === page.url.searchParams.get("tab"))?.id ?? "map");

  const client = useQueryClient();
  const outline = createQuery(() => outlineQuery(params.subject));
  const indexes = createQuery(() => indexesQuery(params.subject));
  const tree = createQuery(() => treeQuery(params.subject));
  const progress = createQuery(() => progressQuery(params.subject));
  const attempts = createQuery(() => attemptsQuery(params.subject));
  const subjects = createQuery(() => subjectsQuery());
  const status = createQuery(() => statusSeen());

  const activeIndex = $derived(indexes.data?.items.find((i) => i.active)?.name);
  let knownIndex: { subject: string; index: string } | undefined;
  async function rereadCourse() {
    const courseName = params.subject.toLowerCase();
    const filters = {
      predicate: ({ queryKey: [kind, key] }: { queryKey: readonly unknown[] }) =>
        kind === "subjects" ||
        (kind !== "search" &&
          kind !== "indexes" &&
          kind !== "jobs" &&
          typeof key === "string" &&
          key.toLowerCase() === courseName),
    };
    await client.cancelQueries(filters);
    await client.invalidateQueries(filters);
  }
  $effect(() => {
    const currentSubject = params.subject;
    const now = activeIndex;
    if (now === undefined) return;
    // The first name read for this course isn't a change.
    if (knownIndex?.subject === currentSubject && knownIndex.index !== now) {
      untrack(() => void rereadCourse());
    }
    knownIndex = { subject: currentSubject, index: now };
  });

  const course = $derived(subjects.data?.subjects.find((s) => s.name === params.subject));
  const broken = $derived(subjects.data?.broken.find((s) => s.name === params.subject));
  // A list read before this page was opened may predate the course.
  const gone = $derived(!!subjects.data && subjects.isFetchedAfterMount && !course && !broken);

  // `/` comes back here. A mistyped address doesn't replace the course opened last.
  $effect(() => {
    if (course) write("groundly:last", course.name);
  });

  const jobs = createQuery(() => jobsQuery());
  const courseJobs = $derived(jobsOf(params.subject, subjects.data, jobs.data?.jobs ?? []));
  const incoming = $derived(
    importOf(params.subject, subjects.data, jobs.data?.jobs ?? [], subjects.dataUpdatedAt),
  );
  // Its row in the sidebar goes once its end was on screen.
  $effect(() => {
    const job = incoming;
    if (job?.finished_at) untrack(() => markSeen(job.subject, job.finished_at!));
  });
  // The time kept before this opening. It changes only with the course, not as jobs are marked.
  const name = $derived(params.subject);
  const opened = $derived.by(() => {
    const shown = name;
    return untrack(() => openCourse(shown));
  });
  $effect(() => {
    void opened; // read before anything is marked
    const shown = name;
    const latest = courseJobs
      .flatMap((j) => j.finished_at ?? [])
      .sort()
      .at(-1);
    if (latest) untrack(() => markSeen(shown, latest));
  });

  // One strip for each chore and topic.
  const strips = $derived.by(() => {
    const chores = new Map<string, JobInfo[]>();
    for (const job of courseJobs) {
      if (!job.run) continue;
      const chore = `${job.run.flow}/${job.run.topic_id}`;
      chores.set(chore, [...(chores.get(chore) ?? []), job]);
    }
    return [...chores.values()].flatMap((runs) => stripOf(runs, opened) ?? []);
  });

  // Read here and not on Material: the number on its tab needs them on every tab.
  const readings = $derived([
    ...new Set(
      (outline.data?.sources ?? []).flatMap((s) => candidates(s.name, courseJobs).map((j) => j.id)),
    ),
  ]);
  const details = createQueries(() => ({ queries: readings.map((id) => jobQuery(id)) }));
  const failed = $derived(
    outline.data
      ? failedFiles(
          outline.data,
          courseJobs,
          new Map(details.flatMap((d) => (d.data ? [[d.data.id, d.data] as const] : []))),
        )
      : [],
  );

  // The panel goes beside the map when the content, not the window, has room for both.
  let width = $state(0);
  let selectedId = $state<number | null>(null);

  const topics = $derived(tree.data?.topics);
  const usableAnywhere = $derived(
    !!topics?.some((t) => t.question_count > t.changed_question_count),
  );

  // TanStack Query refetches when the tab is shown again, not when a visible window gets focus,
  // which is how a student comes back from the agent beside it. A search is never repeated.
  function refresh() {
    void outline.refetch();
    void indexes.refetch();
    void tree.refetch();
    void progress.refetch();
    void attempts.refetch();
  }

  function again() {
    refresh();
    void subjects.refetch();
    void jobs.refetch();
    for (const detail of details) void detail.refetch();
  }

  // Mastery by topic id, for the map and the panel. What was read stays while Core is gone.
  const mastery = $derived(
    new Map(
      (progress.isError && !unreached(progress.error) ? [] : (progress.data?.topics ?? []))
        .flatMap((t) => [t, ...t.subtopics])
        .map((t) => [t.id, t]),
    ),
  );

  const attemptsNotFound = $derived(
    attempts.data && "notFound" in attempts.data ? attempts.data.notFound : null,
  );
  const pastAttempts = $derived(
    attempts.data && !("notFound" in attempts.data) ? attempts.data.attempts : undefined,
  );
  const waiting = $derived(
    progress.data?.awaiting_review ??
      (pastAttempts ?? []).reduce((sum, a) => sum + a.score.awaiting, 0),
  );

  const badly = $derived({
    map: strips.some((j) => j.run?.flow !== "grade" && endedBadly(j)),
    practice: strips.some((j) => j.run?.flow === "grade" && endedBadly(j)),
    material: endedReading(course, courseJobs) !== null,
  });
  const counts = $derived({
    map: null,
    practice: waiting ? [waiting, waiting === 1 ? "answer not graded" : "answers not graded"] : null,
    material: failed.length
      ? [failed.length, failed.length === 1 ? "file couldn't be read" : "files couldn't be read"]
      : null,
  });

  // The open tab's failures. Reads that fail with the same text show it once.
  const alerts = $derived.by(() => {
    const of = (read: Failed) => said(read, status.data);
    const reads: Record<typeof tab, [string | null, string?][]> = {
      map: [[of(tree)], [of(progress)], [of(subjects)]],
      practice: [[of(attempts) ?? attemptsNotFound], [of(progress)]],
      material: [
        [of(jobs)],
        [of(subjects)],
        ...details.map((d): [string | null] => [of(d)]),
        [of(outline), "Files: "],
        [of(indexes), "Indexes: "],
      ],
    };
    const shown = new Map<string, string>();
    for (const [message, prefix = ""] of reads[tab]) {
      if (message && !shown.has(message)) shown.set(message, prefix + message);
    }
    return [...shown.values()];
  });
</script>

<svelte:head>
  <title>{outline.data?.title || params.subject} · Groundly</title>
</svelte:head>

<svelte:window onfocus={refresh} />

<main class="mx-auto flex max-w-6xl flex-col gap-6 p-4 md:p-8">
  <a href="/" class="self-start text-sm text-muted-foreground underline underline-offset-4 hover:text-foreground md:hidden">
    Courses
  </a>
  <header class="flex flex-wrap items-start justify-between gap-3">
    <div class="flex min-w-0 flex-col gap-1 [overflow-wrap:anywhere]">
      <h1 class="text-xl font-semibold">{outline.data?.title || params.subject}</h1>
      {#if outline.data?.title}
        <p class="font-mono text-xs text-muted-foreground">{params.subject}</p>
      {/if}
    </div>
    {#if !broken && !gone}
      <div class="flex flex-wrap gap-2">
        {#if course}
          <!-- One for each course: another course's bundle is never this one's download. -->
          {#key params.subject}
            <ShareDialog subject={params.subject} title={outline.data?.title} />
          {/key}
        {/if}
        {#if usableAnywhere}
          <Button href={`/s/${encodeURIComponent(params.subject)}/test?n=10`} size="sm">
            Test the whole course
          </Button>
        {/if}
      </div>
    {/if}
  </header>

  {#if broken}
    <p class="text-destructive [overflow-wrap:anywhere]">{broken.error}</p>
  {:else if gone}
    {#if incoming}
      {#key params.subject}
        <ImportState job={incoming} />
      {/key}
    {:else if jobs.data === undefined && !jobs.isError}
      <p class="text-muted-foreground">Loading…</p>
    {:else}
      <p class="[overflow-wrap:anywhere]">There is no course named {params.subject}</p>
    {/if}
  {:else}
    <nav aria-label="Course" class="flex gap-5 border-b border-border text-sm">
      {#each TABS as t (t.id)}
        {@const count = counts[t.id]}
        <a
          href={`/s/${encodeURIComponent(params.subject)}${t.query}`}
          aria-current={tab === t.id ? "page" : undefined}
          data-sveltekit-reset="false"
          class="-mb-px flex items-center gap-1.5 border-b-2 border-transparent py-2 text-muted-foreground hover:text-foreground focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-foreground aria-[current=page]:border-foreground aria-[current=page]:font-semibold aria-[current=page]:text-foreground"
        >
          <span>{t.name}</span>
          {#if count}
            <span class="rounded-full border border-edge px-1.5 text-xs font-normal tabular-nums">
              {count[0]}<span class="sr-only">{count[1]}</span>
            </span>
          {/if}
          {#if badly[t.id]}
            <CircleAlert aria-hidden="true" class="size-4 text-destructive" />
            <span class="sr-only">ended badly</span>
          {/if}
        </a>
      {/each}
    </nav>

    <div class="flex flex-col gap-4" bind:clientWidth={width}>
      {#if alerts.length > 0}
        {#each alerts as alert (alert)}
          <div class="flex flex-col items-start gap-2">
            <p class="text-destructive" role="alert">{alert}</p>
            <Button variant="outline" size="sm" onclick={again}>Try again</Button>
          </div>
        {/each}
      {/if}
      {#if tab === "practice"}
        <PracticeTab subject={params.subject} {opened} {waiting} attempts={pastAttempts} />
      {:else if tab === "material"}
        <MaterialTab
          subject={params.subject}
          {course}
          jobs={courseJobs}
          ready={jobs.data !== undefined && subjects.data !== undefined}
          {failed}
          outline={outline.data}
          outlinePending={outline.isPending && !down(status.data)}
          indexes={indexes.data?.items}
        />
      {:else}
        <MapTab
          subject={params.subject}
          {opened}
          {topics}
          pending={tree.isPending && !down(status.data)}
          mapFailed={lost(tree, status.data)}
          indexed={course?.indexed}
          listFailed={lost(subjects, status.data)}
          unindexed={course?.waiting ?? 0}
          {strips}
          {mastery}
          bind:selectedId
          beside={width >= 760}
        />
      {/if}
    </div>
  {/if}
</main>
