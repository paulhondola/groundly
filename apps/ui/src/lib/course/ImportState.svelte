<script lang="ts">
  import { useQueryClient } from "@tanstack/svelte-query";
  import { tick } from "svelte";
  import { api, UNREACHABLE } from "#lib/api/client.js";
  import { message } from "#lib/api/errors.js";
  import { Button } from "#lib/components/ui/button/index.js";
  import { importLine } from "#lib/courses/line.js";
  import { endedBadly, type JobInfo } from "#lib/jobs/queries.js";

  /** An import into a course that doesn't exist, where the course's page will be. */
  let { job }: { job: JobInfo } = $props();

  const client = useQueryClient();
  const line = $derived(importLine(job));
  const failed = $derived(endedBadly(job));
  const action = $derived(
    failed
      ? "Retry"
      : line.job?.state === "queued"
        ? "Cancel"
        : line.job?.state === "running"
          ? "Stop"
          : null,
  );

  let refusal = $state<{ id: number; retry: boolean; text: string } | null>(null);
  // A refused Stop or Cancel says nothing once its job has ended.
  const refused = $derived(
    refusal && refusal.id === job.id && (refusal.retry || line.job) ? refusal.text : null,
  );

  // Stopping and ending take the button away: its focus stays where it was.
  let root = $state<HTMLElement>();
  $effect.pre(() => {
    void action;
    if (!root?.querySelector("button")?.matches(":focus")) return;
    void tick().then(() => {
      if (document.activeElement === document.body) root?.focus();
    });
  });

  async function act() {
    const { id } = job;
    const retry = failed;
    refusal = null;
    let text: string | null = null;
    try {
      const path = retry ? "/api/jobs/{job_id}/retry" : "/api/jobs/{job_id}/cancel";
      const { error } = await api.POST(path, { params: { path: { job_id: id } }, body: {} });
      if (error) text = message(error, `could not ${retry ? "retry" : "stop"} job ${id}`);
    } catch {
      text = UNREACHABLE;
    }
    await client.invalidateQueries({ queryKey: ["jobs"], exact: true });
    if (text) refusal = { id, retry, text };
  }
</script>

<div
  bind:this={root}
  tabindex="-1"
  class="flex flex-col items-start gap-2 rounded-md [overflow-wrap:anywhere] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring"
>
  {#if failed}
    <h2 class="font-semibold">{line.text}</h2>
    <p class="text-destructive">
      {job.error ?? job.reason ?? "Groundly stopped before this finished."}
    </p>
    <p>There is no course named {job.subject} now. Retry imports the bundle under that name.</p>
  {:else}
    <p class="tabular-nums">{line.text}</p>
  {/if}
  <!-- One button for Retry, Cancel and Stop, so the focus stays when one becomes another. -->
  {#if action}
    <Button variant="outline" size="sm" onclick={act}>{action}</Button>
  {/if}
  {#if refused}
    <p class="text-destructive" role="alert">{refused}</p>
  {/if}
</div>
