<script lang="ts">
  import ChevronDown from "@lucide/svelte/icons/chevron-down";
  import { createQuery, useQueryClient } from "@tanstack/svelte-query";
  import { on } from "svelte/events";
  import type { components } from "#lib/api/schema.js";
  import { Button } from "#lib/components/ui/button/index.js";
  import AgentLimit from "#lib/runs/AgentLimit.svelte";
  import { choose, chosen, lose, wordsOf, type Pick } from "#lib/runs/choice.svelte.js";
  import { optionsQuery, refreshOptions, rereadUsage } from "#lib/runs/queries.js";

  type Agent = components["schemas"]["AgentInfo"];

  interface Props {
    /** Absent while they are unread, or when they can't be read. */
    agents: Agent[] | undefined;
    /** The chosen one. */
    agent: Agent | undefined;
    /** Reads the agents again. */
    reread: () => Promise<Agent[] | undefined>;
  }

  let { agents, agent, reread }: Props = $props();

  const id = $props.id();
  const client = useQueryClient();
  let open = $state(false);
  const query = createQuery(() => optionsQuery(agent?.id ?? "", open && !!agent?.available));
  const list = $derived(agent?.available ? (query.data?.options ?? null) : null);
  const cause = $derived(agent?.available ? query.data?.cause : null);

  const choice = $derived(chosen());
  const model = $derived(choice.model);
  const effort = $derived(choice.effort);
  const summary = $derived(
    agent && [agent.label, model?.label ?? "Default", effort?.label].filter(Boolean).join(" · "),
  );

  const effortsOf = (of: Pick | null) =>
    (of ? list?.models.find((m) => m.id === of.id)?.efforts : list?.efforts) ?? [];
  // With no list, the selects hold the default and what is chosen.
  const models = $derived<Pick[]>(list?.models ?? (model ? [model] : []));
  const efforts = $derived<Pick[]>(list ? effortsOf(model) : effort ? [effort] : []);

  // What is chosen but no longer offered is dropped as soon as a list shows it.
  $effect(() => {
    const now = chosen();
    if (agents && now.agent && !agents.some((a) => a.id === now.agent))
      lose(wordsOf(now.agent, now), null);
  });
  $effect(() => {
    const { isFetching } = query;
    if (!list || isFetching || !agent) return;
    const now = chosen();
    const lacks = (offered: Pick[], pick: Pick | null) =>
      !!pick && !offered.some((o) => o.id === pick.id);
    if (lacks(list.models, now.model) || lacks(effortsOf(now.model), now.effort))
      return lose(wordsOf(agent.label, now));
    // An id can be an alias: the name kept beside it follows what the agent calls it now.
    const named = (offered: Pick[], pick: Pick | null): Pick | null => {
      const label = offered.find((o) => o.id === pick?.id)?.label;
      return pick && label && label !== pick.label ? { id: pick.id, label } : pick;
    };
    const model = named(list.models, now.model);
    const effort = named(effortsOf(now.model), now.effort);
    if (model !== now.model || effort !== now.effort) choose({ ...now, model, effort });
  });

  function pickModel(value: string) {
    const found = list?.models.find((m) => m.id === value);
    const next = found ? { id: found.id, label: found.label } : null;
    const kept = effortsOf(next).find((e) => e.id === effort?.id) ?? null;
    choose({ agent: agent?.id ?? null, model: next, effort: kept });
  }

  function pickEffort(value: string) {
    const found = efforts.find((e) => e.id === value);
    const next = found ? { id: found.id, label: found.label } : null;
    choose({ agent: agent?.id ?? null, model, effort: next });
  }

  let refreshing = $state(false);
  const status = $derived(
    refreshing
      ? agent?.available
        ? `Reading what ${agent.label} offers…`
        : "Refreshing agents…"
      : agent?.available && !list && !cause
        ? `Reading what ${agent.label} offers…`
        : null,
  );
  async function refresh() {
    if (refreshing) return;
    refreshing = true;
    try {
      const now = (await reread())?.find((a) => a.id === agent?.id);
      if (now?.available) {
        await refreshOptions(client, now.id);
        rereadUsage(client);
      }
    } finally {
      refreshing = false;
    }
  }

  // A native listener: it runs before a panel or a sheet around the picker hears the key.
  let trigger = $state<HTMLElement | null>(null);
  const escapes = (node: HTMLElement) =>
    on(node, "keydown", (event) => {
      if (event.key !== "Escape" || !open) return;
      event.preventDefault();
      event.stopPropagation();
      open = false;
      trigger?.focus();
    });

  const SELECT =
    "h-9 w-full min-w-0 rounded-md border border-input bg-card px-2 text-sm focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-foreground";
