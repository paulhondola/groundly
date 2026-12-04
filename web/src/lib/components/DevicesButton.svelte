<script lang="ts">
  import Smartphone from "@lucide/svelte/icons/smartphone";
  import { Popover } from "bits-ui";
  import { authStore } from "../auth.svelte";
  import DevicesCard from "./DevicesCard.svelte";

  const count = $derived(authStore.pairedDevices);
</script>

<Popover.Root>
  <Popover.Trigger
    aria-label={"Devices: " + count + " paired"}
    title="Study on another device"
    class="inline-flex h-10 min-w-10 items-center justify-center gap-1.5 rounded-[10px] border border-border bg-background px-2.5 text-sm text-muted-foreground hover:bg-accent hover:text-accent-foreground focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none data-[state=open]:bg-accent"
  >
    <Smartphone size={16} aria-hidden="true" />
    {#if count > 0}<span class="font-mono text-xs tabular-nums">{count}</span>{/if}
  </Popover.Trigger>
  <Popover.Portal>
    <Popover.Content
      align="end"
      sideOffset={8}
      collisionPadding={12}
      class="z-50 max-h-[min(40rem,80vh)] w-[22rem] max-w-[calc(100vw-24px)] overflow-y-auto rounded-[14px] border border-border bg-card p-5 text-card-foreground shadow-xl"
    >
      <DevicesCard />
    </Popover.Content>
  </Popover.Portal>
</Popover.Root>
