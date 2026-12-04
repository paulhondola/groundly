<script lang="ts">
  import X from "@lucide/svelte/icons/x";
  import { type ActivityHost, hostName, useActivity } from "../activity.svelte";
  import { selectionLabel } from "../run-selection.svelte";
  import { KIND_WORDS, scopeOf } from "../run-words";
  import { createRunStore, outcomeText, runStore } from "../run.svelte";
  import { ago } from "../time";
  import CopyField from "./CopyField.svelte";
  import Orb from "./orb/Orb.svelte";
  import { orbModeForRun, phaseLabelFor } from "./orb/orb-state";
  import Button from "./ui/Button.svelte";

  interface Props {
    store?: ReturnType<typeof createRunStore>;
  }

  let { store = runStore }: Props = $props();
  const activity = useActivity();

  const ORB_WORDS: Record<ActivityHost["orb"], string> = {
    listening: "listening",
    reading: "reading",
    mapping: "mapping",
    writing: "writing",
  };

  const current = $derived(store.run?.status === "running" ? store.run : null);

  // Hosts that differ only in when they started read as one row: "codex-mcp-client ×4".
  const hostGroups = $derived.by(() => {
    const groups = new Map<string, { name: string; state: string; count: number }>();
    for (const host of activity.hosts) {
      const state = ORB_WORDS[host.orb] + (host.subject ? " · " + host.subject : "");
      const key = hostName(host) + "\n" + state;
      const group = groups.get(key);
      if (group) group.count += 1;
      else groups.set(key, { name: hostName(host), state, count: 1 });
    }
    return [...groups.values()];
  });

  const heading = "text-xs font-medium text-subtle-foreground";
</script>

<div class="flex flex-col divide-y divide-border text-[13px]">
  {#if current || store.starting}
    <section aria-label="Working" class="flex items-center gap-3 px-3 pt-2 pb-3">
      <Orb
        mode={orbModeForRun(current?.phase ?? "starting")}
        size={28}
        label={current ? phaseLabelFor(current.phase, current.kind, current.active_tool) : "Starting"}
      />
      <div class="flex min-w-0 flex-1 flex-col">
        <span class="break-words text-foreground">
          {current ? KIND_WORDS[current.kind] + " · " + scopeOf(current) : "Starting your agent"}
        </span>
        {#if current}
          <span class="shimmer truncate text-xs">
            {phaseLabelFor(current.phase, current.kind, current.active_tool)}
          </span>
        {/if}
      </div>
      {#if current}
        {@const requested = current}
        <Button
          variant="outline"
          size="sm"
          disabled={store.stopping}
          onclick={() => void store.stop(requested)}
        >{store.stopping ? "Stopping…" : "Stop"}</Button>
      {/if}
    </section>
  {/if}

  {#if store.queue.length > 0}
    <section aria-labelledby="status-waiting" class="space-y-1 px-3 py-2.5">
      <h3 id="status-waiting" class={heading}>Waiting · {store.queue.length}</h3>
      <ol class="queue">
        {#each store.queue as item (item.id)}
          {@const scope = scopeOf(item)}
          <li class="flex items-center justify-between gap-2">
            <div class="flex min-w-0 flex-col py-1">
              <span class="break-words text-foreground">{KIND_WORDS[item.kind] + " · " + scope}</span>
              <span class="break-words text-xs text-subtle-foreground">
                {selectionLabel(item.selection, store.providers.find((p) => p.id === item.selection.provider))}
              </span>
            </div>
            <Button
              variant="ghost"
              size="icon"
              class="size-8 shrink-0 text-muted-foreground"
              aria-label={"Remove " + KIND_WORDS[item.kind] + " · " + scope + " from the queue"}
              title="Remove from queue"
              onclick={() => void store.remove(item.id)}
            ><X size={15} aria-hidden="true" /></Button>
          </li>
        {/each}
      </ol>
    </section>
  {/if}

  {#if activity.indexing.length > 0}
    <section aria-labelledby="status-indexing" class="space-y-2 px-3 py-2.5">
      <h3 id="status-indexing" class={heading}>Indexing</h3>
      {#each activity.indexing as run, i (run.subject + ":" + run.started_at + ":" + i)}
        {@const pct = run.total > 0 ? Math.round((run.done / run.total) * 100) : 0}
        <div class="flex flex-col gap-1.5">
          <div class="flex items-center gap-2">
            <span class="shimmer min-w-0 flex-1 truncate">Indexing {run.subject}</span>
            <span class="font-mono text-xs text-subtle-foreground">{run.done}/{run.total}</span>
          </div>
          <div
            class="h-1 overflow-hidden rounded bg-border"
            role="progressbar"
            aria-label={"Indexing " + run.subject}
            aria-valuemin={0}
            aria-valuemax={run.total}
            aria-valuenow={run.done}
          >
            <div class="h-full rounded bg-foreground" style={`width:${pct}%`}></div>
          </div>
          {#if run.current_file}
            <span class="truncate font-mono text-xs text-subtle-foreground">{run.current_file}</span>
          {/if}
        </div>
      {/each}
    </section>
  {/if}

  <section aria-labelledby="status-hosts" class="space-y-1 px-3 py-2.5">
    <h3 id="status-hosts" class={heading}>MCP hosts{activity.hosts.length > 0 ? " · " + activity.hosts.length : ""}</h3>
    {#if !activity.available}
      <p class="text-muted-foreground">Activity is not available right now.</p>
    {:else if hostGroups.length === 0}
      <p class="text-foreground">No host connected</p>
      <p class="text-xs text-muted-foreground">Start Claude Code or another MCP host with Groundly added.</p>
    {:else}
      <ul class="hosts" role="list">
        {#each hostGroups as group (group.name + group.state)}
          <li class="flex justify-between gap-3 py-0.5">
            <span class="min-w-0 truncate text-foreground">
              {group.name}{#if group.count > 1}<span class="text-subtle-foreground">{" ×" + group.count}</span>{/if}
            </span>
            <span class="shrink-0 text-subtle-foreground">{group.state}</span>
          </li>
        {/each}
      </ul>
    {/if}
    <details class="group pt-1">
      <summary class="cursor-pointer text-xs text-muted-foreground hover:text-foreground">
        Add Groundly to Claude Code
      </summary>
      <CopyField text="claude mcp add --scope user groundly -- groundly mcp" class="mt-2" />
    </details>
  </section>

  {#if store.recent.length > 0}
    <section aria-labelledby="status-runs" class="space-y-1 px-3 py-2.5">
      <h3 id="status-runs" class={heading}>Page runs</h3>
      <ol class="recent">
        {#each store.recent as item (item.id)}
          <li class="flex min-w-0 flex-col py-1">
            <span class="break-words text-foreground">{KIND_WORDS[item.kind] + " · " + scopeOf(item)}</span>
            <span class="break-words text-xs text-subtle-foreground">{outcomeText(item)}</span>
          </li>
        {/each}
      </ol>
    </section>
  {/if}

  {#if activity.recent.length > 0}
    <section aria-labelledby="status-activity" class="space-y-1 px-3 pt-2.5 pb-1">
      <h3 id="status-activity" class={heading}>Recent activity</h3>
      <ul class="activity" role="list">
        {#each activity.recent.slice(0, 5) as item, i (item.at + ":" + i)}
          <li class="flex justify-between gap-3 py-1">
            <span class="min-w-0 text-foreground">{item.text}{item.subject ? " · " + item.subject : ""}</span>
            <span class="shrink-0 text-subtle-foreground">{ago(item.at)}</span>
          </li>
        {/each}
      </ul>
    </section>
  {/if}
</div>
