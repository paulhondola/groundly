<script lang="ts">
  import X from "@lucide/svelte/icons/x";
  import { Dialog } from "bits-ui";
  import { Button } from "#lib/components/ui/button/index.js";
  import type { TopicNode } from "#lib/map/filter.js";
  import { questionCount } from "#lib/map/questions.js";
  import { lengths, masteryLabel, type TopicProgress } from "#lib/practice/mastery.js";
  import RunButton from "#lib/runs/RunButton.svelte";
  import Passages from "#lib/subjects/Passages.svelte";

  interface Props {
    subject: string;
    topic: TopicNode | undefined;
    /** Absent while the progress loads or when it could not be read. */
    progress: TopicProgress | undefined;
    /** Beside the map; otherwise a modal sheet over it. */
    wide: boolean;
    onclose: () => void;
    returnFocus: () => void;
    /** The time kept before this opening, for the run strip. */
    opened?: string | null;
    /** Whether a new run may be offered: not while the course list can't be read. */
    offer: boolean;
  }

  let { subject, topic, progress, wide, onclose, returnFocus, opened, offer }: Props = $props();

  // Usable questions are the ones a test can draw; those from changed sources are left out.
  const usable = $derived(topic ? topic.question_count - topic.changed_question_count : 0);
  const offered = $derived(lengths(usable));
  let picked = $state<number | null>(null);
  const length = $derived(
    picked !== null && offered.includes(picked) ? picked : offered.includes(10) ? 10 : offered[0],
  );
  $effect.pre(() => {
    void topic?.id;
    picked = null;
  });

  function focusHeading(event: Event) {
    event.preventDefault();
    document.getElementById("topic-panel-title")?.focus();
  }
</script>

{#snippet content(shown: TopicNode)}
  <div class="flex items-start justify-between gap-3">
    <h2 id="topic-panel-title" tabindex="-1" class="min-w-0 pt-1 text-lg font-semibold focus:outline-none">
      {shown.title}
    </h2>
    <Button variant="ghost" size="icon" aria-label="Close panel" onclick={onclose}>
      <X aria-hidden="true" />
    </Button>
  </div>
  <p class="text-sm leading-relaxed">{shown.summary}</p>
  {#if progress}
    <p class="text-sm font-medium">{masteryLabel(progress) ?? "Not started"}</p>
  {/if}
  <p class="text-sm text-muted-foreground">
    {#if shown.question_count === 0}
      No questions yet
    {:else}
      {questionCount(shown.question_count)}{shown.changed_question_count > 0
        ? `, ${shown.changed_question_count} from changed sources, left out of tests`
        : ""}
    {/if}
  </p>
  {#if usable > 0}
    <div class="flex flex-nowrap items-center gap-2">
      <label for="test-length" class="text-sm whitespace-nowrap">Questions</label>
      <select
        id="test-length"
        value={length}
        onchange={(event) => (picked = Number(event.currentTarget.value))}
        class="h-9 min-w-0 rounded-md border border-input bg-card px-2 text-sm focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-foreground"
      >
        {#each offered as n (n)}
          <option value={n}>{n >= usable ? `All ${usable}` : n}</option>
        {/each}
      </select>
      <Button href={`/s/${encodeURIComponent(subject)}/test?topic=${shown.id}&n=${length}`}>
        Start test
      </Button>
    </div>
  {/if}
  {#key `${subject}/${shown.id}`}
    <RunButton
      {subject}
      {opened}
      flow="write"
      topicId={shown.id}
      {offer}
      label={shown.question_count > 0 ? "Write more questions" : "Write questions"}
      sentence={usable > 0 ? undefined : `write questions on ${shown.title}`}
    />
  {/key}
  {#if shown.source_changed}
    <p class="text-sm text-muted-foreground">Ask your agent to update the map.</p>
  {/if}
  <Passages {subject} sources={shown.sources} />
{/snippet}

{#if wide}
  {#if topic}
    <!-- svelte-ignore a11y_no_noninteractive_element_interactions -->
    <aside
      aria-labelledby="topic-panel-title"
      onkeydown={(event) => event.key === "Escape" && onclose()}
      class="sticky top-4 flex max-h-[calc(100dvh-2rem)] min-w-0 flex-[0_0_20rem] flex-col gap-3 overflow-y-auto rounded-xl border border-border bg-card p-4 [overflow-wrap:anywhere]"
    >
      {@render content(topic)}
    </aside>
  {/if}
{:else}
  <Dialog.Root open={topic !== undefined} onOpenChange={(open) => !open && onclose()}>
    <Dialog.Portal>
      <Dialog.Overlay class="fixed inset-0 z-40 bg-black/40" />
      <Dialog.Content
        aria-label={topic?.title}
        onOpenAutoFocus={focusHeading}
        onCloseAutoFocus={(event) => {
          event.preventDefault();
          returnFocus();
        }}
        class="fixed inset-x-0 bottom-0 z-50 flex max-h-[85dvh] flex-col gap-3 overflow-y-auto rounded-t-xl border-t border-border bg-background p-4 [overflow-wrap:anywhere] motion-safe:transition-transform motion-safe:duration-200 motion-safe:ease-out motion-safe:starting:translate-y-full"
      >
        {#if topic}
          {@render content(topic)}
        {/if}
      </Dialog.Content>
    </Dialog.Portal>
  </Dialog.Root>
{/if}
