<script lang="ts">
  import { createMutation, createQuery, useQueryClient } from "@tanstack/svelte-query";
  import { tick } from "svelte";
  import { Button } from "#lib/components/ui/button/index.js";
  import { jobsOf } from "#lib/courses/line.js";
  import { FINISHED, jobsQuery } from "#lib/jobs/queries.js";
  import { agentsQuery, startRun } from "#lib/runs/queries.js";
  import RunStrip from "#lib/runs/RunStrip.svelte";
  import { stripOf } from "#lib/runs/visit.svelte.js";
  import { lost, said, statusSeen } from "#lib/status/queries.js";
  import { subjectsQuery } from "#lib/subjects/queries.js";

  interface Props {
    subject: string;
    flow: "map" | "write" | "grade";
    topicId?: number;
    /** Whether this place offers a new run now. A run already under way shows either way. */
    offer: boolean;
    label: string;
    /** What to tell the agent where no run can start; with none, nothing is shown there. */
    sentence?: string;
    /** What `openCourse` returned on the course page; absent elsewhere. */
    opened?: string | null;
  }

  let { subject, flow, topicId, offer, label, sentence, opened }: Props = $props();

  const NAMES = { map: "Topic map", write: "Question", grade: "Grading" };
  // What a run of each chore sends to the agent besides course text.
  const SENDS = { map: "", write: " and your progress", grade: " and your answers" };
  const usesId = $props.id();

  const client = useQueryClient();
  const jobs = createQuery(() => jobsQuery());
  const subjects = createQuery(() => subjectsQuery());
  const run = $derived(
    stripOf(
      jobsOf(subject, subjects.data, jobs.data?.jobs ?? []).filter(
        (j) => j.run?.flow === flow && j.run.topic_id === (topicId ?? null),
      ),
      opened,
    ),
  );
  const live = $derived(!!run && !FINISHED.has(run.state));

  // Nothing is offered before the jobs are read: a run may already be doing this.
  const offering = $derived(offer && !live && !jobs.isPending);
  const agents = createQuery(() => ({ ...agentsQuery(), enabled: offering }));
  const status = createQuery(() => statusSeen());
  // Groundly being gone takes neither the button nor the reason away; any other failure does.
  const without = $derived(lost(agents, status.data));
  const unread = $derived(said(agents, status.data));
  // The one Core would start; with none available, the first says why.
  const agent = $derived(agents.data?.agents.find((a) => a.available) ?? agents.data?.agents[0]);
  const available = $derived(!without && !!agents.data?.agents.some((a) => a.available));
  const cause = $derived(unread ?? agent?.cause ?? "No agent is available");

  // A failed start belongs to the state it was asked in, and goes when the run moves on.
  const stamp = $derived(`${run?.id}:${live}`);
  let failed = $state<{ text: string; stamp: string } | null>(null);

  const start = createMutation(() =>
    startRun(client, subject, { flow, topic_id: topicId ?? null, agent: "claude" }),
  );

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
    data-run-host
    class="flex flex-col items-start rounded-md text-sm [overflow-wrap:anywhere] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-foreground"
  >
    <div class="self-stretch has-[*]:mb-2" role="status" aria-live="polite" aria-label={`${NAMES[flow]} run for ${subject}`}>
      {#if run}<RunStrip {subject} {run} />{/if}
    </div>
    <div class="flex flex-col items-start gap-2">
      {#if offering && ((agents.data && !without) || unread !== null)}
        {#if available}
          <Button
            variant="outline"
            size="sm"
            aria-label={`${label} for ${subject}`}
            aria-describedby={usesId}
            aria-disabled={start.isPending}
            onclick={begin}
          >
            {label}
          </Button>
          <p id={usesId} class="text-muted-foreground">
            This uses your {agent?.label} account and sends course text{SENDS[flow]} to {agent?.label}.
          </p>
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
            {#if unread === null && agent?.install_command}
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
