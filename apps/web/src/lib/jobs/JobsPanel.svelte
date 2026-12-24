<script lang="ts">
  import { createQuery, useQueryClient } from "@tanstack/svelte-query";
  import { api, UNREACHABLE } from "#lib/api/client.js";
  import { message } from "#lib/api/errors.js";
  import { Button } from "#lib/components/ui/button/index.js";
  import { runWords } from "#lib/events/stream.js";
  import { countWords, FINISHED, jobQuery, jobsQuery } from "#lib/jobs/queries.js";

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
  let refused = $state<{ id: number; action: "cancel" | "retry"; text: string } | null>(null);

  // No polling: the event stream says when to read again.
  const jobs = createQuery(() => jobsQuery());
  const job = createQuery(() => ({ ...jobQuery(expanded ?? 0), enabled: expanded !== null }));

  // A refused Stop or Cancel goes once its job has finished. A retry is of a finished job.
  const actionError = $derived(
    refused &&
      !(
        refused.action === "cancel" &&
        jobs.data?.jobs.some((j) => j.id === refused?.id && FINISHED.has(j.state))
      )
      ? refused.text
      : null,
  );

  async function act(id: number, action: "cancel" | "retry") {
    refused = null;
    const path = action === "cancel" ? "/api/jobs/{job_id}/cancel" : "/api/jobs/{job_id}/retry";
    try {
      const { error } = await api.POST(path, { params: { path: { job_id: id } }, body: {} });
      if (error) refused = { id, action, text: message(error, `could not ${action} job ${id}`) };
    } catch {
      refused = { id, action, text: UNREACHABLE };
    }
    await client.invalidateQueries({ queryKey: ["jobs"] });
  }
</script>

<section class="flex flex-col gap-2" aria-label="Jobs">
  {#if actionError}<p class="text-sm text-destructive" role="alert">{actionError}</p>{/if}
  <!-- A failed read stands above what was read last, which stays. -->
  {#if jobs.isError}<p class="text-destructive" role="alert">{jobs.error.message}</p>{/if}
  {#if jobs.data}
    <ul class="flex flex-col gap-2">
      {#each jobs.data.jobs as j (j.id)}
        <li class="rounded-md border bg-card p-3 text-sm">
          <div class="flex flex-wrap items-center gap-2">
            <button
              type="button"
              class="flex-1 text-left"
              aria-expanded={expanded === j.id}
              onclick={() => (expanded = expanded === j.id ? null : j.id)}
            >
              <span class="font-medium">{j.subject}</span>
              <span class="text-muted-foreground"> · #{j.id} · {j.state}</span>
              {#if j.kind === "import"}<span class="text-xs text-muted-foreground"> · Import</span>{/if}
              {#if j.run}
                <span class="text-xs text-muted-foreground">
                  · {FLOWS[j.run.flow]}{j.run.topic_id === null ? "" : ` · topic ${j.run.topic_id}`}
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
            {#if job.isError}
              <p class="text-xs text-destructive" role="alert">{job.error.message}</p>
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
