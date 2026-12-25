<script lang="ts">
  import { createQuery, useQueryClient } from "@tanstack/svelte-query";
  import { untrack } from "svelte";
  import { api, UNREACHABLE } from "#lib/api/client.js";
  import { message } from "#lib/api/errors.js";
  import type { components } from "#lib/api/schema.js";
  import { Button } from "#lib/components/ui/button/index.js";
  import { Input } from "#lib/components/ui/input/index.js";
  import type { FailedFile } from "#lib/course/failed.js";
  import { leftOut } from "#lib/course/waiting.js";
  import { endedReading, jobWords } from "#lib/courses/line.js";
  import { FINISHED, type JobInfo } from "#lib/jobs/queries.js";
  import { isPdf, materialHref } from "#lib/subjects/material.js";
  import { searchQuery } from "#lib/subjects/queries.js";
  import SourceTree from "#lib/subjects/SourceTree.svelte";

  type Schemas = components["schemas"];

  interface Props {
    subject: string;
    course: Schemas["SubjectInfo"] | undefined;
    /** The course's jobs. */
    jobs: JobInfo[];
    /** Whether the job list and the course list were each read, so `jobs` is whole. */
    ready: boolean;
    failed: FailedFile[];
    outline: Schemas["SubjectOutline"] | undefined;
    outlinePending: boolean;
  }

  let { subject, course, jobs, ready, failed, outline, outlinePending }: Props = $props();

  const client = useQueryClient();
  const ended = $derived(endedReading(course, jobs));
  const unfinished = $derived(
    jobs.filter((j) => j.kind === "index" && !FINISHED.has(j.state)).toSorted((a, b) => a.id - b.id),
  );
  // The working or stopping reading, or else the one that starts first.
  const reading = $derived(unfinished.find((j) => j.state !== "queued") ?? unfinished[0]);
  const copied = $derived(
    (course?.sources ?? []).filter((s) => s.mode === "copied").map((s) => s.name),
  );

  let query = $state("");
  let asked = $state<string | null>(null);
  const results = createQuery(() => searchQuery(subject, asked));

  // When the course's latest reading or import finished, as the list had it.
  const finished = $derived(
    ready
      ? (jobs
          .filter((j) => j.kind !== "run" && FINISHED.has(j.state))
          .flatMap((j) => j.finished_at ?? [])
          .sort()
          .at(-1) ?? "")
      : undefined,
  );
  // The same when the search was last asked; undefined while nobody could tell.
  let since: string | undefined;
  $effect(() => {
    const latest = finished;
    untrack(() => {
      if (asked === null || latest === undefined) return;
      if (since !== undefined && latest > since) void again();
      if (since === undefined || latest > since) since = latest;
    });
  });

  // A request still under way may predate the change, so it isn't reused.
  async function again() {
    await client.cancelQueries({ queryKey: searchQuery(subject, asked).queryKey, exact: true });
    await results.refetch();
  }

  function search(event: SubmitEvent) {
    event.preventDefault();
    const next = query.trim();
    if (!next) return;
    since = finished;
    // The same search again is asked afresh: availability may have changed since.
    if (asked === next) void again();
    else asked = next;
  }

  // A refusal is kept with the job it was about, and goes once that job has finished.
  let retryRefused = $state<{ id: number; text: string } | null>(null);
  let stopRefused = $state<{ id: number; text: string } | null>(null);
  let readRefused = $state<string | null>(null);

  /** Core's refusal, or null once it took the request. The job list is read again either way. */
  async function act(
    request: () => Promise<{ error?: unknown }>,
    fallback: string,
  ): Promise<string | null> {
    let text: string | null = null;
    try {
      const { error } = await request();
      if (error) text = message(error, fallback);
    } catch {
      text = UNREACHABLE;
    }
    await client.invalidateQueries({ queryKey: ["jobs"] });
    return text;
  }

  async function read() {
    readRefused = null;
    readRefused = await act(
      () => api.POST("/api/subjects/{subject}/index", { params: { path: { subject } }, body: {} }),
      `could not read ${subject} again`,
    );
  }

  async function stop(id: number) {
    stopRefused = null;
    const text = await act(
      () => api.POST("/api/jobs/{job_id}/cancel", { params: { path: { job_id: id } }, body: {} }),
      `could not stop job ${id}`,
    );
    if (text) stopRefused = { id, text };
  }

  async function retry(id: number) {
    retryRefused = null;
    const text = await act(
      () => api.POST("/api/jobs/{job_id}/retry", { params: { path: { job_id: id } }, body: {} }),
      `could not retry job ${id}`,
    );
    if (text) retryRefused = { id, text };
  }
</script>

