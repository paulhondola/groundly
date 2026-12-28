<script lang="ts">
  import { createQuery, useQueryClient } from "@tanstack/svelte-query";
  import TimeTree from "#lib/activity/TimeTree.svelte";
  import { duration, when } from "#lib/activity/words.js";
  import { api, UNREACHABLE } from "#lib/api/client.js";
  import { message } from "#lib/api/errors.js";
  import { Button } from "#lib/components/ui/button/index.js";
  import { runWords } from "#lib/events/stream.js";
  import { agentWords, countWords, FINISHED, type JobInfo, jobQuery, jobsQuery } from "#lib/jobs/queries.js";
  import { said, statusSeen } from "#lib/status/queries.js";

  const CANCELLABLE = new Set(["queued", "running"]);
  const RETRYABLE = new Set(["failed", "interrupted", "cancelled"]);
  const FLOWS = { map: "Topic map", write: "Writing questions", grade: "Grading answers" };
  // The job's error says the agent left its rules; this says which one.
  const BROKEN = {
    held: "",
    foreign_tool: "the agent used a tool outside the run's list",
    outside_scope: "the agent reached outside the run's subject or tools",
  };

  const client = useQueryClient();
  // ponytail: one job expanded at a time, so one detail query; per-row queries if several are wanted.
  let expanded = $state<number | null>(null);
  // Whether the open job shows where its time went: nothing of it is read before.
  let timed = $state(false);
  // What was refused, at the job it was asked of.
  let refused = $state<Record<number, { action: "cancel" | "retry"; text: string }>>({});

  // No polling: the event stream says when to read again.
  const jobs = createQuery(() => jobsQuery());
  const job = createQuery(() => ({ ...jobQuery(expanded ?? 0), enabled: expanded !== null }));
  const status = createQuery(() => statusSeen());
  const listSaid = $derived(said(jobs, status.data));
  // Opening was a press: a job never read says why also without Core.
  const jobSaid = $derived.by(() => {
    const shown = said(job, status.data);
    return job.data ? shown : job.error?.message;
  });

  /** When it started and how long it took. Core notes an interrupted job's end only at its next
   * start, so that one has no time to tell. */
  function times({ state, started_at, finished_at }: JobInfo): string {
    if (!started_at) return "";
    const started = ` · ${when(started_at)}`;
    if (!finished_at || state === "interrupted") return started;
    return `${started} · ${duration(Date.parse(finished_at) - Date.parse(started_at))}`;
  }

  async function act(id: number, action: "cancel" | "retry") {
    delete refused[id];
    const path = action === "cancel" ? "/api/jobs/{job_id}/cancel" : "/api/jobs/{job_id}/retry";
    try {
      const { error } = await api.POST(path, { params: { path: { job_id: id } }, body: {} });
      if (error) refused[id] = { action, text: message(error, `could not ${action} job ${id}`) };
    } catch {
      refused[id] = { action, text: UNREACHABLE };
    }
    await client.invalidateQueries({ queryKey: ["jobs"] });
  }
</script>

<!-- Names, paths and causes can be long without a space: they wrap anywhere, and a phone's page
     doesn't scroll sideways. -->
