<script lang="ts">
  import { Popover } from "bits-ui";
  import { hostLine, useActivity } from "../activity.svelte";
  import { KIND_WORDS } from "../run-words";
  import { runStore } from "../run.svelte";
  import StatusPanel from "./StatusPanel.svelte";
  import Orb from "./orb/Orb.svelte";
  import { orbModeForRun } from "./orb/orb-state";

  const activity = useActivity();

  // A page run speaks first: it is what the student started and may want to stop.
  const current = $derived(runStore.run?.status === "running" ? runStore.run : null);
  const hostsWorking = $derived(
    activity.mode === "reading" || activity.mode === "mapping" || activity.mode === "writing",
  );
  const text = $derived(
    current
      ? KIND_WORDS[current.kind] + " · " + current.subject
      : runStore.starting
        ? "Starting your agent"
        : activity.available
          ? activity.mode === "done"
            ? "Done"
            : hostLine(activity.hosts)
          : "Status",
  );
  const waiting = $derived(runStore.queue.length);
</script>

<Popover.Root>
  <Popover.Trigger
    aria-label={"Status: " + text + (waiting > 0 ? ", " + waiting + " waiting" : "")}
    class="flex h-10 max-w-[18rem] min-w-0 items-center gap-2.5 rounded-full border border-border bg-card px-3 sm:pr-3.5 text-[13px] text-muted-foreground hover:border-ring/50 focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none data-[state=open]:border-ring/50"
  >
    <Orb
      mode={current ? orbModeForRun(current.phase) : activity.available ? activity.mode : "idle"}
      size={16}
    />
    <!-- On a phone the orb alone carries the state; the words stay in the button's name. -->
    <span class={(current || runStore.starting || hostsWorking ? "shimmer " : "") + "hidden truncate sm:inline"}>{text}</span>
    {#if waiting > 0}
      <span class="shrink-0 rounded-md bg-secondary px-1.5 font-mono text-xs" aria-hidden="true">+{waiting}</span>
    {/if}
  </Popover.Trigger>
  <Popover.Portal>
    <Popover.Content
      align="end"
      sideOffset={8}
      collisionPadding={12}
      aria-label="Status"
      class="z-50 max-h-[min(36rem,75vh)] w-96 max-w-[calc(100vw-24px)] overflow-y-auto rounded-[14px] border border-border bg-card py-2 text-card-foreground shadow-xl"
    >
      <StatusPanel />
    </Popover.Content>
  </Popover.Portal>
</Popover.Root>
