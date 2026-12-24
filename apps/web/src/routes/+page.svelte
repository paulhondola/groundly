<script lang="ts">
  import { createQuery } from "@tanstack/svelte-query";
  import { api } from "#lib/api/client.js";
  import { Button } from "#lib/components/ui/button/index.js";
  import { Input } from "#lib/components/ui/input/index.js";
  import { isPdf, materialHref } from "#lib/subjects/material.js";
  import SubjectList from "#lib/subjects/SubjectList.svelte";

  let subject = $state("");
  let query = $state("");
  let submitted = $state<{ subject: string; q: string } | null>(null);

  const results = createQuery(() => ({
    queryKey: ["search", submitted?.subject, submitted?.q],
    enabled: submitted !== null,
    queryFn: async () => {
      const s = submitted!;
      const { data, error } = await api.GET("/api/subjects/{subject}/search", {
        params: { path: { subject: s.subject }, query: { q: s.q } },
      });
      if (error) throw new Error(String((error as { detail?: unknown }).detail ?? "search failed"));
      return data;
    },
  }));

  function search(event: SubmitEvent) {
    event.preventDefault();
    if (!subject.trim() || !query.trim()) return;
    const next = { subject: subject.trim(), q: query.trim() };
    // The same search again is asked afresh: availability may have changed since.
    if (submitted?.subject === next.subject && submitted.q === next.q) void results.refetch();
    else submitted = next;
  }
</script>

<main class="mx-auto flex max-w-3xl flex-col gap-6 p-8">
  <header class="flex items-center gap-3">
    <img src="/groundly-mark-light.svg" alt="" class="size-8 dark:hidden" />
    <img src="/groundly-mark-dark.svg" alt="" class="hidden size-8 dark:block" />
    <h1 class="text-xl font-semibold">Groundly</h1>
    <a href="/settings" class="ml-auto text-sm text-muted-foreground underline underline-offset-4 hover:text-foreground">Settings</a>
  </header>

  <form class="flex flex-wrap gap-2" onsubmit={search}>
    <Input class="w-40" placeholder="subject" aria-label="Subject" bind:value={subject} />
    <Input class="min-w-60 flex-1" placeholder="search the course" aria-label="Query" bind:value={query} />
    <Button type="submit">Search</Button>
  </form>

  <SubjectList onpick={(name) => (subject = name)} />

  {#if results.isError}
    <p class="text-destructive" role="alert">{results.error.message}</p>
  {:else if results.isFetching}
    <p class="text-muted-foreground">Searching…</p>
  {:else if results.data}
    <ol class="flex flex-col gap-4">
      {#each results.data.hits as hit, i (i)}
        <li class="rounded-md border bg-card p-4">
          <div class="font-mono text-xs text-muted-foreground">
            {#if isPdf(hit.relative_path)}
              <a
                href={materialHref(results.data.subject, hit.source, hit.relative_path, hit.page ?? null)}
                target="_blank"
                rel="noopener noreferrer"
                data-sveltekit-reload
                class="underline underline-offset-4 hover:text-foreground"
              >{hit.uri}</a>
            {:else}
              {hit.uri}
            {/if}
            {#if !hit.available}<span class="ml-2 rounded border border-destructive px-1 text-destructive">unavailable</span>{/if}
            {#if hit.stale}<span
                class="ml-2 rounded border px-1"
                title="From an earlier version of the file: it changed and has not been indexed again yet">stale</span
              >{/if}
          </div>
          {#if hit.heading_path}<div class="mt-1 text-sm font-medium">{hit.heading_path}</div>{/if}
          <p class="mt-2 text-sm whitespace-pre-wrap">{hit.text}</p>
        </li>
      {:else}
        <li class="text-muted-foreground">No hits.</li>
      {/each}
    </ol>
  {/if}
</main>
