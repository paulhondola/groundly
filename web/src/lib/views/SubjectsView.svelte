<script lang="ts">
  import { createQuery } from "@tanstack/svelte-query";
  import ChevronRight from "@lucide/svelte/icons/chevron-right";
  import CircleCheck from "@lucide/svelte/icons/circle-check";
  import Clock from "@lucide/svelte/icons/clock";
  import Layers from "@lucide/svelte/icons/layers";
  import Search from "@lucide/svelte/icons/search";
  import X from "@lucide/svelte/icons/x";
  import { authStore } from "../auth.svelte";
  import RestoreDialog from "../components/RestoreDialog.svelte";
  import { useActivity } from "../activity.svelte";
  import { apiClient, pageURL, unwrap } from "../api/client";
  import { queryKeys } from "../api/queries";
  import CopyField from "../components/CopyField.svelte";
  import MasteryRing from "../components/MasteryRing.svelte";
  import RunAction from "../components/RunAction.svelte";
  import RunStrip from "../components/RunStrip.svelte";
  import UnavailableAgentsNotice from "../components/UnavailableAgentsNotice.svelte";
  import Orb from "../components/orb/Orb.svelte";
  import Button from "../components/ui/Button.svelte";
  import Card from "../components/ui/Card.svelte";
  import { runStore } from "../run.svelte";
  import { ago } from "../time";

  const subjectsQuery = createQuery(() => ({
    queryKey: queryKeys.subjects(),
    queryFn: async ({ signal }) => unwrap(await apiClient.GET("/api/subjects", { signal })),
  }));
  const activity = useActivity();

  let filter = $state("");
  let restoreOpen = $state(false);
  let seenActivity: string | undefined;

  const subjects = $derived(subjectsQuery.data ?? []);
  const error = $derived(
    subjectsQuery.isError && !subjectsQuery.data
      ? subjectsQuery.error instanceof Error
        ? subjectsQuery.error.message
        : "Could not load subjects"
      : null,
  );
  const visible = $derived.by(() => {
    const needle = filter.trim().toLowerCase();
    return needle === ""
      ? subjects
      : subjects.filter(
          (s) =>
            s.subject.toLowerCase().includes(needle) || s.title.toLowerCase().includes(needle),
        );
  });
  const ready = $derived(visible.filter((s) => s.has_tree && !s.error));
  const unmapped = $derived(visible.filter((s) => !s.has_tree || s.error));
  const mappedCount = $derived(subjects.filter((s) => s.has_tree).length);
  const mapping = $derived(
    new Set([
      ...activity.hosts.filter((h) => h.orb === "mapping").map((h) => h.subject),
      ...(runStore.run?.kind === "map" && runStore.run.status === "running"
        ? [runStore.run.subject]
        : []),
    ]),
  );
  // A map skipped because the subject is already mapped is not a failure the student needs to see.
  function mapFailure(subject: string): string | null {
    const last = runStore.recent.find((r) => r.kind === "map" && r.subject === subject);
    return last?.status === "failed" && last.error && last.error.reason !== "map_already_exists"
      ? last.error.detail
      : null;
  }
  const completedMap = $derived(
    runStore.watchedRun?.kind === "map" && runStore.watchedRun.status !== "running"
      ? ready.find((s) => s.subject === runStore.watchedRun?.subject)
      : undefined,
  );

  $effect(() => {
    document.title = "Groundly";
    void runStore.attach();
  });

  $effect(() => {
    const latest = activity.recent[0];
    const signature = latest && latest.at + latest.subject + latest.text;
    if (signature && signature !== seenActivity) {
      seenActivity = signature;
      void subjectsQuery.refetch();
    }
  });
</script>

<!-- Outside the empty-state card: the first restored course empties that branch, not the dialog. -->
<RestoreDialog bind:open={restoreOpen} />

