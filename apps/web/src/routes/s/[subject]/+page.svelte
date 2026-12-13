<script lang="ts">
  import { createQuery } from "@tanstack/svelte-query";
  import { api } from "#lib/api/client.js";
  import SourceTree from "#lib/subjects/SourceTree.svelte";
  import type { PageProps } from "./$types.js";

  let { params }: PageProps = $props();

  const outline = createQuery(() => ({
    queryKey: ["outline", params.subject],
    queryFn: async () => {
      const { data, error } = await api.GET("/api/subjects/{subject}/outline", {
        params: { path: { subject: params.subject } },
      });
      if (error) {
        throw new Error(
          String((error as { detail?: unknown }).detail ?? `could not load ${params.subject}`),
        );
      }
      return data;
    },
  }));
</script>

<svelte:head>
  <title>{outline.data?.title || params.subject} · Groundly</title>
</svelte:head>

<main class="mx-auto flex max-w-3xl flex-col gap-6 p-8">
  <header class="flex items-center justify-between gap-3">
    <nav aria-label="Breadcrumb">
      <a href="/" class="flex items-center gap-2 text-sm text-muted-foreground hover:text-foreground">
        <img src="/groundly-mark-light.svg" alt="" class="size-6" />
        <span>Groundly</span>
      </a>
    </nav>
  </header>

  {#if outline.isError}
    <h1 class="text-xl font-semibold">{params.subject}</h1>
    <p class="text-destructive" role="alert">{outline.error.message}</p>
  {:else if outline.isPending}
    <h1 class="text-xl font-semibold">{params.subject}</h1>
    <p class="text-muted-foreground">Loading…</p>
  {:else if outline.data}
    <div class="flex flex-col gap-1">
      <h1 class="text-xl font-semibold">{outline.data.title || outline.data.subject}</h1>
      {#if outline.data.title}
        <p class="font-mono text-xs text-muted-foreground">{outline.data.subject}</p>
      {/if}
    </div>
    <SourceTree subject={outline.data.subject} sources={outline.data.sources} />
  {/if}
</main>
