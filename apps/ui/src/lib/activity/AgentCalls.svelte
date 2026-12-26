<script lang="ts">
  import CircleAlert from "@lucide/svelte/icons/circle-alert";
  import { createQuery } from "@tanstack/svelte-query";
  import { activityQuery } from "#lib/activity/queries.js";
  import TimeTree from "#lib/activity/TimeTree.svelte";
  import { ago, type AgentCall, callWords, duration, when } from "#lib/activity/words.js";
  import { Button } from "#lib/components/ui/button/index.js";
  import { down, type Failed, said, statusSeen } from "#lib/status/queries.js";

  const NEWEST = 10;

  const status = createQuery(() => statusSeen());
  const activity = createQuery(() => activityQuery(down(status.data)));
  let all = $state(false);
  const calls = $derived(activity.data?.calls ?? []);
  // One call is open at a time. It is kept, so its row stays when newer calls push it out.
  let opened = $state.raw<AgentCall | null>(null);
  const listed = $derived.by(() => {
    const shown = all ? calls : calls.slice(0, NEWEST);
    const kept = opened;
    return kept && !shown.some((call) => call.id === kept.id) ? [...shown, kept] : shown;
  });

  // A query that never read anything drops its error while it reads again; the failure stays.
  let failure = $state.raw<Failed | null>(null);
  $effect(() => {
    const { isError, isSuccess, error, errorUpdatedAt } = activity;
    if (isError) failure = { error, errorUpdatedAt };
    else if (isSuccess) failure = null;
  });
  const message = $derived(failure && said(failure, status.data));

  const named = (agent: string | null) => agent ?? "An agent without a name";
</script>

<section class="flex flex-col gap-3 text-sm" aria-label="Agents">
  {#if message}<p class="text-destructive [overflow-wrap:anywhere]" role="alert">{message}</p>{/if}
  {#if activity.data}
    {#if activity.data.agents.length === 0 && listed.length === 0}
      <p class="text-muted-foreground">
        No agent has called Groundly in the last 7 days. An agent appears here after its first call.
      </p>
    {:else}
      <ul class="flex flex-col gap-1" aria-label="Agents seen">
        {#each activity.data.agents as agent (agent.name)}
          <li class="flex flex-wrap items-baseline gap-x-3">
            <span class="min-w-0 font-medium [overflow-wrap:anywhere] sm:min-w-44">{named(agent.name)}</span>
            <span class="text-muted-foreground" data-when>
              last call {ago(agent.last_call, activity.dataUpdatedAt)}
            </span>
          </li>
        {/each}
      </ul>
      <!-- One set of columns for every row. On a phone the words take a line of their own. -->
      <ul
        class="grid grid-cols-[auto_minmax(0,1fr)_auto] gap-x-3 divide-y rounded-md border bg-card sm:grid-cols-[auto_fit-content(11rem)_minmax(0,1fr)_auto]"
        aria-label="Calls"
      >
        {#each listed as call (call.id)}
          {@const failed = call.error !== null}
          {@const open = opened?.id === call.id}
          <li class="col-span-full grid grid-cols-subgrid">
            <button
              type="button"
              class="col-span-full grid cursor-pointer grid-cols-subgrid items-start gap-y-1 p-3 text-left hover:bg-muted"
              aria-expanded={open}
              onclick={() => (opened = open ? null : call)}
            >
              <span class="text-muted-foreground tabular-nums" data-when>
                {when(call.started_at, new Date(activity.dataUpdatedAt))}
              </span>
              <span class="text-muted-foreground [overflow-wrap:anywhere]">{named(call.agent)}</span>
              <span
                class={[
                  "order-last col-span-full flex items-start gap-1.5 sm:order-none sm:col-span-1",
                  failed && "text-destructive",
                ]}
                data-words
              >
                {#if failed}<CircleAlert aria-hidden="true" class="mt-0.5 size-4 shrink-0" />{/if}
                <span class="min-w-0 [overflow-wrap:anywhere]">{callWords(call)}</span>
              </span>
              <span class="justify-self-end text-muted-foreground tabular-nums" data-duration>
                {duration(call.ms)}
              </span>
            </button>
            {#if open}
              <div class="col-span-full flex min-w-0 flex-col gap-2 p-3">
                <TimeTree of={{ call: call.id }} ended={Date.parse(call.started_at) + call.ms} />
              </div>
            {/if}
          </li>
        {/each}
      </ul>
      {#if calls.length > NEWEST}
        <Button class="self-start" size="sm" variant="outline" aria-expanded={all} onclick={() => (all = !all)}>
          {all ? `Show the newest ${NEWEST}` : `Show all ${calls.length}`}
        </Button>
      {/if}
    {/if}
  {/if}
</section>
