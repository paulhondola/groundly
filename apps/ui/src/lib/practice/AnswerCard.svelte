<script lang="ts">
  import Passages from "#lib/subjects/Passages.svelte";
  import type { components } from "#lib/api/schema.js";

  type Result = components["schemas"]["AnswerResult"];

  let { subject, answer, number }: { subject: string; answer: Result; number: number } = $props();

  const outcome = $derived(
    {
      correct: "Correct",
      wrong: "Wrong",
      awaiting: "Awaiting review",
      unreviewable: "Cannot be reviewed",
    }[answer.state],
  );
  const open = $derived(answer.kind === "open");
  const unanswered = $derived(
    open ? (answer.text ?? "").trim() === "" : (answer.selected ?? []).length === 0,
  );
</script>

<article
  aria-labelledby={`answer-${answer.answer_id}`}
  class="flex min-w-0 flex-col gap-3 rounded-xl border border-border bg-card p-4 [overflow-wrap:anywhere]"
>
  <header class="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
    <h3 id={`answer-${answer.answer_id}`} class="text-sm font-semibold">
      Question {number}
      <span class="font-normal text-muted-foreground">· id {answer.question_id}</span>
    </h3>
    <p class="text-sm font-medium">
      {#if answer.removed}Question removed. Outcome: {outcome.toLowerCase()}{:else}{outcome}{/if}
    </p>
  </header>

  {#if answer.removed}
    <p class="text-sm text-muted-foreground">
      This question was removed, so its text and sources are gone. Your answer and its outcome stay.
    </p>
  {:else}
    <p class="leading-relaxed whitespace-pre-wrap">{answer.stem}</p>
    {#if answer.code}
      <!-- svelte-ignore a11y_no_noninteractive_tabindex -->
      <pre
        tabindex="0"
        role="region"
        aria-label="Code"
        class="max-w-full overflow-x-auto rounded-md border border-border bg-muted p-3 font-mono text-sm focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-foreground"><code>{answer.code}</code></pre>
    {/if}
  {/if}

  {#if unanswered}
    <p class="text-sm font-medium">You left this unanswered.</p>
  {/if}

  {#if !open && answer.options.length > 0}
    <ul class="flex flex-col gap-2" role="list" aria-label="Options">
      {#each answer.options as option (option.position)}
        <li class="rounded-md border border-border p-3 text-sm whitespace-pre-wrap">
          {option.text}
          {#if option.correct}<strong class="ml-2 font-medium">Correct answer</strong>{/if}
          {#if answer.selected?.includes(option.position)}
            <span class="ml-2 text-muted-foreground">Your choice</span>
          {/if}
        </li>
      {/each}
    </ul>
  {:else if !open && !unanswered}
    <p class="text-sm">You chose {answer.selected?.length === 1 ? "one option" : `${answer.selected?.length} options`}.</p>
  {/if}

  {#if open && !unanswered}
    <div class="flex flex-col gap-1">
      <p class="text-xs font-medium text-muted-foreground">Your answer</p>
      <p class="text-sm whitespace-pre-wrap">{answer.text}</p>
    </div>
  {/if}
  {#if answer.reference_answer}
    <div class="flex flex-col gap-1">
      <p class="text-xs font-medium text-muted-foreground">Reference answer</p>
      <p class="text-sm whitespace-pre-wrap">{answer.reference_answer}</p>
    </div>
  {/if}
  {#if answer.comment}
    <div class="flex flex-col gap-1">
      <p class="text-xs font-medium text-muted-foreground">Comment from your agent</p>
      <p class="text-sm whitespace-pre-wrap">{answer.comment}</p>
    </div>
  {/if}

  {#if answer.sources.length > 0}
    <details class="group">
      <summary
        class="cursor-pointer text-sm underline underline-offset-4 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-foreground"
        >Passages ({answer.sources.length})</summary
      >
      <div class="mt-2"><Passages {subject} sources={answer.sources} /></div>
    </details>
  {/if}
</article>
