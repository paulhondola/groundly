<script lang="ts">
  import { createQuery } from "@tanstack/svelte-query";
  import { callTimesQuery, jobTimesQuery, LATE, type TimeStep } from "#lib/activity/queries.js";
  import { duration } from "#lib/activity/words.js";
  import { type Failed, said, statusSeen } from "#lib/status/queries.js";

  /** `ended` is when the call or job ended, in milliseconds since 1970. */
  let { of, ended }: { of: { call: string } | { job: number }; ended: number | null } = $props();

  const SERVICES = new Map([
    ["groundly-server", "Core"],
    ["groundly-rag", "Reading and search"],
    ["groundly-bridge", "Agent bridge"],
    ["groundly-sandbox", "Agent sandbox"],
  ]);

  const times = createQuery(() =>
    "call" in of ? callTimesQuery(of.call, ended ?? 0) : jobTimesQuery(of.job, ended),
  );
  const root = $derived(times.data?.trace);
  // Before the first answer, and while the last steps may still be on their way.
  const waiting = $derived.by(() => {
    const { data, dataUpdatedAt } = times;
    return !data || (!data.gone && ended !== null && dataUpdatedAt < ended + LATE);
  });

  // A query that never read anything drops its error while it reads again; the failure stays.
  let failure = $state.raw<Failed | null>(null);
  $effect(() => {
    const { isError, isSuccess, error, errorUpdatedAt } = times;
    if (isError) failure = { error, errorUpdatedAt };
    else if (isSuccess) failure = null;
  });
  const status = createQuery(() => statusSeen());
  // Opening was a press: until a tree or "no times" was read, the message stays also without Core.
  const message = $derived(
    failure && (root || !waiting ? said(failure, status.data) : failure.error?.message),
  );
</script>

<!-- One row, and under it its steps. The service is named where it changes. Every level ends at
     the same right edge, so the bars share one scale. -->
{#snippet row(step: TimeStep, above: string | null, whole: number)}
  <li class="flex flex-col gap-2">
    <div class="flex flex-wrap items-baseline gap-x-2" data-step>
      <span class="min-w-0 [overflow-wrap:anywhere]">{step.name}</span>
      {#if step.count > 1}<span class="tabular-nums">×{step.count}</span>{/if}
      {#if step.service !== above}
        <span class="min-w-0 text-muted-foreground [overflow-wrap:anywhere]">
          {SERVICES.get(step.service) ?? step.service}
        </span>
      {/if}
      {#if step.failed}<span class="text-destructive">{step.failed} failed</span>{/if}
      <span class="ml-auto flex items-center gap-2 self-center">
        <span class="block h-1.5 w-12 rounded-full bg-muted sm:w-32" aria-hidden="true">
          <span
            class="block h-full min-w-px rounded-full bg-muted-foreground"
            style:width="{whole ? (step.ms / whole) * 100 : 0}%"
            data-bar
          ></span>
        </span>
        <span class="min-w-20 text-right text-muted-foreground tabular-nums">
          {duration(step.ms)}
        </span>
      </span>
    </div>
    {#if step.steps.length}
      <ul class="flex flex-col gap-2 border-l pl-2 sm:pl-4">
        {#each step.steps as child, i (i)}
          {@render row(child, step.service, whole)}
        {/each}
      </ul>
    {/if}
  </li>
{/snippet}

{#if message}<p class="text-destructive [overflow-wrap:anywhere]" role="alert">{message}</p>{/if}
{#if root}
  <ul aria-label="Where the time went">
    {@render row(root, null, root.ms)}
  </ul>
{:else if !message}
  <p class="text-muted-foreground">{waiting ? "Loading…" : "No times are kept for this one."}</p>
{/if}