</script>

<div class="flex max-w-full flex-col items-start gap-2 self-stretch" {@attach escapes}>
  <Button
    bind:ref={trigger}
    variant="ghost"
    size="sm"
    class="-ml-2.5 h-auto min-h-8 max-w-full shrink py-1 text-left whitespace-normal"
    aria-label={summary ? `Agent: ${summary}` : "Agent"}
    aria-expanded={open}
    aria-controls={open ? id : undefined}
    onclick={() => (open = !open)}
  >
    <span class="min-w-0">{summary ?? "Agent"}</span>
    <ChevronDown aria-hidden="true" class={open ? "rotate-180" : ""} />
  </Button>
  {#if open}
    <div
      {id}
      role="group"
      aria-label="Agent, model and effort"
      class="flex w-full max-w-sm min-w-0 flex-col items-start gap-3 rounded-lg border border-border bg-card p-3"
    >
      {#if agents}
        <fieldset class="min-w-0 self-stretch">
          <legend class="font-medium">Agent</legend>
          {#each agents as a (a.id)}
            <label class="flex min-h-9 items-center gap-2">
              <input
                type="radio"
                name={`${id}-agent`}
                class="size-4 shrink-0 accent-primary"
                checked={a.id === agent?.id}
                disabled={!a.available}
                aria-describedby={a.available ? undefined : `${id}-${a.id}`}
                onchange={() => choose({ agent: a.id, model: null, effort: null })}
              />
              <span class="min-w-0">{a.label}</span>
            </label>
            {#if !a.available}
              <p id={`${id}-${a.id}`} class="pl-6 text-muted-foreground">
                {a.cause}
                {#if a.install_command}
                  <code class="block font-mono text-foreground">{a.install_command}</code>
                {/if}
              </p>
            {/if}
          {/each}
        </fieldset>
      {/if}
      {#if agent?.available}
        <label class="flex min-w-0 flex-col gap-1 self-stretch">
          <span class="font-medium">Model</span>
          <select
            class={SELECT}
            value={model?.id ?? ""}
            onchange={(event) => pickModel(event.currentTarget.value)}
          >
            <option value="">Agent's default</option>
            {#each models as m (m.id)}
              <option value={m.id}>{m.label}</option>
            {/each}
          </select>
        </label>
        {#if !list || efforts.length > 0}
          <label class="flex min-w-0 flex-col gap-1 self-stretch">
            <span class="font-medium">Effort</span>
            <select
              class={SELECT}
              value={effort?.id ?? ""}
              onchange={(event) => pickEffort(event.currentTarget.value)}
            >
              <option value="">Agent's default</option>
              {#each efforts as e (e.id)}
                <option value={e.id}>{e.label}</option>
              {/each}
            </select>
          </label>
        {/if}
        <!-- The models are read first: both start the agent. -->
        {#key agent.id}
          <AgentLimit {agent} ready={!!query.data && !query.isFetching && !refreshing} />
        {/key}
        {#if cause}
          <p class="text-muted-foreground">{cause}</p>
          <p class="text-muted-foreground">Agent's default still works.</p>
        {/if}
      {/if}
      <div class="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-2 self-stretch">
        <Button variant="outline" size="sm" aria-disabled={refreshing} onclick={refresh}>
          Refresh
        </Button>
        {#if status}
          <p class="min-w-0 text-muted-foreground" role="status">{status}</p>
        {/if}
      </div>
    </div>
  {/if}
</div>
