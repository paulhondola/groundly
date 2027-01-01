<script lang="ts">
  import { Button } from "#lib/components/ui/button/index.js";
  import Passages from "#lib/subjects/Passages.svelte";
  import { chars, MAX_TEXT, type Answer, type Check, type Drawn } from "./session.svelte.js";

  interface Props {
    subject: string;
    question: Drawn;
    answer: Answer;
    check: Check | undefined;
    problem: string | undefined;
    checking: boolean;
    locked: boolean;
    onchoose: (position: number) => void;
    ontext: (text: string) => void;
    oncheck: () => void;
  }

  let { subject, question, answer, check, problem, checking, locked, onchoose, ontext, oncheck }: Props =
    $props();

  const choice = $derived(question.kind !== "open");
  const length = $derived(chars(answer.text));
</script>

<div class="flex min-w-0 flex-col gap-4 [overflow-wrap:anywhere]">
  <p class="text-base leading-relaxed whitespace-pre-wrap">{question.stem}</p>
  {#if question.code}
    <!-- svelte-ignore a11y_no_noninteractive_tabindex -->
    <pre
      tabindex="0"
      role="region"
      aria-label="Code"
      data-code
      class="max-w-full overflow-x-auto rounded-md border border-border bg-muted p-3 font-mono text-sm focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-foreground"><code>{question.code}</code></pre>
  {/if}

  {#if choice}
    <fieldset class="flex min-w-0 flex-col gap-2" disabled={locked || check !== undefined}>
      <legend class="mb-2 text-sm text-muted-foreground">
        {question.kind === "single" ? "Choose one answer." : "Choose every answer that applies."}
        Press a number to choose.
      </legend>
      {#each question.options as option, i (option.position)}
        {@const chosen = answer.selected.includes(option.position)}
        {@const right = check?.key.includes(option.position)}
        <label
          class="flex cursor-pointer items-start gap-3 rounded-md border border-border bg-card p-3 text-sm has-[:checked]:border-foreground has-[:disabled]:cursor-default has-[:focus-visible]:outline-2 has-[:focus-visible]:outline-offset-2 has-[:focus-visible]:outline-foreground"
        >
          <input
            type={question.kind === "single" ? "radio" : "checkbox"}
            name={`question-${question.id}`}
            class="mt-1 shrink-0"
            checked={chosen}
            onchange={() => onchoose(option.position)}
          />
          <span class="min-w-0 flex-1">
            <span class="text-muted-foreground">{i + 1}.</span>
            <span class="whitespace-pre-wrap">{option.text}</span>
            {#if check}
              {#if right}<strong class="ml-2 font-medium">Correct answer</strong>{/if}
              {#if chosen}<span class="ml-2 text-muted-foreground">Your choice</span>{/if}
            {/if}
          </span>
        </label>
      {/each}
    </fieldset>
    {#if check}
      <div class="flex flex-col gap-2" role="status">
        <p class="font-medium">{check.correct ? "Right." : "Wrong."}</p>
        <Passages {subject} sources={check.sources} />
      </div>
    {:else}
      <div>
        <Button
          variant="outline"
          disabled={answer.selected.length === 0 || checking || locked}
          onclick={oncheck}>Check</Button
        >
      </div>
    {/if}
  {:else}
    <div class="flex flex-col gap-1">
      <label for={`text-${question.id}`} class="text-sm text-muted-foreground">
        Write your answer. Your agent grades it afterwards.
      </label>
      <textarea
        id={`text-${question.id}`}
        rows="8"
        value={answer.text}
        disabled={locked}
        oninput={(event) => ontext(event.currentTarget.value)}
        aria-describedby={`count-${question.id}`}
        class="w-full rounded-md border border-input bg-card p-3 text-sm focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-foreground"
      ></textarea>
      <p
        id={`count-${question.id}`}
        class={["text-xs", length > MAX_TEXT ? "text-destructive" : "text-muted-foreground"]}
      >
        {length} of {MAX_TEXT} characters{length > MAX_TEXT ? " — too long to submit" : ""}
      </p>
    </div>
  {/if}
  {#if problem}
    <p class="text-destructive" role="alert">{problem}</p>
  {/if}
</div>
