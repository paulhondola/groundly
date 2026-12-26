<script lang="ts">
  import { createQuery } from "@tanstack/svelte-query";
  import { MediaQuery } from "svelte/reactivity";
  import { goto } from "$app/navigation";
  import { Button } from "#lib/components/ui/button/index.js";
  import AddCourse from "#lib/courses/AddCourse.svelte";
  import Sidebar from "#lib/courses/Sidebar.svelte";
  import { down, said, statusSeen } from "#lib/status/queries.js";
  import { read } from "#lib/storage.js";
  import { subjectsQuery } from "#lib/subjects/queries.js";

  const wide = new MediaQuery("min-width: 768px");
  const subjects = createQuery(() => subjectsQuery());
  const status = createQuery(() => statusSeen());
  const unlisted = $derived(said(subjects, status.data));

  // Beside the sidebar, `/` is only the way to a course: the one opened last if it can be opened,
  // or else the first that can. A list read before this visit may hold a removed one.
  $effect(() => {
    if (!wide.current || !subjects.data || !subjects.isFetchedAfterMount) return;
    const open = subjects.data.subjects;
    const last = read("groundly:last");
    const target = open.find((s) => s.name === last) ?? open[0];
    if (target) void goto(`/s/${encodeURIComponent(target.name)}`, { replaceState: true });
  });
</script>

<svelte:head><title>Groundly</title></svelte:head>

{#if !wide.current}
  <Sidebar list />
{:else}
  <main class="mx-auto flex max-w-3xl flex-col gap-4 p-8">
    {#if !subjects.data}
      {#if unlisted}
        <p class="text-destructive [overflow-wrap:anywhere]" role="alert">{unlisted}</p>
        <Button variant="outline" size="sm" class="self-start" onclick={() => subjects.refetch()}>
          Try again
        </Button>
      {:else if !subjects.isError && !down(status.data)}
        <p class="text-muted-foreground">Loading…</p>
      {/if}
    {:else if subjects.data.subjects.length === 0 && subjects.data.broken.length === 0}
      <h1 class="text-xl font-semibold">Add a course</h1>
      <AddCourse />
    {:else if subjects.data.subjects.length === 0}
      <h1 class="text-xl font-semibold">No course can be opened</h1>
      <ul class="flex flex-col gap-2">
        {#each subjects.data.broken as b (b.name)}
          <li class="rounded-md border border-destructive bg-card p-3 text-sm [overflow-wrap:anywhere]">
            <span class="font-medium">{b.name}</span>
            <span class="block text-destructive">{b.error}</span>
          </li>
        {/each}
      </ul>
    {/if}
  </main>
{/if}
