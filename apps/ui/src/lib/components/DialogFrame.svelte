<script lang="ts">
  import { Dialog } from "bits-ui";
  import type { Snippet } from "svelte";

  /** What lies over the page for a dialog: the overlay, the box and its header. The root and
   * what opens it are the caller's. */
  let { title, children }: { title: string; children: Snippet } = $props();
</script>

<Dialog.Portal>
  <Dialog.Overlay class="fixed inset-0 z-40 bg-black/40" />
  <Dialog.Content
    class="fixed top-1/2 left-1/2 z-50 flex max-h-[85dvh] w-[min(32rem,calc(100vw-2rem))] -translate-x-1/2 -translate-y-1/2 flex-col gap-3 overflow-y-auto rounded-xl border border-border bg-background p-4 [overflow-wrap:anywhere]"
  >
    <div class="flex items-start justify-between gap-3">
      <Dialog.Title class="min-w-0 font-semibold">{title}</Dialog.Title>
      <Dialog.Close class="shrink-0 text-sm text-muted-foreground underline underline-offset-4 hover:text-foreground">
        Close
      </Dialog.Close>
    </div>
    {@render children()}
  </Dialog.Content>
</Dialog.Portal>
