<script lang="ts">
  import { createQuery } from "@tanstack/svelte-query";
  import { when } from "#lib/activity/words.js";
  import type { components } from "#lib/api/schema.js";
  import { usageQuery } from "#lib/runs/queries.js";

  interface Props {
    agent: components["schemas"]["AgentInfo"];
    /** Whether the limit can be read now. What was read before shows meanwhile. */
    ready: boolean;
  }

  let { agent, ready }: Props = $props();

  const id = $props.id();
  const query = createQuery(() => usageQuery(agent.id, ready));

  // An answer can take long: after this, the wait is said to have failed until one arrives.
  const PATIENCE = 10_000;
  let late = $state(false);
  const awaiting = $derived(!query.data);
  $effect(() => {
    if (!awaiting) return;
    const timer = setTimeout(() => (late = true), PATIENCE);
    return () => clearTimeout(timer);
  });

  // Paid pools aren't shown, and a meter without a share says nothing.
  const pools = $derived(
    (query.data?.pools ?? [])
      .filter((pool) => !pool.paid)
      .map((pool) => {
        const of = pool.models === null ? "" : `${pool.label} · `;
        const meters = pool.meters.flatMap(({ label, used, resets_at }) => {
          if (used === null) return [];
          // Rounded down, so that only a full meter says 100%.
          const share = Math.floor(used);
          const resets = resets_at ? ` · resets ${when(resets_at)}` : "";
          return [{ share, words: `${of}${label}: ${share}% used${resets}` }];
        });
        const spent = pool.state === "exhausted" && !meters.some((m) => m.share >= 100);
        return { reached: spent ? `${of}Limit reached` : null, meters };
      })
      .filter((pool) => pool.reached || pool.meters.length > 0),
  );
</script>

<div role="group" aria-labelledby={id} class="flex min-w-0 flex-col gap-2 self-stretch wrap-anywhere">
  <span {id} class="font-medium">Limit</span>
  {#each pools as pool, p (p)}
    {#if pool.reached}
      <p class="text-destructive">{pool.reached}</p>
    {/if}
    {#each pool.meters as meter, m (m)}
      <div class="flex flex-col gap-1">
        <p>{meter.words}</p>
        <div aria-hidden="true" class="h-1.5 overflow-hidden rounded-full bg-muted">
          <div
            class={["h-full", meter.share >= 100 ? "bg-destructive" : "bg-primary"]}
            style:width={`${meter.share}%`}
          ></div>
        </div>
      </div>
    {/each}
  {:else}
    {#if !query.data && !late}
      <p class="text-muted-foreground">Reading {agent.label}'s limit…</p>
    {:else}
      <p class="text-muted-foreground">{agent.label}'s limit can't be read</p>
      {#if query.data?.update_command}
        <p class="text-muted-foreground">
          Update its adapter to see it:
          <code class="block font-mono text-foreground">{query.data.update_command}</code>
        </p>
      {/if}
    {/if}
  {/each}
</div>
