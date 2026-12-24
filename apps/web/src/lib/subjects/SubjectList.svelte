<script lang="ts">
  import { createQuery } from "@tanstack/svelte-query";
  import RunButton from "#lib/runs/RunButton.svelte";
  import { subjectsQuery } from "#lib/subjects/queries.js";

  const subjects = createQuery(() => subjectsQuery());
</script>

{#if subjects.isError}
  <p class="text-destructive" role="alert">{subjects.error.message}</p>
{:else if subjects.data}
  <ul class="flex flex-col gap-2">
    {#each subjects.data.subjects as s (s.name)}
      <!-- On a narrow screen the card takes the row, so a run's button and strip fit in it. -->
      <li class="flex flex-wrap items-center gap-2">
        <div class="min-w-0 flex-1 basis-full rounded-md border bg-card p-3 sm:basis-0">
          <a
            href={`/s/${encodeURIComponent(s.name)}`}
            class="font-medium underline underline-offset-4 hover:opacity-75"
          >{s.name}</a>
          {#if s.title}<span class="text-muted-foreground"> · {s.title}</span>{/if}
          <span class="text-xs text-muted-foreground"> · {s.materials} materials</span>
          {#each s.sources.filter((x) => !x.available) as src (src.name)}
            <span class="block text-xs text-destructive">source unavailable: {src.name}</span>
          {/each}
          <div class="has-[button,p]:mt-2">
            <RunButton subject={s.name} flow="map" offer={s.indexed && !s.mapped} label="Create topic map" />
          </div>
        </div>
      </li>
    {/each}
    {#each subjects.data.broken as b (b.name)}
      <li class="rounded-md border border-destructive bg-card p-3 text-sm">
        <span class="font-medium">{b.name}</span>
        <span class="block text-xs text-destructive">{b.error}</span>
      </li>
    {/each}
  </ul>
{/if}
