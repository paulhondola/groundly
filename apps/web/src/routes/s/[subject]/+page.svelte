<script lang="ts">
  import { createQuery } from "@tanstack/svelte-query";
  import { tick } from "svelte";
  import { MediaQuery } from "svelte/reactivity";
  import { api } from "#lib/api/client.js";
  import { Button } from "#lib/components/ui/button/index.js";
  import TopicMap from "#lib/map/TopicMap.svelte";
  import TopicPanel from "#lib/map/TopicPanel.svelte";
  import FilesDrawer from "#lib/subjects/FilesDrawer.svelte";
  import type { PageProps } from "./$types.js";

  let { params }: PageProps = $props();

  function detail(error: unknown): string {
    return String((error as { detail?: unknown }).detail ?? `could not load ${params.subject}`);
  }

  const outline = createQuery(() => ({
    queryKey: ["outline", params.subject],
    queryFn: async () => {
      const { data, error } = await api.GET("/api/subjects/{subject}/outline", {
        params: { path: { subject: params.subject } },
      });
      if (error) throw new Error(detail(error));
      return data;
    },
  }));

  const tree = createQuery(() => ({
    queryKey: ["tree", params.subject],
    queryFn: async () => {
      const { data, error } = await api.GET("/api/subjects/{subject}/tree", {
        params: { path: { subject: params.subject } },
      });
      if (error) throw new Error(detail(error));
      return data;
    },
  }));

  const wide = new MediaQuery("min-width: 768px");

  const topics = $derived(tree.data?.topics ?? []);
  let selectedId = $state<number | null>(null);
  let lastId: number | null = null;
  const selected = $derived(
    topics.flatMap((t) => [t, ...t.subtopics]).find((t) => t.id === selectedId),
  );

  // A wide window remembers the drawer per subject; a narrow one always starts closed.
  const storageKey = $derived(`groundly:files:${params.subject}`);
  let choice = $derived(readChoice(storageKey));
  let sheetOpen = $state(false);
  const filesOpen = $derived(
    wide.current
      ? choice === "open" ||
          (choice !== "closed" && (tree.data ? tree.data.topics.length === 0 : tree.isError))
      : sheetOpen,
  );

  function readChoice(key: string): string | null {
    try {
      return localStorage.getItem(key);
    } catch {
      return null;
    }
  }

  function setFiles(open: boolean) {
    if (!wide.current) {
      sheetOpen = open;
      return;
    }
    choice = open ? "open" : "closed";
    try {
      localStorage.setItem(storageKey, choice);
    } catch {
      // Storage is refused: the choice lasts for this visit.
    }
  }

  async function select(id: number) {
    selectedId = lastId = id;
    if (!wide.current) return; // the sheet focuses its own heading when it opens
    await tick();
    document.getElementById("topic-panel-title")?.focus();
  }

  function focusTopic() {
    (
      document.getElementById(`topic-${lastId}`) ?? document.getElementById("topic-filter")
    )?.focus();
  }

  async function close() {
    selectedId = null;
    if (!wide.current) return; // the sheet returns focus once it has released it
    await tick();
    focusTopic();
  }

  // A new map may not have the open topic.
  $effect(() => {
    if (selectedId !== null && tree.data && !selected) void close();
  });

  // TanStack Query refetches when the tab is shown again, not when a visible window gets focus,
  // which is how a student comes back from the agent beside it.
  function refresh() {
    void outline.refetch();
    void tree.refetch();
  }
</script>

<svelte:head>
  <title>{outline.data?.title || params.subject} · Groundly</title>
</svelte:head>

<svelte:window onfocus={refresh} />

<main class="mx-auto flex max-w-6xl flex-col gap-6 p-4 md:p-8">
  <header class="flex items-center justify-between gap-3">
    <nav aria-label="Breadcrumb">
      <a href="/" class="flex items-center gap-2 text-sm text-muted-foreground hover:text-foreground">
        <img src="/groundly-mark-light.svg" alt="" class="size-6" />
        <span>Groundly</span>
      </a>
    </nav>
    <Button
      id="files-button"
      variant="outline"
      size="sm"
      aria-expanded={filesOpen}
      onclick={() => setFiles(!filesOpen)}
    >
      Files
    </Button>
  </header>

  <div class="flex flex-col gap-1 [overflow-wrap:anywhere]">
    <h1 class="text-xl font-semibold">{outline.data?.title || params.subject}</h1>
    {#if outline.data?.title}
      <p class="font-mono text-xs text-muted-foreground">{params.subject}</p>
    {/if}
  </div>

  <div class="flex items-start gap-4 lg:gap-6">
    <FilesDrawer
      outline={outline.data}
      error={outline.error?.message}
      wide={wide.current}
      open={filesOpen}
      onclose={() => setFiles(false)}
      returnFocus={() => document.getElementById("files-button")?.focus()}
    />
    <div class="flex min-w-0 flex-1 flex-wrap items-start gap-4 lg:gap-6">
      <div class="flex min-w-0 flex-[999_1_22rem] flex-col gap-3">
        {#if outline.isError && !filesOpen && outline.error.message !== tree.error?.message}
          <p class="text-destructive" role="alert">Files: {outline.error.message}</p>
        {/if}
        <!-- An open drawer already shows the same failure. -->
        {#if tree.isError && !(filesOpen && outline.error?.message === tree.error.message)}
          <p class="text-destructive" role="alert">{tree.error.message}</p>
        {/if}
        {#if tree.isPending}
          <p class="text-muted-foreground">Loading…</p>
        {:else if tree.data && topics.length === 0}
          <div class="flex flex-col gap-2 rounded-xl border border-border p-6 text-sm [overflow-wrap:anywhere]">
            <p>
              No map yet. Tell your agent:
              <code class="font-mono">map my {params.subject} course</code>
            </p>
            <p class="text-muted-foreground">
              This needs the Groundly skill. Install it with
              <code class="font-mono text-foreground">groundly skill install</code>
            </p>
          </div>
        {:else if tree.data}
          <TopicMap {topics} {selectedId} onselect={select} />
        {/if}
      </div>
      <TopicPanel
        subject={params.subject}
        topic={selected}
        wide={wide.current}
        onclose={close}
        returnFocus={focusTopic}
      />
    </div>
  </div>
</main>
