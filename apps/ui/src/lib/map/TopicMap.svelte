<script lang="ts">
  import ChevronRight from "@lucide/svelte/icons/chevron-right";
  import { Input } from "#lib/components/ui/input/index.js";
  import { filterTopics, type TopicNode } from "#lib/map/filter.js";
  import { questionCount } from "#lib/map/questions.js";
  import { masteryLabel, type TopicProgress } from "#lib/practice/mastery.js";

  let {
    topics,
    selectedId,
    progress,
    onselect,
  }: {
    topics: TopicNode[];
    selectedId: number | null;
    /** Mastery by topic id; empty while the progress loads or when it could not be read. */
    progress: Map<number, TopicProgress>;
    onselect: (id: number) => void;
  } = $props();

  let query = $state("");
  const visible = $derived(filterTopics(topics, query));
</script>

{#snippet marks(topic: TopicNode, selected: boolean)}
  {@const mastery = progress.has(topic.id) ? masteryLabel(progress.get(topic.id)!) : null}
  {@const tone = selected ? "text-foreground" : "text-muted-foreground"}
  {#if mastery}
    <span class={["text-xs font-normal", tone]}>{mastery}</span>
  {/if}
  {#if topic.question_count > 0}
    <span class={["text-xs font-normal", tone]}>{questionCount(topic.question_count)}</span>
  {/if}
  {#if topic.source_changed}
    <span class={["rounded border border-border px-1 text-xs font-normal", tone]}>source changed</span>
  {/if}
{/snippet}

<div class="flex flex-col gap-3">
  <Input
    id="topic-filter"
    type="search"
    bind:value={query}
    aria-label="Filter topics"
    placeholder="Filter topics or summaries"
  />
  {#if visible.length === 0}
    <p class="text-sm text-muted-foreground" role="status">No topics match</p>
  {:else}
    <!-- role="list": Safari drops list semantics from list-style: none -->
    <ul class="flex flex-col gap-3" role="list">
      {#each visible as topic (topic.id)}
        <li
          class={[
            "flex flex-col gap-3 rounded-xl border border-border bg-card p-4 [overflow-wrap:anywhere]",
            selectedId === topic.id && "border-foreground bg-foreground/5",
          ]}
        >
          <h2>
            <button
              type="button"
              id={`topic-${topic.id}`}
              aria-pressed={selectedId === topic.id}
              onclick={() => onselect(topic.id)}
              class="flex min-h-9 w-full flex-wrap items-center justify-between gap-2 rounded-lg border border-border bg-background px-3 py-1.5 text-left font-medium hover:bg-foreground/5 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-foreground aria-pressed:border-foreground aria-pressed:bg-foreground/10"
            >
              <span class="flex items-center gap-1.5">
                {#if selectedId === topic.id}<ChevronRight class="size-4 shrink-0" aria-hidden="true" />{/if}
                {topic.title}
              </span>
              <span class="flex flex-wrap items-center gap-2">{@render marks(topic, selectedId === topic.id)}</span>
            </button>
          </h2>
          {#if topic.subtopics.length > 0}
            <ul class="flex flex-wrap gap-2" role="list" aria-label={`Subtopics of ${topic.title}`}>
              {#each topic.subtopics as sub (sub.id)}
                <li class="max-w-full">
                  <button
                    type="button"
                    id={`topic-${sub.id}`}
                    aria-pressed={selectedId === sub.id}
                    onclick={() => onselect(sub.id)}
                    class="inline-flex min-h-9 max-w-full flex-wrap items-center gap-2 rounded-lg border border-border bg-background px-3 py-1.5 text-left text-sm hover:bg-foreground/5 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-foreground aria-pressed:border-foreground aria-pressed:bg-foreground/10"
                  >
                    {#if selectedId === sub.id}<ChevronRight class="size-4 shrink-0" aria-hidden="true" />{/if}
                    <span>{sub.title}</span>
                    {@render marks(sub, selectedId === sub.id)}
                  </button>
                </li>
              {/each}
            </ul>
          {/if}
        </li>
      {/each}
    </ul>
  {/if}
</div>
