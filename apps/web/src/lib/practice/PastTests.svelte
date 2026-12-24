<script module lang="ts">
  import type { components } from "#lib/api/schema.js";

  export type Summary = components["schemas"]["AttemptSummary"];

  export function scope(attempt: Summary): string {
    if (attempt.scope_title !== null) return attempt.scope_title;
    return attempt.scope_topic_id === null ? "Whole course" : "Removed topic";
  }

  export function when(iso: string): string {
    return new Date(iso).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
  }
</script>

<script lang="ts">
  let { subject, attempts }: { subject: string; attempts: Summary[] } = $props();
</script>

{#if attempts.length > 0}
  <section aria-labelledby="past-tests" class="flex flex-col gap-2">
    <h2 id="past-tests" class="text-sm font-semibold">Past tests</h2>
    <ul class="flex flex-col divide-y divide-border rounded-xl border border-border bg-card" role="list">
      {#each attempts as attempt (attempt.id)}
        <li>
          <a
            href={`/s/${encodeURIComponent(subject)}/attempts/${attempt.id}`}
            class="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1 px-4 py-3 text-sm [overflow-wrap:anywhere] hover:bg-foreground/5 focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-foreground"
          >
            <span class="font-medium">{scope(attempt)}</span>
            <span class="text-muted-foreground">
              <time datetime={attempt.submitted_at}>{when(attempt.submitted_at)}</time>
            </span>
            <span>
              {attempt.score.correct} of {attempt.score.graded} correct{#if attempt.score.awaiting > 0},
                provisional, {attempt.score.awaiting} awaiting review{/if}
            </span>
          </a>
        </li>
      {/each}
    </ul>
  </section>
{/if}
