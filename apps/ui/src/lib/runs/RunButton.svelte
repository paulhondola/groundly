<script lang="ts">
  import { createMutation, createQuery, useQueryClient } from "@tanstack/svelte-query";
  import { tick } from "svelte";
  import { errorCode } from "#lib/api/errors.js";
  import { Button } from "#lib/components/ui/button/index.js";
  import { jobsOf } from "#lib/courses/line.js";
  import { FINISHED, jobsQuery } from "#lib/jobs/queries.js";
  import AgentPicker from "#lib/runs/AgentPicker.svelte";
  import {
    type Choice,
    chosen,
    forgetLost,
    lose,
    lostChoice,
    wordsOf,
  } from "#lib/runs/choice.svelte.js";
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
    /** What the student can tell their own agent where no run can start, shown above the cause. */
    sentence?: string;
    /** The time kept before this opening, on the course page; absent elsewhere. */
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
  // The chosen one, even when it can't run; with none chosen, the first that can.
  const agent = $derived.by(() => {
    const listed = agents.data?.agents;
    return (
      listed?.find((a) => a.id === chosen().agent) ??
      listed?.find((a) => a.available) ??
      listed?.[0]
    );
  });
  const available = $derived(!without && !!agent?.available);
  // A read that failed is being made again: its place, and the picker in it, stay.
  const retrying = $derived.by(() => {
    const { isFetching, errorUpdatedAt } = agents;
    return isFetching && errorUpdatedAt > 0;
  });
  const cause = $derived(unread ?? agent?.cause ?? (retrying ? "" : "No agent is available"));
  const reread = async () => (await agents.refetch()).data?.agents;
  // Whether the place for a new run, with its picker, shows.
  const choosing = $derived(
    offering && ((!!agents.data && !without) || unread !== null || retrying),
  );

  // A failed start belongs to the state it was asked in, and goes when the run moves on.
  const stamp = $derived(`${run?.id}:${live}`);
  // A refusal also goes once the student chooses something else.
  let failed = $state.raw<{ text: string; stamp: string; choice: Choice } | null>(null);
  const refusal = $derived(
    failed && failed.stamp === stamp && failed.choice === chosen() ? failed.text : null,
  );
  // The agent a click has been waiting on for a while: its limit is read before the run is queued.
  let checking = $state<string | null>(null);

  const start = createMutation(() => startRun(client, subject));

  let starting = false;
  async function begin() {
    if (starting || !agent) return;
    starting = true;
    failed = null;
    forgetLost();
    const sent = chosen();
    const label = agent.label;
    // Not at once, so that a quick start doesn't flash it.
    const slow = setTimeout(() => (checking = label), 1000);
    try {
      await start.mutateAsync({
        flow,
        topic_id: topicId ?? null,
        agent: agent.id,
        model: sent.model?.id ?? null,
        effort: sent.effort?.id ?? null,
      });
    } catch (error) {
      await tick();
      let named = false;
      if (errorCode(error) === "choice_not_offered") {
        // A choice made while the click waited is not the one that was refused.
        if (chosen() === sent && (sent.model || sent.effort)) lose(wordsOf(label, sent));
        named = lostChoice() !== null;
        void client.invalidateQueries({ queryKey: ["agent-options"] });
      }
      // Against the choice as it is now: one made during the wait must not hide the answer.
      if (!named) failed = { text: (error as Error).message, stamp, choice: chosen() };
    } finally {
      clearTimeout(slow);
      checking = null;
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

{#if offer || run || refusal !== null}
  <div
    bind:this={host}
    tabindex="-1"
    data-run-host
    class="flex flex-col items-start rounded-md text-sm [overflow-wrap:anywhere] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-foreground"
  >
    <div class="self-stretch has-[*]:mb-2" role="status" aria-live="polite" aria-label={`${NAMES[flow]} run for ${subject}`}>
      {#if run}<RunStrip {subject} {run} />{/if}
      {#if checking}<p class="text-muted-foreground not-first:mt-2">Checking {checking}'s limit…</p>{/if}
    </div>
    <div class="flex flex-col items-start gap-2">
      {#if choosing}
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
        {:else}
          {#if sentence}
            <p>
              {flow === "map" ? "No map yet. " : ""}Tell your agent: <code class="font-mono">{sentence}</code>
            </p>
            {#if flow === "map"}
              <p class="text-muted-foreground">
                This needs the Groundly skill. Install it with
                <code class="font-mono text-foreground">groundly skill install</code>
              </p>
            {/if}
          {/if}
          <p class="text-muted-foreground">
            {cause}
            {#if unread === null && agent?.install_command}
              <code class="block font-mono text-foreground">{agent.install_command}</code>
            {/if}
          </p>
        {/if}
      {/if}
      {#if choosing && lostChoice() !== null}
        <p class="text-destructive" role="alert">
          {lostChoice()} is no longer offered. The agent's default is chosen.
        </p>
      {/if}
      {#if refusal !== null}
        <p class="text-destructive" role="alert">{refusal}</p>
      {/if}
      <!-- Last, so that what a click answers is not pushed below the open panel. -->
      {#if choosing}
        <AgentPicker agents={agents.data?.agents} {agent} {reread} />
      {/if}
    </div>
  </div>
{/if}
