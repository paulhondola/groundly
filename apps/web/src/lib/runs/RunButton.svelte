<script lang="ts">
  import { createMutation, createQuery, useQueryClient } from "@tanstack/svelte-query";
  import { tick } from "svelte";
  import { api, UNREACHABLE } from "#lib/api/client.js";
  import { message } from "#lib/api/errors.js";
  import { Button } from "#lib/components/ui/button/index.js";
  import { runWords } from "#lib/events/stream.js";
  import { countWords, FINISHED, jobQuery, jobsQuery } from "#lib/jobs/queries.js";
  import { agentsQuery, startRun } from "#lib/runs/queries.js";
  import { enteredAt } from "#lib/runs/visit.svelte.js";

  interface Props {
    subject: string;
    flow: "map" | "write" | "grade";
    topicId?: number;
    /** Whether this place offers a new run now. A run already under way shows either way. */
    offer: boolean;
    label: string;
    /** What to tell the agent where no run can start; with none, nothing is shown there. */
    sentence?: string;
  }

  let { subject, flow, topicId, offer, label, sentence }: Props = $props();

  const NAMES = { map: "Topic map", write: "Question", grade: "Grading" };

  const client = useQueryClient();
  const jobs = createQuery(() => jobsQuery());
  // The newest run of this chore: a live one, or one that ended on this visit.
  const run = $derived.by(() => {
    const found = jobs.data?.jobs.find(
      (j) =>
        j.subject === subject && j.run?.flow === flow && j.run.topic_id === (topicId ?? null),
    );
    if (!found || !FINISHED.has(found.state)) return found;
    return Date.parse(found.finished_at ?? "") >= enteredAt() ? found : undefined;
  });
  const live = $derived(!!run && !FINISHED.has(run.state));
  const detail = createQuery(() => ({ ...jobQuery(run?.id ?? 0), enabled: !!run }));
  const step = $derived(detail.data?.run?.steps.at(-1));
  const summary = $derived(detail.data?.run?.summary);
  const counts = $derived(run?.run ? countWords(run.run) : null);

  // Nothing is offered before the jobs are read: a run may already be doing this.
  const offering = $derived(offer && !live && !jobs.isPending);
  const agents = createQuery(() => ({ ...agentsQuery(), enabled: offering }));
  const agent = $derived(agents.data?.agents[0]);
  const available = $derived(!agents.isError && !!agents.data?.agents.some((a) => a.available));
  const cause = $derived(
    agents.isError ? agents.error.message : (agent?.cause ?? "No agent is available"),
  );

  // A failed start or stop belongs to the state it was asked in, and goes when the run moves on.
  const stamp = $derived(`${run?.id}:${live}`);
  let failed = $state<{ text: string; stamp: string } | null>(null);

  const start = createMutation(() => startRun(client, subject, { flow, topic_id: topicId ?? null }));

  let starting = false;
  async function begin() {
    if (starting) return;
    starting = true;
    failed = null;
    try {
      await start.mutateAsync();
    } catch (error) {
      await tick();
      failed = { text: (error as Error).message, stamp };
    }
    starting = false;
  }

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

  // Starting, stopping and ending each take a button away: its focus stays on this place.
  let host = $state<HTMLElement>();
  $effect.pre(() => {
    void [run?.id, run?.state, available, offer];
    if (!host?.contains(document.activeElement)) return;
    void tick().then(() => {
      if (document.activeElement === document.body) host?.focus();
    });
  });
</script>

{#if offer || run || failed?.stamp === stamp}
  <div
    bind:this={host}
    tabindex="-1"
    class="flex flex-col items-start rounded-md text-sm [overflow-wrap:anywhere] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-foreground"
  >
    <div class="self-stretch" role="status" aria-live="polite" aria-label={`${NAMES[flow]} run for ${subject}`}>
      {#if run}
        <div class="mt-2 flex flex-col gap-1 rounded-md bg-muted px-3 py-2">
          {#if live}
            <p class="font-medium">
              {run.state === "queued" ? "Waiting" : run.state === "running" ? "Working" : "Stopping"}
            </p>
            {#if run.state === "running" && step}
              <p class="text-muted-foreground">{runWords(step.tool, step.state)}</p>
            {/if}
            {#if jobs.isError}<p class="text-destructive">{jobs.error.message}</p>{/if}
          {:else}
            <p class={["font-medium", run.state === "failed" && "text-destructive"]}>
              {run.state === "succeeded"
                ? "Done"
                : run.state === "cancelled"
                  ? "Stopped"
                  : run.state === "interrupted"
                    ? "Groundly stopped before this finished."
                    : run.error}
            </p>
            {#if counts}<p>{counts}</p>{/if}
            {#if summary}<p class="whitespace-pre-wrap text-muted-foreground">{summary}</p>{/if}
          {/if}
        </div>
      {/if}
    </div>
    <div class="mt-2 flex flex-col items-start gap-2 empty:hidden">
      {#if run && (run.state === "queued" || run.state === "running")}
        {@const word = run.state === "queued" ? "Remove" : "Stop"}
        <Button variant="outline" size="sm" aria-label={`${word} run for ${subject}`} onclick={() => stop(run.id)}>
          {word}
        </Button>
      {/if}
      {#if offering && (agents.data || agents.isError)}
        {#if available}
          <Button
            variant="outline"
            size="sm"
            aria-label={`${label} for ${subject}`}
            aria-disabled={start.isPending}
            onclick={begin}
          >
            {label}
          </Button>
        {:else if sentence}
          <p>
            {flow === "map" ? "No map yet. " : ""}Tell your agent: <code class="font-mono">{sentence}</code>
          </p>
          {#if flow === "map"}
            <p class="text-muted-foreground">
              This needs the Groundly skill. Install it with
              <code class="font-mono text-foreground">groundly skill install</code>
            </p>
          {/if}
          <p class="text-muted-foreground">
            {cause}
            {#if !agents.isError && agent?.install_command}
              <code class="block font-mono text-foreground">{agent.install_command}</code>
            {/if}
          </p>
        {/if}
      {/if}
      {#if failed && failed.stamp === stamp}
        <p class="text-destructive" role="alert">{failed.text}</p>
      {/if}
    </div>
  </div>
{/if}
