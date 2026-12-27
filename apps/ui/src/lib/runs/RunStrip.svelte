<script lang="ts">
  import { createQuery, useQueryClient } from "@tanstack/svelte-query";
  import { tick } from "svelte";
  import { api, UNREACHABLE } from "#lib/api/client.js";
  import { message } from "#lib/api/errors.js";
  import { Button } from "#lib/components/ui/button/index.js";
  import { runWords } from "#lib/events/stream.js";
  import {
    agentWords,
    countWords,
    FINISHED,
    type JobInfo,
    jobQuery,
    jobsQuery,
    storedNothing,
  } from "#lib/jobs/queries.js";
  import { said, statusSeen } from "#lib/status/queries.js";

  interface Props {
    subject: string;
    run: JobInfo;
    /** The topic's name, on a strip that stands away from its topic. */
    title?: string;
  }

  let { subject, run, title }: Props = $props();

  const client = useQueryClient();
  const jobs = createQuery(() => jobsQuery());
  const detail = createQuery(() => jobQuery(run.id));
  const status = createQuery(() => statusSeen());
  const jobsSaid = $derived(said(jobs, status.data));
  const live = $derived(!FINISHED.has(run.state));
  const step = $derived(detail.data?.run?.steps.at(-1));
  const summary = $derived(detail.data?.run?.summary);
  const empty = $derived(storedNothing(run));
  const counts = $derived(run.run ? countWords(run.run, run.state) : null);
  const who = $derived(run.run ? agentWords(run.run) : null);

  // A refused stop belongs to the state it was asked in, and goes when the run moves on.
  const stamp = $derived(`${run.id}:${live}`);
  let failed = $state<{ text: string; stamp: string } | null>(null);

  async function stop(id: number) {
    failed = null;
    let text: string | null = null;
    try {
      const { error } = await api.POST("/api/jobs/{job_id}/cancel", {
        params: { path: { job_id: id } },
        body: {},
      });
      if (error) text = message(error, `could not stop job ${id}`);
    } catch {
      text = UNREACHABLE;
    }
    await client.invalidateQueries({ queryKey: ["jobs"] });
    if (text) failed = { text, stamp };
  }

  // Stopping and ending take the button away: its focus stays on the place around the strip.
  let root = $state<HTMLElement>();
  $effect.pre(() => {
    void [run.id, run.state];
    if (!root?.contains(document.activeElement)) return;
    const host = root.closest<HTMLElement>("[data-run-host]");
    void tick().then(() => {
      if (document.activeElement === document.body) host?.focus();
    });
  });
</script>

<div bind:this={root} class="flex flex-col items-start gap-2">
  <div class="flex flex-col gap-1 self-stretch rounded-md bg-muted px-3 py-2">
    {#if title}<p class="font-semibold">{title}</p>{/if}
    {#if live}
      <p class="font-medium">
        {run.state === "queued" ? "Waiting" : run.state === "running" ? "Working" : "Stopping"}
      </p>
      {#if who}<p class="text-muted-foreground">{who}</p>{/if}
      {#if run.state === "running" && step}
        <p class="text-muted-foreground">{runWords(step.tool, step.state)}</p>
      {/if}
      {#if counts}<p>{counts}</p>{/if}
      {#if jobsSaid}<p class="text-destructive">{jobsSaid}</p>{/if}
    {:else}
      <p class={["font-medium", (run.state === "failed" || empty) && "text-destructive"]}>
        {empty
          ? "Finished, but stored nothing"
          : run.state === "succeeded"
            ? "Done"
            : run.state === "cancelled"
              ? "Stopped"
              : run.state === "interrupted"
                ? "Groundly stopped before this finished."
                : run.error}
      </p>
      {#if who}<p class="text-muted-foreground">{who}</p>{/if}
      {#if counts}<p>{counts}</p>{/if}
      {#if summary}
        <div class="text-muted-foreground">
          <p>Your agent wrote:</p>
          <p class="whitespace-pre-wrap">{summary}</p>
        </div>
      {/if}
    {/if}
  </div>
  {#if run.state === "queued" || run.state === "running"}
    {@const word = run.state === "queued" ? "Remove" : "Stop"}
    <Button variant="outline" size="sm" aria-label={`${word} run for ${subject}`} onclick={() => stop(run.id)}>
      {word}
    </Button>
  {/if}
  {#if failed && failed.stamp === stamp}
    <p class="text-destructive" role="alert">{failed.text}</p>
  {/if}
</div>
