<script lang="ts">
  import { createQuery } from "@tanstack/svelte-query";
  import { Button } from "#lib/components/ui/button/index.js";
  import AnswerCard from "#lib/practice/AnswerCard.svelte";
  import { masteryLabel } from "#lib/practice/mastery.js";
  import { attemptQuery, progressQuery } from "#lib/practice/queries.js";
  import RunButton from "#lib/runs/RunButton.svelte";
  import { down, said, statusSeen } from "#lib/status/queries.js";
  import type { PageProps } from "./$types.js";

  let { params }: PageProps = $props();
  const subject = $derived(params.subject);
  const mapHref = $derived(`/s/${encodeURIComponent(subject)}`);
  const valid = $derived(/^\d+$/.test(params.id));

  const result = createQuery(() => ({
    ...attemptQuery(params.subject, Number(params.id)),
    enabled: valid,
  }));
  // A grade run reviews every answer of the subject that waits, this test's and others'.
  const progress = createQuery(() => progressQuery(params.subject));

  // TanStack Query refetches when the tab is shown again, not when a visible window gets focus,
  // which is how a student comes back from the agent that grades the test.
  function refresh() {
    if (valid) void result.refetch();
    void progress.refetch();
  }

  const data = $derived(result.data && !("notFound" in result.data) ? result.data : undefined);
  const status = createQuery(() => statusSeen());
  const error = $derived(said(result, status.data) ??
    (result.data && "notFound" in result.data ? result.data.notFound : undefined));
  const topics = $derived(data?.topics ?? []);
  const removed = $derived(
    data ? Math.max(0, data.drawn - data.answers.length) : 0,
  );
  const scope = $derived(
    data?.scope_title ??
      (data?.scope_topic_id == null ? "Whole course" : "Removed topic"),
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
      Test result{#if data}: {scope}{/if}
    </h1>
    {#if data}
      <p class="text-sm text-muted-foreground">
        <time datetime={data.submitted_at}>{when(data.submitted_at)}</time>
      </p>
    {/if}
  </header>

  {#if !valid}
    <div class="flex flex-col items-start gap-3" role="alert">
      <p>"{params.id}" isn't a test number. Open a past test from the map.</p>
      <Button href={mapHref} variant="outline">Back to the map</Button>
    </div>
  {:else}
    {#if error}
      <div class="flex flex-col items-start gap-3">
        <p class="text-destructive" role="alert">{error}{#if data} Showing the last loaded result.{/if}</p>
        <div class="flex gap-2">
          <Button variant="outline" onclick={refresh}>Try again</Button>
          {#if !data}<Button href={mapHref} variant="outline">Back to the map</Button>{/if}
        </div>
      </div>
    {/if}
    {#if data}
      <section aria-labelledby="score" class="flex flex-col gap-2 rounded-xl border border-border bg-card p-4">
        <h2 id="score" class="text-sm font-semibold">Score</h2>
        <p class="text-2xl font-semibold">{data.score.correct} of {data.score.graded} correct</p>
        {#if data.score.awaiting > 0}
          <p class="text-sm">
            This score is provisional: {data.score.awaiting}
            {data.score.awaiting === 1 ? "answer awaits" : "answers await"} review.
          </p>
        {/if}
        {#key subject}
          <RunButton
            {subject}
            flow="grade"
            offer={(progress.data?.awaiting_review ?? 0) > 0 || data.score.awaiting > 0}
            label="Grade now"
            sentence={data.score.awaiting > 0 ? "grade my test" : undefined}
          />
        {/key}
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
          <ul class="flex flex-col divide-y divide-border rounded-xl border border-border bg-card" role="list">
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
    {:else if !error && !result.isError && !down(status.data)}
      <p class="text-muted-foreground">Loading the result…</p>
    {/if}
  {/if}
</main>