<div class="space-y-8">
  <div class="flex flex-wrap items-end justify-between gap-4">
    <div class="space-y-2">
      <h1 class="text-[32px] leading-tight font-semibold tracking-[-0.02em] text-foreground">
        Subjects
      </h1>
      {#if subjects.length > 0}
        <p class="text-[15px] text-muted-foreground">
          {subjects.length}
          {subjects.length === 1 ? "subject" : "subjects"} · {mappedCount} with a topic map
        </p>
      {/if}
    </div>
    {#if subjects.length > 0}
      <label
        class="flex h-10 w-full items-center gap-2 rounded-[10px] border border-input bg-card px-3 focus-within:ring-2 focus-within:ring-ring sm:w-72"
      >
        <Search size={16} class="shrink-0 text-subtle-foreground" aria-hidden="true" />
        <span class="sr-only">Search subjects</span>
        <input
          type="search"
          bind:value={filter}
          placeholder="Search subjects"
          class="min-w-0 flex-1 bg-transparent text-sm text-foreground placeholder:text-subtle-foreground focus:outline-none"
        />
      </label>
    {/if}
  </div>

  <RunStrip />

  {#if subjectsQuery.isPending}
    <p class="text-sm text-muted-foreground">Loading subjects…</p>
  {:else if error}
    <Card class="border-destructive/40 p-4 text-sm text-destructive" role="alert">
      {error}
    </Card>
  {:else if subjects.length === 0}
    <Card class="space-y-3 p-6 text-sm text-muted-foreground">
      {#if authStore.access === "loopback"}
        <div>
          <Button onclick={() => (restoreOpen = true)}>Restore from backup</Button>
        </div>
      {/if}
      <p>No subjects yet. Index a folder of course files:</p>
      <CopyField text="groundly index <folder>" class="max-w-md" />
    </Card>
  {:else if visible.length === 0}
    <p class="text-sm text-muted-foreground">No subjects match "{filter.trim()}".</p>
  {:else}
    {#if completedMap && !runStore.dismissed && !runStore.watchedRun?.map_written}
      <a
        href={pageURL(completedMap.subject)}
        class="inline-flex rounded-lg border border-border px-3 py-2 text-sm font-medium hover:bg-accent focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none"
      >Open topic map</a>
    {/if}
    {#if ready.length > 0}
      <section class="space-y-3.5" aria-labelledby="ready-heading">
        <h2
          id="ready-heading"
          class="text-[13px] font-medium tracking-[0.08em] text-subtle-foreground uppercase"
        >
          Ready to study
        </h2>
        <ul class="subjects grid grid-cols-1 gap-4 sm:grid-cols-[repeat(auto-fill,minmax(280px,1fr))]" role="list">
          {#each ready as s (s.subject)}
            {@const leaves = s.leaves ?? 0}
            {@const mastered = s.leaves_mastered ?? 0}
            <li>
              <a
                href={pageURL(s.subject)}
                class="flex h-full flex-col gap-[18px] rounded-[14px] border border-border bg-card p-[22px] transition-colors hover:border-ring/40 hover:bg-accent/40 focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none"
              >
                <div class="flex items-start justify-between gap-3">
                  <div class="flex min-w-0 flex-col gap-1.5">
                    <span class="text-base leading-snug font-medium break-words text-foreground">
                      {s.title || s.subject}
                    </span>
                    {#if s.title && s.title !== s.subject}
                      <span class="font-mono text-xs text-subtle-foreground">{s.subject}</span>
                    {/if}
                  </div>
                  <MasteryRing
                    ratio={leaves > 0 ? mastered / leaves : 0}
                    tested={Boolean(s.last_test_at)}
                    label={(s.last_test_at ? "" : "Not tested yet, ") + mastered + " of " + leaves + " mastered"}
                  />
                </div>
                <!-- Icons stand for words that repeat on every card; each keeps its words for screen readers. -->
                <div class="flex flex-wrap gap-x-4 gap-y-1 text-[13px] text-muted-foreground tabular-nums">
                  {#if s.topics != null}
                    <span class="inline-flex items-center gap-1.5" title="Topics">
                      <Layers size={14} class="text-subtle-foreground" aria-hidden="true" />
                      {s.topics}<span class="sr-only">{s.topics === 1 ? " topic" : " topics"}</span>
                    </span>
                  {/if}
                  {#if s.leaves != null}
                    <span class="inline-flex items-center gap-1.5" title="Subtopics mastered">
                      <CircleCheck size={14} class="text-subtle-foreground" aria-hidden="true" />
                      {mastered}/{leaves}<span class="sr-only">{" mastered"}</span>
                    </span>
                  {/if}
                  {#if s.last_test_at}
                    <span class="inline-flex items-center gap-1.5" title="Last test">
                      <Clock size={14} class="text-subtle-foreground" aria-hidden="true" />
                      <span class="sr-only">{"Last test "}</span>{ago(s.last_test_at)}
                    </span>
                  {/if}
                </div>
              </a>
            </li>
          {/each}
        </ul>
      </section>
    {/if}

    {#if unmapped.length > 0}
      <section class="space-y-3.5" aria-labelledby="unmapped-heading">
        <h2
          id="unmapped-heading"
          class="text-[13px] font-medium tracking-[0.08em] text-subtle-foreground uppercase"
        >
          Indexed, no map yet
        </h2>
        {#if !runStore.available && unmapped.some((s) => !s.error && s.can_map)}
          <UnavailableAgentsNotice />
        {/if}
        <ul class="grid grid-cols-1 gap-4 sm:grid-cols-[repeat(auto-fill,minmax(280px,1fr))]" role="list">
          {#each unmapped as s (s.subject)}
            {@const queuedMap = runStore.queue.find((run) => run.kind === "map" && run.subject === s.subject)}
            {@const isMapping = mapping.has(s.subject)}
            {@const canLaunch = !s.error && !isMapping && s.can_map && runStore.available}
            <li
              class="flex h-full flex-col gap-4 rounded-[14px] border border-dashed border-ring/30 p-[22px]"
            >
              <div class="flex items-center justify-between gap-3">
                <a
                  href={pageURL(s.subject)}
                  class="min-w-0 text-base font-medium break-words text-foreground hover:underline"
                >
                  {s.title || s.subject}
                </a>
                {#if isMapping}
                  <Orb mode="mapping" size={32} label="Building the topic map" />
                {:else if queuedMap}
                  <span class="text-xs font-medium text-muted-foreground">Waiting</span>
                {:else if s.title && s.title !== s.subject}
                  <span class="font-mono text-xs text-subtle-foreground">{s.subject}</span>
                {/if}
              </div>
              {#if s.error}
                <p class="text-[13px] text-destructive" role="alert">{s.error}</p>
              {:else if isMapping}
                <p class="shimmer text-[13px]">Grouping pages into topics…</p>
              {:else}
                {@const failure = mapFailure(s.subject)}
                {#if failure}
                  <p class="text-[13px] text-destructive">Last map failed: {failure}</p>
                {/if}
                {#if !s.can_map}
                  <p class="text-xs text-muted-foreground">Index course materials to create a topic map.</p>
                {/if}
              {/if}
              {#if canLaunch || queuedMap}
                <div class="flex min-w-0 flex-wrap items-center gap-2">
                  {#if canLaunch}
                    <RunAction subject={s.subject} kind="map" label="Create topic map" scopeLabel={s.title || s.subject} />
                  {/if}
                  {#if queuedMap}
                    <Button
                      variant="outline"
                      size="icon"
                      aria-label={"Remove from queue for " + (s.title || s.subject)}
                      title="Remove from queue"
                      onclick={() => void runStore.remove(queuedMap.id)}
                    ><X size={16} aria-hidden="true" /></Button>
                  {/if}
                </div>
              {/if}
              {#if !s.error && !isMapping}
                <!-- Collapsed, not icon-only: over plain HTTP the copy falls back to selecting the visible prompt. -->
                <details class="group mt-auto">
                  <summary
                    class="inline-flex cursor-pointer list-none items-center gap-1 rounded-md text-xs text-muted-foreground hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none [&::-webkit-details-marker]:hidden"
                  >
                    <ChevronRight size={14} class="transition-transform group-open:rotate-90" aria-hidden="true" />
                    Or map it from your MCP host
                  </summary>
                  <div class="mt-2 space-y-2">
                    <CopyField text={"Map my " + s.subject + " course."} label="Copy prompt" />
                    <p class="text-xs text-subtle-foreground">
                      Needs <code class="font-mono">groundly skill install</code>.
                    </p>
                  </div>
                </details>
              {/if}
            </li>
          {/each}
        </ul>
      </section>
    {/if}
  {/if}
</div>