<section class="flex flex-col gap-2 [overflow-wrap:anywhere]" aria-label="Jobs">
  <!-- A failed read stands above what was read last, which stays. -->
  {#if listSaid}<p class="text-destructive" role="alert">{listSaid}</p>{/if}
  {#if jobs.data}
    <ul class="flex flex-col gap-2">
      {#each jobs.data.jobs as j (j.id)}
        {@const refusal = refused[j.id]}
        <li class="rounded-md border bg-card p-3 text-sm">
          <div class="flex flex-wrap items-center gap-2">
            <button
              type="button"
              class="flex-1 text-left"
              aria-expanded={expanded === j.id}
              onclick={() => {
                expanded = expanded === j.id ? null : j.id;
                timed = false;
              }}
            >
              <span class="font-medium">{j.subject}</span>
              {#if j.kind === "index" && j.index && j.index !== "default"}<span class="text-xs text-muted-foreground"> · {j.index}</span>{/if}
              <span class="text-muted-foreground"> · #{j.id} · {j.state}{times(j)}</span>
              {#if j.kind === "import"}<span class="text-xs text-muted-foreground"> · Import</span>{/if}
              {#if j.run}
                <span class="text-xs text-muted-foreground">
                  · {FLOWS[j.run.flow]}{j.run.topic_id === null ? "" : ` · topic ${j.run.topic_id}`} · {agentWords(j.run)}
                </span>
              {/if}
              {#if j.sources}<span class="text-xs text-muted-foreground"> · {j.sources.join(", ")}</span>{/if}
            </button>
            {#if CANCELLABLE.has(j.state)}
              <Button size="sm" variant="outline" onclick={() => act(j.id, "cancel")}>
                {j.kind !== "run" ? "Cancel" : j.state === "queued" ? "Remove" : "Stop"}
              </Button>
            {:else if j.kind !== "run" && RETRYABLE.has(j.state)}
              <Button size="sm" variant="outline" onclick={() => act(j.id, "retry")}>Retry</Button>
            {/if}
          </div>
          <!-- A refused Stop or Cancel goes once its job has finished. A retry is of a finished job. -->
          {#if refusal && !(refusal.action === "cancel" && FINISHED.has(j.state))}
            <p class="text-xs text-destructive" role="alert">{refusal.text}</p>
          {/if}
          {#if j.reason}<p class="text-xs text-muted-foreground">{j.reason}</p>{/if}
          {#if j.error}<p class="text-xs text-destructive">{j.error}</p>{/if}
          {#if j.run}
            {@const counts = countWords(j.run, j.state)}
            {#if counts}<p class="text-xs text-muted-foreground">{counts}</p>{/if}
            {#if j.run.isolation && BROKEN[j.run.isolation]}
              <p class="text-xs text-destructive">{BROKEN[j.run.isolation]}</p>
            {/if}
          {/if}
          {#if expanded === j.id}
            <Button
              class="mt-2"
              size="sm"
              variant="outline"
              aria-expanded={timed}
              onclick={() => (timed = !timed)}
            >
              Where time went
            </Button>
            {#if timed}
              <div class="mt-2 flex flex-col gap-2 text-xs">
                {#if FINISHED.has(j.state)}
                  <TimeTree
                    of={{ job: j.id }}
                    ended={j.started_at && j.finished_at ? Date.parse(j.finished_at) : null}
                  />
                {:else}
                  <p class="text-muted-foreground">Shown once the job has ended.</p>
                {/if}
              </div>
            {/if}
            {#if jobSaid}
              <p class="text-xs text-destructive" role="alert">{jobSaid}</p>
            {/if}
            {#if job.data?.run}
              {@const step = FINISHED.has(job.data.state) ? undefined : job.data.run.steps.at(-1)}
              {#if step}<p class="mt-2 text-xs">{runWords(step.tool, step.state)}</p>{/if}
              {#if job.data.run.summary}
                <p class="mt-2 text-xs text-muted-foreground">Your agent wrote:</p>
                <p class="text-xs whitespace-pre-wrap [overflow-wrap:anywhere]">{job.data.run.summary}</p>
              {:else if FINISHED.has(job.data.state)}
                <p class="mt-2 text-xs text-muted-foreground">No summary is kept for this run.</p>
              {/if}
            {:else if job.data}
              <ol class="mt-2 flex flex-col gap-1 font-mono text-xs">
                {#each job.data.items as item, i (i)}
                  <li>
                    <span class={item.status === "failed" ? "text-destructive" : ""}>{item.status}</span>
                    {item.source}/{item.relative_path}
                    {#if item.status === "indexed"}<span class="text-muted-foreground"> · {item.chunks} chunks</span>{/if}
                    {#if item.error}<span class="block text-destructive">{item.error}</span>{/if}
                  </li>
                {:else}
                  <li class="text-muted-foreground">No files yet.</li>
                {/each}
              </ol>
            {/if}
          {/if}
        </li>
      {:else}
        <li class="text-sm text-muted-foreground">No jobs.</li>
      {/each}
    </ul>
  {/if}
</section>
