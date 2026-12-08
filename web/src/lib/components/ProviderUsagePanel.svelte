<script lang="ts">
  import RefreshCw from "@lucide/svelte/icons/refresh-cw";
  import type { ProviderInfo, UsageWindow } from "../api/client";
  import {
    activeExhaustedPool,
    formatResetTime,
    poolForModel,
  } from "../run-selection.svelte";

  interface Props {
    provider: ProviderInfo;
    selectedModelId: string | null;
    refreshing: boolean;
    onrefresh: () => void;
  }

  let { provider, selectedModelId, refreshing, onrefresh }: Props = $props();

  const usage = $derived(provider.usage ?? null);
  const pools = $derived(usage?.pools ?? []);
  const matchedPool = $derived(poolForModel(provider, selectedModelId));
  const blockedPool = $derived(activeExhaustedPool(provider, selectedModelId));
  const hasAlternatePool = $derived(
    pools.length > 1 && pools.some((pool) => !pool.exhausted),
  );
  const blockedReset = $derived.by(() => {
    if (blockedPool) return formatResetTime(blockedPool);
    if (usage?.exhausted) return formatResetTime(usage);
    return null;
  });

  function barColor(percent: number): string {
    if (percent >= 95) return "bg-destructive";
    if (percent >= 75) return "bg-amber-500";
    return "bg-foreground/70";
  }

  function windowsOf(pool: (typeof pools)[number]): { label: string; win: UsageWindow }[] {
    const rows: { label: string; win: UsageWindow }[] = [];
    if (pool.five_hour) rows.push({ label: "5h", win: pool.five_hour });
    if (pool.weekly) rows.push({ label: "Weekly", win: pool.weekly });
    return rows;
  }
</script>

<div class="mt-1.5 rounded-[10px] border border-border bg-well/60 px-2.5 py-2 text-xs">
  <div class="flex items-center justify-between gap-2">
    <span class="font-medium text-muted-foreground">Usage</span>
    <button
      type="button"
      class="inline-flex h-6 w-6 cursor-pointer items-center justify-center rounded-md text-muted-foreground hover:bg-card hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none disabled:cursor-not-allowed disabled:opacity-50"
      aria-label="Refresh usage"
      title="Refresh usage"
      disabled={refreshing}
      onclick={onrefresh}
    >
      <RefreshCw size={12} class={refreshing ? "animate-spin" : ""} aria-hidden="true" />
    </button>
  </div>

  {#if !usage || pools.length === 0}
    <p class="mt-1 text-[11px] text-subtle-foreground">Usage unavailable</p>
  {:else if pools.length === 1}
    {@const singlePool = pools[0]}
    <div class="mt-1.5 space-y-1.5">
      {#each windowsOf(singlePool) as item (item.label)}
        {@const resetText = formatResetTime(item.win)}
        <div class="space-y-0.5">
          <div class="flex items-center justify-between gap-2 text-[11px]">
            <span class="text-muted-foreground">{item.label}</span>
            <span class="flex items-center gap-1.5 tabular-nums">
              {#if resetText}
                <span class="text-[10px] text-subtle-foreground">Resets {resetText}</span>
              {/if}
              <span class="font-medium text-foreground">{item.win.used_percent}%</span>
            </span>
          </div>
          <div class="h-1.5 w-full overflow-hidden rounded-full bg-muted">
            <div
              class="h-full rounded-full transition-all {barColor(item.win.used_percent)}"
              style:width="{Math.max(0, Math.min(100, item.win.used_percent))}%"
            ></div>
          </div>
        </div>
      {/each}
    </div>
  {:else}
    <div class="mt-1.5 grid grid-cols-2 gap-2" data-usage-pools="grid">
      {#each pools as pool (pool.id)}
        {@const isActive = matchedPool?.id === pool.id}
        <div
          class="space-y-1.5 rounded-lg border bg-card/60 p-2 {isActive
            ? 'border-foreground/30'
            : 'border-border/70'}"
        >
          <p class="truncate text-[11px] font-medium text-foreground" title={pool.label ?? pool.id}>
            {pool.label ?? pool.id}
          </p>
          {#each windowsOf(pool) as item (item.label)}
            {@const resetText = formatResetTime(item.win)}
            <div class="space-y-0.5">
              <div class="flex items-center justify-between gap-1 text-[10px]">
                <span class="text-muted-foreground">{item.label}</span>
                <span class="font-medium text-foreground tabular-nums">
                  {item.win.used_percent}%
                </span>
              </div>
              <div class="h-1 w-full overflow-hidden rounded-full bg-muted">
                <div
                  class="h-full rounded-full transition-all {barColor(item.win.used_percent)}"
                  style:width="{Math.max(0, Math.min(100, item.win.used_percent))}%"
                ></div>
              </div>
              {#if resetText}
                <p class="truncate text-[9px] text-subtle-foreground">Resets {resetText}</p>
              {/if}
            </div>
          {/each}
        </div>
      {/each}
    </div>
  {/if}

  {#if blockedPool || usage?.exhausted}
    <div class="mt-2 border-t border-border/70 pt-1.5 text-[11px] text-destructive" role="status">
      <p class="font-medium">
        Limit reached{blockedReset ? ` · resets at ${blockedReset}` : ""}
      </p>
      {#if hasAlternatePool}
        <p class="text-[10px] text-muted-foreground">Switch model pool or refresh</p>
      {/if}
    </div>
  {/if}
</div>
