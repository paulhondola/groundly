<script lang="ts">
  import ChevronRight from "@lucide/svelte/icons/chevron-right";
  import { providerLabel, unavailableDetail } from "../run-selection.svelte";
  import { runStore } from "../run.svelte";
  import CopyField from "./CopyField.svelte";
  import ProviderMark from "./ProviderMark.svelte";
  import Button from "./ui/Button.svelte";
  import { cn } from "./ui/utils";

  interface Props {
    open?: boolean;
    class?: string;
  }

  let { open = false, class: className = "" }: Props = $props();
  let checking = $state(false);

  const visible = $derived(!runStore.available && runStore.providers.length > 0);

  async function recheck(): Promise<void> {
    if (checking) return;
    checking = true;
    try {
      await runStore.refreshProviders();
    } finally {
      checking = false;
    }
  }
</script>

{#if visible}
  <details {open} class={cn("group text-xs text-muted-foreground", className)}>
    <summary
      class="inline-flex cursor-pointer list-none items-center gap-1 rounded-md text-xs text-muted-foreground hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none [&::-webkit-details-marker]:hidden"
    >
      <ChevronRight
        size={14}
        class="shrink-0 transition-transform group-open:rotate-90"
        aria-hidden="true"
      />
      Local agent runs unavailable — why?
    </summary>
    <div class="mt-2 space-y-2 border-t border-border/70 pt-2">
      <ul class="space-y-2" role="list" aria-label="Unavailable page-run agents">
        {#each runStore.providers as entry (entry.id)}
          <li class="space-y-0.5">
            <div class="flex items-center gap-1.5 font-medium text-foreground">
              <ProviderMark provider={entry.id} size={13} />
              <span>{providerLabel(entry.id, entry)}</span>
            </div>
            <p class="text-xs leading-relaxed break-words text-muted-foreground">
              {unavailableDetail(entry)}
            </p>
            {#if entry.install_command}
              <CopyField text={entry.install_command} label="Copy" compact class="mt-1" />
            {/if}
          </li>
        {/each}
      </ul>
      <div class="flex justify-end">
        <Button size="sm" variant="ghost" disabled={checking} onclick={() => void recheck()}>
          {checking ? "Checking…" : "Re-check agents"}
        </Button>
      </div>
    </div>
  </details>
{/if}
