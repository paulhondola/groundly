<script lang="ts">
  import PastTests, { scope, type Summary, when } from "#lib/practice/PastTests.svelte";
  import RunButton from "#lib/runs/RunButton.svelte";

  interface Props {
    subject: string;
    opened: string | null;
    /** How many written answers wait for a grade. */
    waiting: number;
    /** Undefined until the past tests were read. */
    attempts: Summary[] | undefined;
  }

  let { subject, opened, waiting, attempts }: Props = $props();

  const holding = $derived((attempts ?? []).filter((a) => a.score.awaiting > 0));
  const offer = $derived(waiting > 0 || holding.length > 0);
</script>

{#if waiting > 0}
  <section aria-labelledby="waiting" class="flex flex-col gap-2 text-sm">
    <h2 id="waiting" class="font-semibold">
      {waiting} {waiting === 1 ? "answer" : "answers"} not graded yet
    </h2>
    {#if holding.length > 0}
      <ul class="flex flex-col divide-y divide-border rounded-xl border border-border bg-card" role="list">
        {#each holding as attempt (attempt.id)}
          <li>
            <a
              href={`/s/${encodeURIComponent(subject)}/attempts/${attempt.id}`}
              class="flex flex-wrap justify-between gap-x-4 gap-y-1 px-4 py-3 [overflow-wrap:anywhere] hover:bg-foreground/5 focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-foreground"
            >
              <span class="font-medium">{scope(attempt)}, {when(attempt.submitted_at)}</span>
              <span>{attempt.score.awaiting} to grade</span>
            </a>
          </li>
        {/each}
      </ul>
    {/if}
  </section>
{/if}
<RunButton {subject} {opened} flow="grade" {offer} label="Grade now" sentence="grade my test" />
{#if attempts?.length === 0}
  <p class="text-sm text-muted-foreground">Tests you take show up here.</p>
{:else if attempts}
  <PastTests {subject} {attempts} />
{/if}
