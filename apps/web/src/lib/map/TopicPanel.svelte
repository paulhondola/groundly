<script lang="ts">
  import X from "@lucide/svelte/icons/x";
  import { Dialog } from "bits-ui";
  import { Button } from "#lib/components/ui/button/index.js";
  import type { TopicNode } from "#lib/map/filter.js";
  import { questionCount } from "#lib/map/questions.js";
  import { isPdf, materialHref } from "#lib/subjects/material.js";

  interface Props {
    subject: string;
    topic: TopicNode | undefined;
    /** Beside the map; otherwise a modal sheet over it. */
    wide: boolean;
    onclose: () => void;
    returnFocus: () => void;
  }

  let { subject, topic, wide, onclose, returnFocus }: Props = $props();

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
  <p class="text-sm text-muted-foreground">
    {#if shown.question_count === 0}
      No questions yet
    {:else}
      {questionCount(shown.question_count)}{shown.changed_question_count > 0
        ? `, ${shown.changed_question_count} from changed sources`
        : ""}
    {/if}
  </p>
  {#if shown.source_changed}
    <p class="text-sm text-muted-foreground">Ask your agent to update the map.</p>
  {/if}
  <ul class="flex flex-col divide-y divide-border border-t border-border" role="list" aria-label="Passages">
    {#each shown.sources as source, i (i)}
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
{/snippet}

{#if wide}
  {#if topic}
    <!-- svelte-ignore a11y_no_noninteractive_element_interactions -->
    <aside
      aria-labelledby="topic-panel-title"
      onkeydown={(event) => event.key === "Escape" && onclose()}
      class="sticky top-4 flex max-h-[calc(100dvh-2rem)] min-w-0 flex-[1_1_20rem] flex-col gap-3 overflow-y-auto rounded-xl border border-border p-4 [overflow-wrap:anywhere]"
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
