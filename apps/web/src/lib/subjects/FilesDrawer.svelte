<script lang="ts">
  import X from "@lucide/svelte/icons/x";
  import { Dialog } from "bits-ui";
  import type { components } from "#lib/api/schema.js";
  import { Button } from "#lib/components/ui/button/index.js";
  import SourceTree from "#lib/subjects/SourceTree.svelte";

  interface Props {
    /** The outline as far as it has loaded; a failed reload keeps the last one. */
    outline: components["schemas"]["SubjectOutline"] | undefined;
    error: string | undefined;
    retry: boolean;
    /** Beside the map; otherwise a modal drawer over it. */
    wide: boolean;
    open: boolean;
    onclose: () => void;
    onretry: () => void;
    returnFocus: () => void;
  }

  let { outline, error, retry, wide, open, onclose, onretry, returnFocus }: Props = $props();
</script>

{#snippet files()}
  {#if error}
    <div class="flex flex-col items-start gap-2">
      <p class="text-sm text-destructive" role="alert">{error}</p>
      {#if retry}
        <Button variant="outline" size="sm" onclick={onretry}>Try again</Button>
      {/if}
    </div>
  {/if}
  {#if outline}
    <SourceTree subject={outline.subject} sources={outline.sources} />
  {:else if !error}
    <p class="text-sm text-muted-foreground">Loading…</p>
  {/if}
{/snippet}

{#if wide}
  {#if open}
    <aside
      aria-label="Files"
      class="sticky top-4 flex max-h-[calc(100dvh-2rem)] w-64 shrink-0 flex-col gap-2 overflow-y-auto [overflow-wrap:anywhere]"
    >
      {@render files()}
    </aside>
  {/if}
{:else}
  <Dialog.Root {open} onOpenChange={(next) => !next && onclose()}>
    <Dialog.Portal>
      <Dialog.Overlay class="fixed inset-0 z-40 bg-black/40" />
      <Dialog.Content
        onCloseAutoFocus={(event) => {
          event.preventDefault();
          returnFocus();
        }}
        class="fixed inset-y-0 left-0 z-50 flex w-[min(20rem,85vw)] flex-col gap-3 overflow-y-auto border-r border-border bg-background p-4 [overflow-wrap:anywhere] motion-safe:transition-transform motion-safe:duration-200 motion-safe:ease-out motion-safe:starting:-translate-x-full"
      >
        <div class="flex items-center justify-between gap-3">
          <Dialog.Title class="text-sm font-semibold">Files</Dialog.Title>
          <Button variant="ghost" size="icon" aria-label="Close files" onclick={onclose}>
            <X aria-hidden="true" />
          </Button>
        </div>
        {@render files()}
      </Dialog.Content>
    </Dialog.Portal>
  </Dialog.Root>
{/if}
