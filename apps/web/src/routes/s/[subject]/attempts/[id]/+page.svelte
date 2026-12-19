<script lang="ts">
  import { createQuery } from "@tanstack/svelte-query";
  import { Button } from "#lib/components/ui/button/index.js";
  import AnswerCard from "#lib/practice/AnswerCard.svelte";
  import { masteryLabel, type TopicProgress } from "#lib/practice/mastery.js";
  import { attemptQuery } from "#lib/practice/queries.js";
  import type { PageProps } from "./$types.js";

  let { params }: PageProps = $props();
  const subject = $derived(params.subject);
  const mapHref = $derived(`/s/${encodeURIComponent(subject)}`);
  const valid = $derived(/^\d+$/.test(params.id));

  const result = createQuery(() => ({
    ...attemptQuery(params.subject, Number(params.id)),
    enabled: valid,
  }));

  // TanStack Query refetches when the tab is shown again, not when a visible window gets focus,
  // which is how a student comes back from the agent that grades the test.
  const refresh = () => void (valid && result.refetch());

  const topics = $derived(
    (result.data?.topics ?? []).flatMap((t): TopicProgress[] => [t, ...t.subtopics]),
  );
  const removed = $derived(
    result.data ? Math.max(0, result.data.drawn - result.data.answers.length) : 0,
  );
  const scope = $derived(
    result.data?.scope_title ??
      (result.data?.scope_topic_id == null ? "Whole course" : "Removed topic"),
  );
  const when = (iso: string) =>
    new Date(iso).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
</script>

<svelte:head>
  <title>Result · {subject} · Groundly</title>
</svelte:head>

<svelte:window onfocus={refresh} />

<main class="mx-auto flex max-w-3xl flex-col gap-6 p-4 md:p-8">
  <header class="flex flex-col gap-1 [overflow-wrap:anywhere]">
    <a href={mapHref} class="text-sm text-muted-foreground hover:text-foreground">← Back to {subject}</a>
    <h1 class="text-xl font-semibold">
      Test result{#if result.data}: {scope}{/if}
    </h1>
    {#if result.data}
      <p class="text-sm text-muted-foreground">
        <time datetime={result.data.submitted_at}>{when(result.data.submitted_at)}</time>
      </p>
    {/if}
  </header>

  {#if !valid}
    <div class="flex flex-col items-start gap-3" role="alert">
      <p>"{params.id}" isn't a test number. Open a past test from the map.</p>
      <Button href={mapHref} variant="outline">Back to the map</Button>
    </div>
  {:else if result.data}
    {@const data = result.data}
    <section aria-labelledby="score" class="flex flex-col gap-2 rounded-xl border border-border p-4">
      <h2 id="score" class="text-sm font-semibold">Score</h2>
      <p class="text-2xl font-semibold">{data.score.correct} of {data.score.graded} correct</p>
      {#if data.score.awaiting > 0}
        <p class="text-sm">
          This score is provisional: {data.score.awaiting}
          {data.score.awaiting === 1 ? "answer awaits" : "answers await"} review. Tell your agent:
          <code class="font-mono">grade my test</code>
        </p>
      {/if}
      {#if removed > 0}
        <p class="text-sm text-muted-foreground">
          {removed === 1 ? "1 question was" : `${removed} questions were`} removed before you submitted
          and isn't counted.
        </p>
      {/if}
    </section>

    {#if topics.length > 0}
      <section aria-labelledby="mastery" class="flex flex-col gap-2">
        <h2 id="mastery" class="text-sm font-semibold">Mastery of these topics</h2>
        <ul class="flex flex-col divide-y divide-border rounded-xl border border-border" role="list">
          {#each topics as topic (topic.id)}
            <li class="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1 px-4 py-3 text-sm [overflow-wrap:anywhere]">
              <span class="font-medium">{topic.title}</span>
              <span class="text-muted-foreground">{masteryLabel(topic) ?? "Not started"}</span>
            </li>
          {/each}
        </ul>
      </section>
    {/if}

    <section aria-labelledby="answers" class="flex flex-col gap-3">
      <h2 id="answers" class="text-sm font-semibold">Your answers</h2>
      {#each data.answers as answer, i (answer.answer_id)}
        <AnswerCard {subject} {answer} number={i + 1} />
      {/each}
    </section>
  {:else if result.error}
    <div class="flex flex-col items-start gap-3">
      <p class="text-destructive" role="alert">{result.error.message}</p>
      <div class="flex gap-2">
        <Button variant="outline" onclick={refresh}>Try again</Button>
        <Button href={mapHref} variant="outline">Back to the map</Button>
      </div>
    </div>
  {:else}
    <p class="text-muted-foreground">Loading the result…</p>
  {/if}
</main>
