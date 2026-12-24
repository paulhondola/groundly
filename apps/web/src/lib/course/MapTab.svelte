<script lang="ts">
  import { tick } from "svelte";
  import StudyNext from "#lib/course/StudyNext.svelte";
  import type { JobInfo } from "#lib/jobs/queries.js";
  import type { TopicNode } from "#lib/map/filter.js";
  import TopicMap from "#lib/map/TopicMap.svelte";
  import TopicPanel from "#lib/map/TopicPanel.svelte";
  import type { TopicProgress } from "#lib/practice/mastery.js";
  import RunButton from "#lib/runs/RunButton.svelte";
  import RunStrip from "#lib/runs/RunStrip.svelte";

  interface Props {
    subject: string;
    opened: string | null;
    /** Undefined until the map was read. */
    topics: TopicNode[] | undefined;
    pending: boolean;
    mapFailed: boolean;
    /** Core's word that there is indexed material; undefined while that is unknown. */
    indexed: boolean | undefined;
    listFailed: boolean;
    /** The course's strips, one for each chore and topic. */
    strips: JobInfo[];
    mastery: Map<number, TopicProgress>;
    /** Kept by the page, so it survives a change of tab. */
    selectedId: number | null;
    /** Whether the panel has room beside the map. */
    beside: boolean;
  }

  let {
    subject,
    opened,
    topics,
    pending,
    mapFailed,
    indexed,
    listFailed,
    strips,
    mastery,
    selectedId = $bindable(),
    beside,
  }: Props = $props();

  const all = $derived((topics ?? []).flatMap((t) => [t, ...t.subtopics]));
  const selected = $derived(all.find((t) => t.id === selectedId));
  // A write run of a topic that isn't open shows above the topics, so it can always be found.
  const above = $derived(
    strips.filter(
      (run) => run.run?.flow === "write" && run.run.topic_id !== null && run.run.topic_id !== selected?.id,
    ),
  );
  // No title until the map was read: only then can a topic be said to be gone.
  const titleOf = (id: number) =>
    topics && (all.find((t) => t.id === id)?.title ?? "Removed topic");

  let lastId: number | null = null;

  async function select(id: number) {
    selectedId = lastId = id;
    if (!beside) return; // the sheet focuses its own heading when it opens
    await tick();
    document.getElementById("topic-panel-title")?.focus();
  }

  function focusTopic() {
    (
      document.getElementById(`topic-${lastId}`) ?? document.getElementById("topic-filter")
    )?.focus();
  }

  async function close() {
    lastId = selectedId;
    selectedId = null;
    if (!beside) return; // the sheet returns focus once it has released it
    await tick();
    focusTopic();
  }

  // A new map may not have the open topic.
  $effect(() => {
    if (selectedId !== null && topics && !selected) void close();
  });
</script>

<div class="flex items-start gap-4 lg:gap-6">
  <div class="flex min-w-0 flex-1 flex-col gap-3">
    <RunButton
      {subject}
      {opened}
      flow="map"
      offer={indexed === true && !listFailed && !mapFailed && topics?.length === 0}
      label="Create topic map"
      sentence={`map my ${subject} course`}
    />
    {#each above as run (`${subject}/${run.run?.topic_id}`)}
      <div
        tabindex="-1"
        data-run-host
        role="status"
        aria-live="polite"
        aria-label={`Question run for ${subject}`}
        class="rounded-md text-sm [overflow-wrap:anywhere] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-foreground"
      >
        <RunStrip {subject} {run} title={titleOf(run.run!.topic_id!)} />
      </div>
    {/each}
    <StudyNext {subject} />
    {#if pending}
      <p class="text-muted-foreground">Loading…</p>
    {:else if topics?.length === 0 && indexed === false && !listFailed}
      <div class="flex flex-col items-start gap-2 rounded-xl border border-border bg-card p-6 text-sm">
        <p>The files have to be read first.</p>
        <a href="?tab=material" class="underline underline-offset-4 hover:opacity-75">Go to Material</a>
      </div>
    {:else if topics && topics.length > 0}
      <TopicMap {topics} {selectedId} progress={mastery} onselect={select} />
    {/if}
  </div>
  <TopicPanel
    {subject}
    {opened}
    offer={!listFailed}
    topic={selected}
    progress={selected ? mastery.get(selected.id) : undefined}
    wide={beside}
    onclose={close}
    returnFocus={focusTopic}
  />
</div>