{#if ended}
  <section aria-label={ended.text} class="flex flex-col items-start gap-2 rounded-xl border border-destructive bg-card p-4 text-sm [overflow-wrap:anywhere]">
    <h2 class="font-semibold">{ended.text}</h2>
    <p class="text-destructive">
      {ended.job.error ?? ended.job.reason ?? "Groundly stopped before this finished."}
    </p>
    {#if ended.text === "Import stopped early"}
      <p>The course is as it was before.</p>
    {/if}
    {#if ended.job.kind === "index"}
      <Button variant="outline" size="sm" onclick={() => retry(ended.job.id)}>Retry</Button>
      {#if retryRefused?.id === ended.job.id}
        <p class="text-destructive" role="alert">{retryRefused.text}</p>
      {/if}
    {/if}
  </section>
{/if}

<form class="flex flex-wrap gap-2" onsubmit={search}>
  <Input class="min-w-0 flex-1" placeholder="search the course" aria-label="Search in this course" bind:value={query} />
  <Button type="submit">Search</Button>
</form>
{#if results.isError}
  <p class="text-destructive" role="alert">{results.error.message}</p>
{:else if results.isFetching}
  <p class="text-muted-foreground">Searching…</p>
{:else if results.data}
  {@const note = leftOut(results.data.waiting, results.data.failed)}
  {#if note}
    <p class="text-sm">{note} Their text is not in these results. Read the folder again to include them.</p>
  {/if}
  <ol class="flex flex-col gap-3">
    {#each results.data.hits as hit, i (i)}
      <li class="rounded-md border bg-card p-4 [overflow-wrap:anywhere]">
        <div class="font-mono text-xs text-muted-foreground">
          {#if isPdf(hit.relative_path)}
            <a
              href={materialHref(results.data.subject, hit.source, hit.relative_path, hit.page ?? null)}
              target="_blank"
              rel="noopener noreferrer"
              data-sveltekit-reload
              class="underline underline-offset-4 hover:text-foreground"
            >{hit.uri}</a>
          {:else}
            {hit.uri}
          {/if}
          {#if !hit.available}<span class="ml-2 rounded border border-destructive px-1 text-destructive">unavailable</span>{/if}
        </div>
        {#if hit.heading_path}<div class="mt-1 text-sm font-medium">{hit.heading_path}</div>{/if}
        <p class="mt-2 text-sm whitespace-pre-wrap">{hit.text}</p>
      </li>
    {:else}
      <li class="text-sm text-muted-foreground">No hits.</li>
    {/each}
  </ol>
{/if}

{#if failed.length > 0}
  <section aria-labelledby="unread" class="flex flex-col gap-2 text-sm">
    <h2 id="unread" class="font-semibold">Files that couldn't be read</h2>
    <ul class="flex flex-col divide-y divide-border rounded-xl border border-border bg-card [overflow-wrap:anywhere]" role="list">
      {#each failed as file (`${file.source}\0${file.path}`)}
        <li class="flex flex-col gap-1 px-4 py-3">
          <span class="font-mono text-xs">{file.source}/{file.path}</span>
          <span class="text-destructive">{file.error ?? "No cause was recorded"}</span>
        </li>
      {/each}
    </ul>
  </section>
{/if}

<div class="flex flex-col items-start gap-2 text-sm [overflow-wrap:anywhere]">
  <div class="flex flex-wrap items-center gap-x-4 gap-y-2">
    <Button variant="outline" size="sm" onclick={read}>Read the folder again</Button>
    {#if reading}
      <span>{jobWords(reading)}</span>
      {#if reading.state !== "cancelling"}
        <Button variant="outline" size="sm" onclick={() => stop(reading.id)}>
          {reading.state === "queued" ? "Cancel" : "Stop"}
        </Button>
      {/if}
    {/if}
  </div>
  {#if readRefused}<p class="text-destructive" role="alert">{readRefused}</p>{/if}
  {#if stopRefused && unfinished.some((j) => j.id === stopRefused?.id)}
    <p class="text-destructive" role="alert">{stopRefused.text}</p>
  {/if}
</div>

<section aria-label="Files" class="flex flex-col gap-2 [overflow-wrap:anywhere]">
  <h2 class="text-sm font-semibold">
    Files{#if course}&nbsp;· {course.materials} {course.materials === 1 ? "material" : "materials"}{/if}
  </h2>
  {#if course?.waiting}
    <p class="text-sm text-muted-foreground">{course.waiting} waiting to be indexed</p>
  {/if}
  {#if outline}
    <SourceTree subject={outline.subject} sources={outline.sources} {copied} />
  {:else if outlinePending}
    <p class="text-sm text-muted-foreground">Loading…</p>
  {/if}
</section>
