<script lang="ts">
  import { createQuery, useQueryClient } from "@tanstack/svelte-query";
  import { tick, untrack } from "svelte";
  import { goto } from "$app/navigation";
  import { page } from "$app/state";
  import { api, unreached } from "#lib/api/client.js";
  import { errorCode, message } from "#lib/api/errors.js";
  import { Button } from "#lib/components/ui/button/index.js";
  import Question from "#lib/practice/Question.svelte";
  import { treeQuery } from "#lib/practice/queries.js";
  import {
    chars,
    clear,
    isAnswered,
    load,
    MAX_TEXT,
    newToken,
    save,
    shuffled,
    storageKey,
    submissionFor,
    type Answer,
    type Drawn,
    type StoredTest,
  } from "#lib/practice/session.svelte.js";
  import { down, type Failed, said, statusQuery } from "#lib/status/queries.js";
  import type { PageProps } from "./$types.js";

  let { params }: PageProps = $props();
  const subject = $derived(params.subject);
  const mapHref = $derived(`/s/${encodeURIComponent(subject)}`);

  const client = useQueryClient();
  const tree = createQuery(() => treeQuery(params.subject));

  // The link is checked here, in words for a student.
  const scope = $derived.by(() => {
    const query = page.url.searchParams;
    const rawN = query.get("n") ?? "10";
    const rawTopic = query.get("topic");
    if (![ "5", "10", "20"].includes(rawN)) {
      return { error: `"${rawN}" isn't a test length. A test has 5, 10 or 20 questions.`, n: 10, topic: null };
    }
    if (rawTopic !== null && !/^\d+$/.test(rawTopic)) {
      return { error: `"${rawTopic}" isn't a topic number. Open the test from a topic on the map.`, n: 10, topic: null };
    }
    return { error: null, n: Number(rawN), topic: rawTopic === null ? null : Number(rawTopic) };
  });
  const key = $derived(storageKey(subject, scope.topic));

  let test = $state<StoredTest | null>(null);
  let loading = $state(true);
  let empty = $state(false);
  // `lost` is set when Core wasn't reached: how many status reads had ended by then. Only such a
  // draw has a `read`, which says when its message stays quiet.
  let failure = $state<{
    text: string;
    retry: boolean;
    lost: number | null;
    read?: Failed;
  } | null>(null);
  let over = $state<{ text: string; code: string } | null>(null);
  let submitting = $state(false);
  let submitError = $state<string | null>(null);
  let checkingId = $state<number | null>(null);
  let problems = $state<Record<string, string>>({});
  let confirming = $state(false);
  let dialog = $state<HTMLDialogElement>();
  let generation = 0;

  const scopeTitle = $derived.by(() => {
    if (scope.topic === null) return null;
    const found = (tree.data?.topics ?? [])
      .flatMap((t) => [t, ...t.subtopics])
      .find((t) => t.id === scope.topic);
    return found?.title ?? null;
  });

  // Asked outside the query cache: a cached marker could belong to an earlier course of this name,
  // and the event stream cancels a query's read when it opens. Undefined when nobody can tell.
  async function bankNow(of: string): Promise<string | null | undefined> {
    try {
      const { data } = await api.GET("/api/progress");
      return data?.subjects.find((s) => s.subject === of)?.bank;
    } catch {
      return undefined;
    }
  }

  async function start(wanted: { n: number; topic: number | null }, storage: string) {
    const mine = ++generation;
    test = null;
    empty = false;
    failure = null;
    over = null;
    submitError = null;
    submitting = false;
    checkingId = null;
    problems = {};
    loading = true;
    const stored = load(storage, wanted.n, wanted.topic);
    if (stored) {
      const bank = await bankNow(subject);
      if (mine !== generation) return;
      // Core would refuse an earlier course's answers, so that test gives way to a new one.
      if (bank === undefined || bank === stored.bank) {
        test = stored;
        loading = false;
        return;
      }
    }
    try {
      const { data, error } = await api.GET("/api/subjects/{subject}/test", {
        params: {
          path: { subject },
          query: { n: wanted.n, ...(wanted.topic === null ? {} : { topic: wanted.topic }) },
        },
      });
      if (mine !== generation) return;
      if (error) {
        failure = { text: message(error, "could not draw a test"), retry: false, lost: null };
      } else if (!data.bank || data.questions.length === 0) {
        empty = true;
      } else {
        test = {
          n: wanted.n,
          bank: data.bank,
          token: newToken(),
          questions: data.questions.map((q) => ({ ...q, options: shuffled(q.options) })),
          answers: {},
          checks: {},
          current: 0,
        };
        save(storage, $state.snapshot(test), true);
      }
    } catch (error) {
      if (mine === generation) {
        const gone = unreached(error);
        failure = {
          text: message(error, "could not draw a test"),
          retry: true,
          lost: gone ? statusReads() : null,
          read: gone ? { error: error as Error, errorUpdatedAt: Date.now() } : undefined,
        };
      }
    }
    if (mine === generation) loading = false;
  }

  $effect(() => {
    if (scope.error) {
      loading = false;
      return;
    }
    const wanted = { n: scope.n, topic: scope.topic };
    const storage = key;
    redrawn = false;
    untrack(() => void start(wanted, storage));
    return () => { generation++; };
  });

  const coreStatus = createQuery(() => statusQuery(false));
  const quiet = $derived(!!failure?.read && said(failure.read, coreStatus.data) === null);
  const statusReads = () => client.getQueryState(["status"])?.dataUpdateCount ?? 0;
  let wasDown = false;
  let redrawn = false;

  // A test lost to a Core that was gone is drawn again: once when a status read made since then
  // succeeds, which also covers a restart too quick to be seen, and whenever Core is back. A draw
  // that keeps failing while Core answers isn't repeated without end.
  $effect(() => {
    void coreStatus.dataUpdatedAt;
    const read = coreStatus.data;
    untrack(() => {
      const back = wasDown && !down(read);
      wasDown = down(read);
      const lost = failure?.lost;
      if (lost === undefined || lost === null) return;
      const answered = read?.reached && !read.error && statusReads() > lost;
      if (back || (answered && !redrawn)) {
        redrawn = true;
        void start({ n: scope.n, topic: scope.topic }, key);
      }
    });
  });

  function persist() {
    if (test) save(key, $state.snapshot(test));
  }

  const current = $derived(test ? test.questions[test.current]! : null);
  const blank = (id: number): Answer => ({ selected: [], text: "" });
  const answerOf = (id: number): Answer => test?.answers[id] ?? blank(id);

  const answered = (id: number, kind: Drawn["kind"]) => isAnswered(kind, test?.answers[id]);

  function status(id: number, kind: Drawn["kind"]): string {
    const check = test?.checks[id];
    if (check) return check.correct ? "right" : "wrong";
    return answered(id, kind) ? "answered" : "no answer";
  }

  async function go(to: number) {
    if (!test || to < 0 || to >= test.questions.length) return;
    test.current = to;
    persist();
    await tick();
    document.getElementById("question-heading")?.focus();
  }

  function choose(position: number) {
    if (!test || !current || test.checks[current.id] || checkingId === current.id || test.submission) return;
    const a = answerOf(current.id);
    const selected =
      current.kind === "single"
        ? [position]
        : a.selected.includes(position)
          ? a.selected.filter((p) => p !== position)
          : [...a.selected, position];
    test.answers[current.id] = { ...a, selected };
    persist();
  }

  function write(text: string) {
    if (!test || !current || test.submission) return;
    test.answers[current.id] = { ...answerOf(current.id), text };
    persist();
  }

  // A test that can no longer be submitted: the stored copy goes and a new one is offered.
  function ended(error: unknown): boolean {
    const code = errorCode(error);
    if (code !== "bank_replaced" && code !== "nothing_left") return false;
    if (test) clear(key, test.token);
    test = null;
    over = { text: message(error, "this test is over"), code };
    return true;
  }

  async function check() {
    if (!test || !current || checkingId !== null || test.submission || test.checks[current.id]) return;
    const mine = generation;
    const { id } = current;
    const selected = answerOf(id).selected;
    checkingId = id;
    delete problems[id];
    try {
      const { data, error } = await api.POST("/api/subjects/{subject}/questions/{question_id}/check", {
        params: { path: { subject, question_id: id } },
        body: { bank: test.bank, selected },
      });
      if (mine !== generation) return;
      if (error) {
        if (!ended(error)) problems[id] = message(error, "could not check this answer");
      } else {
        test.checks[id] = data;
        persist();
      }
    } catch (error) {
      if (mine === generation) problems[id] = message(error, "could not check this answer");
    } finally {
      if (mine === generation) checkingId = null;
    }
  }

  const unanswered = $derived(
    test ? test.questions.flatMap((q, i) => (answered(q.id, q.kind) ? [] : [i + 1])) : [],
  );

  async function submit(confirmed = false) {
    if (!test || submitting || checkingId !== null) return;
    if (!test.submission) {
      const tooLong = test.questions.findIndex((q) => chars(answerOf(q.id).text) > MAX_TEXT);
      if (tooLong >= 0) {
        problems[test.questions[tooLong]!.id] = `Shorten this answer to at most ${MAX_TEXT} characters.`;
        await go(tooLong);
        return;
      }
      if (unanswered.length > 0 && !confirmed) {
        confirming = true;
        dialog?.showModal();
        return;
      }
      // The reply can be lost after Core commits. Keep the exact payload with the token and
      // freeze the answers so a retry (also after reloading) describes the same attempt.
      test.submission = submissionFor(test, scope.topic);
      persist();
    }
    submitting = true;
    submitError = null;
    const mine = generation;
    const body = $state.snapshot(test.submission);
    try {
      const { data, error } = await api.POST("/api/subjects/{subject}/attempts", {
        params: { path: { subject } },
        body,
      });
      if (!error) {
        for (const queryKey of [["subjects"], ["progress", subject], ["attempts", subject]])
          void client.invalidateQueries({ queryKey });
      }
      if (mine !== generation) return;
      if (error) {
        if (!ended(error)) submitError = message(error, "could not submit the test");
      } else {
        clear(key, body.token);
        await goto(`${mapHref}/attempts/${data.id}`);
      }
    } catch (error) {
      if (mine === generation) submitError = message(error, "could not submit the test");
    } finally {
      if (mine === generation) submitting = false;
    }
  }

  function stopConfirming() {
    confirming = false;
    if (dialog?.open) dialog.close();
  }

  function again() {
    redrawn = false;
    void start({ n: scope.n, topic: scope.topic }, key);
  }

  function onkeydown(event: KeyboardEvent) {
    if (!test || !current || confirming || event.defaultPrevented) return;
    if (event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
    const target = event.target as HTMLElement | null;
    if (target?.closest("textarea, input[type=text], [contenteditable]")) return;
    if (event.key === "ArrowLeft" || event.key === "ArrowRight") {
      if (target?.closest("[data-code]")) return;
      event.preventDefault();
      void go(test.current + (event.key === "ArrowRight" ? 1 : -1));
    } else if (/^[1-9]$/.test(event.key) && current.kind !== "open") {
      const option = current.options[Number(event.key) - 1];
      if (option) choose(option.position);
    }
  }

  const last = $derived(test ? test.current === test.questions.length - 1 : false);
  const heading = $derived(scopeTitle ?? (test || loading ? "" : ""));
</script>

<svelte:head>
  <title>Test · {subject} · Groundly</title>
</svelte:head>

<svelte:window {onkeydown} />

<main class="mx-auto flex max-w-3xl flex-col gap-6 p-4 md:p-8">
  <header class="flex flex-col gap-1 [overflow-wrap:anywhere]">
    <a href={mapHref} class="text-sm text-muted-foreground hover:text-foreground">← Back to {subject}</a>
    <h1 class="text-xl font-semibold">
      Test{#if scope.topic === null}: whole course{:else if heading}: {heading}{/if}
    </h1>
  </header>

  {#if scope.error}
    <div class="flex flex-col items-start gap-3" role="alert">
      <p>{scope.error}</p>
      <Button href={mapHref} variant="outline">Back to the map</Button>
    </div>
  {:else if loading}
    <p class="text-muted-foreground">Drawing your test…</p>
  {:else if failure && !quiet}
    <div class="flex flex-col items-start gap-3">
      <p class="text-destructive" role="alert">{failure.text}</p>
      <div class="flex gap-2">
        {#if failure.retry}<Button onclick={again}>Try again</Button>{/if}
        <Button href={mapHref} variant="outline">Back to the map</Button>
      </div>
    </div>
  {:else if over}
    <div class="flex flex-col items-start gap-3">
      <p role="alert">{over.text}</p>
      {#if over.code === "bank_replaced"}
        <Button href={mapHref}>Start a new test</Button>
      {:else}
        <Button onclick={again}>Start a new test</Button>
      {/if}
    </div>
  {:else if empty}
    <div class="flex flex-col items-start gap-3 text-sm [overflow-wrap:anywhere]">
      <p class="text-base font-medium">Nothing to test yet</p>
      <p>
        Tell your agent:
        <code class="font-mono">write questions on {scopeTitle ?? "<topic>"}</code>
      </p>
      <Button href={mapHref} variant="outline">Back to the map</Button>
    </div>
  {:else if test && current}
    <nav aria-label="Questions">
      <ol class="flex flex-wrap gap-2" role="list">
        {#each test.questions as q, i (q.id)}
          {@const state = status(q.id, q.kind)}
          <li>
            <button
              type="button"
              aria-current={i === test.current ? "step" : undefined}
              onclick={() => go(i)}
              class={[
                "flex h-9 min-w-9 items-center justify-center gap-1 rounded-md border px-2 text-sm focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-foreground",
                i === test.current ? "border-foreground font-semibold underline underline-offset-4" : "border-border",
                state === "no answer" ? "text-muted-foreground" : "bg-muted",
              ]}
            >
              <span class="sr-only">Question </span>{i + 1}
              <span class="sr-only">, {state}</span>
              <span aria-hidden="true">{state === "right" ? "✓" : state === "wrong" ? "✗" : state === "answered" ? "•" : ""}</span>
            </button>
          </li>
        {/each}
      </ol>
    </nav>

    <section aria-labelledby="question-heading" class="flex flex-col gap-4">
      <h2 id="question-heading" tabindex="-1" class="text-sm font-medium text-muted-foreground focus:outline-none">
        Question {test.current + 1} of {test.questions.length}
      </h2>
      {#key current.id}
        <Question
          {subject}
          question={current}
          answer={answerOf(current.id)}
          check={test.checks[current.id]}
          problem={problems[current.id]}
          checking={checkingId !== null}
          locked={checkingId === current.id || test.submission !== undefined}
          onchoose={choose}
          ontext={write}
          oncheck={check}
        />
      {/key}
    </section>

    <div class="flex flex-col gap-3">
      {#if submitError}
        <p class="text-destructive" role="alert">{submitError}</p>
      {/if}
      {#if test.submission && !submitting}
        <p class="text-sm text-muted-foreground">Submission is awaiting confirmation. Submit again to see your result.</p>
      {/if}
      <div class="flex flex-wrap items-center justify-between gap-2">
        <Button variant="outline" disabled={test.current === 0} onclick={() => go(test!.current - 1)}>
          Back
        </Button>
        {#if last}
          <Button disabled={submitting || checkingId !== null} onclick={() => submit()}>Submit</Button>
        {:else}
          <Button onclick={() => go(test!.current + 1)}>Next</Button>
        {/if}
      </div>
    </div>

    <dialog
      bind:this={dialog}
      aria-labelledby="confirm-title"
      onclose={() => (confirming = false)}
      class="m-auto w-[min(28rem,calc(100vw-2rem))] rounded-xl border border-border bg-card p-5 text-foreground backdrop:bg-black/40"
    >
      <h2 id="confirm-title" class="font-semibold">Submit with unanswered questions?</h2>
      <p class="mt-2 text-sm">
        {unanswered.length === 1
          ? `Question ${unanswered[0]} is unanswered`
          : `${unanswered.length} questions are unanswered (${unanswered.join(", ")})`}
        and will count as wrong.
      </p>
      <div class="mt-4 flex flex-wrap justify-end gap-2">
        <Button variant="outline" autofocus onclick={stopConfirming}>Cancel</Button>
        <Button
          disabled={submitting}
          onclick={() => {
            stopConfirming();
            void submit(true);
          }}>Submit anyway</Button
        >
      </div>
    </dialog>
  {/if}
</main>
