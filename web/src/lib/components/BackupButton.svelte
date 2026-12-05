<script lang="ts">
  import HardDriveDownload from "@lucide/svelte/icons/hard-drive-download";
  import { Popover } from "bits-ui";
  import BackupCard from "./BackupCard.svelte";
  import RestoreDialog from "./RestoreDialog.svelte";

  let popoverOpen = $state(false);
  let restoreOpen = $state(false);
</script>

<Popover.Root bind:open={popoverOpen}>
  <Popover.Trigger
    aria-label="Backup"
    title="Back up your courses"
    class="inline-flex h-10 min-w-10 items-center justify-center rounded-[10px] border border-border bg-background px-2.5 text-sm text-muted-foreground hover:bg-accent hover:text-accent-foreground focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none data-[state=open]:bg-accent"
  >
    <HardDriveDownload size={16} aria-hidden="true" />
  </Popover.Trigger>
  <Popover.Portal>
    <Popover.Content
      align="end"
      sideOffset={8}
      collisionPadding={12}
      class="z-50 max-h-[min(40rem,80vh)] w-[22rem] max-w-[calc(100vw-24px)] overflow-y-auto rounded-[14px] border border-border bg-card p-5 text-card-foreground shadow-xl"
    >
      <BackupCard
        onrestore={() => {
          popoverOpen = false;
          restoreOpen = true;
        }}
      />
    </Popover.Content>
  </Popover.Portal>
</Popover.Root>

<RestoreDialog bind:open={restoreOpen} />
