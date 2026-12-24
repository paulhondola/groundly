<script lang="ts">
  import { createQuery } from "@tanstack/svelte-query";
  import { UNREACHABLE } from "#lib/api/client.js";
  import { Button } from "#lib/components/ui/button/index.js";
  import { standingsQuery } from "#lib/courses/standings.js";
  import { questionCount } from "#lib/map/questions.js";
  import { progressQuery } from "#lib/practice/queries.js";
  import { unfinished } from "#lib/practice/session.svelte.js";

  let { subject }: { subject: string } = $props();

  const standings = createQuery(() => standingsQuery());
  const progress = createQuery(() => progressQuery(subject));

  const bank = $derived(standings.data?.subjects.find((s) => s.subject === subject)?.bank);
  const left = $derived(standings.isFetched ? unfinished(subject, bank) : null);
  // What was read stays while Core is gone; any other failure takes the card away.
  const next = $derived(
    standings.isFetched && (!progress.isError || progress.error.message === UNREACHABLE)
      ? progress.data?.study_next
      : null,
  );
  // A question whose source changed is left out of tests, so it doesn't wait.
  const count = $derived.by(() => {
    const topics = progress.data?.topics.flatMap((t) => [t, ...t.subtopics]);
    const topic = topics?.find((t) => t.id === next?.id);
    return topic ? topic.question_count - topic.changed_question_count : 0;
  });

  /** Whole days of this computer's calendar. */
  function ago(iso: string): string {
    const day = (d: Date) => Date.UTC(d.getFullYear(), d.getMonth(), d.getDate());
    const days = Math.max(0, (day(new Date()) - day(new Date(iso))) / 86_400_000);
    return new Intl.RelativeTimeFormat("en", { numeric: "auto" }).format(-days, "day");
  }

  const test = $derived(`/s/${encodeURIComponent(subject)}/test`);
</script>

{#snippet card(heading: string, title: string | null, line: string, href: string, action: string)}
  <section
    aria-labelledby="study-next-title"
    class="flex flex-wrap items-center justify-between gap-3 rounded-xl border bg-card p-4"
  >
    <div class="flex min-w-0 flex-col gap-1 text-sm [overflow-wrap:anywhere]">
      <h2 id="study-next-title" class="font-semibold">{heading}</h2>
      {#if title}<p class="text-base">{title}</p>{/if}
      <p class="text-muted-foreground">{line}</p>
    </div>
    <Button {href} size="sm">{action}</Button>
  </section>
{/snippet}

{#if left}
  {@render card(
    "Unfinished test",
    null,
    `${left.answered} of ${left.asked} answered. Closing this tab ends it.`,
    `${test}?n=${left.n}${left.topic === null ? "" : `&topic=${left.topic}`}`,
    "Continue",
  )}
{:else if next}
  {@render card(
    "Study next",
    next.title,
    next.last_practised_at
      ? `Last practised ${ago(next.last_practised_at)}`
      : `${questionCount(count)}, not practised yet`,
    `${test}?topic=${next.id}&n=10`,
    "Start a test",
  )}
{/if}
