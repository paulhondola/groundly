<script lang="ts">
  import { onDestroy } from "svelte";
  import { Button } from "#lib/components/ui/button/index.js";

  let { text, label }: { text: string; label: string } = $props();

  let field = $state<HTMLInputElement>();
  let words = $state("Copy");
  let timer: ReturnType<typeof setTimeout> | undefined;

  async function copy() {
    clearTimeout(timer);
    try {
      // Missing altogether outside a secure context, which throws here too.
      await navigator.clipboard.writeText(text);
      words = "Copied";
      timer = setTimeout(() => (words = "Copy"), 2000);
    } catch {
      field?.select();
      words = "Selected, copy it";
    }
  }

  onDestroy(() => clearTimeout(timer));
</script>

<div class="flex flex-wrap gap-2">
  <input
    bind:this={field}
    type="text"
    readonly
    value={text}
    aria-label={label}
    class="h-9 min-w-60 flex-1 rounded-md border border-input bg-card px-3 font-mono text-sm focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring"
  />
  <Button variant="outline" onclick={copy}><span aria-live="polite">{words}</span></Button>
</div>
