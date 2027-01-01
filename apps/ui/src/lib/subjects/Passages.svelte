<script lang="ts">
  import type { components } from "#lib/api/schema.js";
  import { isPdf, materialHref } from "#lib/subjects/material.js";

  let {
    subject,
    sources,
  }: { subject: string; sources: components["schemas"]["TopicSource"][] } = $props();
</script>

<ul class="flex flex-col divide-y divide-border border-t border-border" role="list" aria-label="Passages">
  {#each sources as source, i (i)}
    {@const where =
      `${source.source}/${source.relative_path}` +
      (source.page === null ? "" : ` · page ${source.page}`)}
    <li class="flex flex-col gap-1 py-3">
      <p class="text-xs text-muted-foreground">
        {#if source.state === "current" && source.available && isPdf(source.relative_path)}
          <a
            href={materialHref(subject, source.source, source.relative_path, source.page)}
            target="_blank"
            rel="noopener noreferrer"
            data-sveltekit-reload
            class="text-foreground underline underline-offset-4 hover:opacity-75">{where}</a
          >
        {:else}
          {where}
        {/if}
      </p>
      {#if source.heading_path}
        <p class="text-xs font-medium">{source.heading_path}</p>
      {/if}
      {#if source.state === "changed"}
        <p class="text-xs text-destructive">from an earlier version of this file</p>
      {:else if source.state === "removed"}
        <p class="text-xs text-destructive">this file was removed</p>
      {/if}
      {#if !source.available && source.state !== "removed"}
        <p class="text-xs text-destructive">unavailable</p>
      {/if}
      <p class="text-sm leading-relaxed whitespace-pre-wrap">{source.text}</p>
    </li>
  {/each}
</ul>
