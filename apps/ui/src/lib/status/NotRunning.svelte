<script lang="ts">
  import { createQuery } from "@tanstack/svelte-query";
  import CopyField from "#lib/components/CopyField.svelte";
  import { down, statusQuery } from "#lib/status/queries.js";

  const status = createQuery(() => statusQuery(false));
</script>

{#if down(status.data)}
  <div role="alert" class="mx-auto flex w-full max-w-3xl flex-col gap-2 px-4 pt-4 text-sm">
    <div class="flex flex-col gap-2 rounded-xl border border-destructive bg-card p-4">
      <p>Groundly isn't running. Start it in a terminal, and this page carries on by itself.</p>
      <CopyField text="groundly start" label="Command to start Groundly" />
    </div>
  </div>
{/if}
