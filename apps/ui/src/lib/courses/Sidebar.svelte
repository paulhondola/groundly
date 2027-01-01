<script lang="ts">
  import { createQuery, useQueryClient } from "@tanstack/svelte-query";
  import PanelLeftClose from "@lucide/svelte/icons/panel-left-close";
  import PanelLeftOpen from "@lucide/svelte/icons/panel-left-open";
  import Plus from "@lucide/svelte/icons/plus";
  import Settings from "@lucide/svelte/icons/settings";
  import { Dialog } from "bits-ui";
  import { tick } from "svelte";
  import { MediaQuery } from "svelte/reactivity";
  import { page } from "$app/state";
  import { api, UNREACHABLE } from "#lib/api/client.js";
  import { message } from "#lib/api/errors.js";
  import { Button } from "#lib/components/ui/button/index.js";
  import AddCourse from "#lib/courses/AddCourse.svelte";
  import CourseRow from "#lib/courses/CourseRow.svelte";
  import { importLine, jobsOf, lineOf, newImports } from "#lib/courses/line.js";
  import { seenAt } from "#lib/courses/seen.svelte.js";
  import { standingsQuery } from "#lib/courses/standings.js";
  import { endedBadly, FINISHED, type JobInfo, jobsQuery } from "#lib/jobs/queries.js";
  import { said, statusSeen } from "#lib/status/queries.js";
  import StatusGroup from "#lib/status/StatusGroup.svelte";
  import { unfinished } from "#lib/practice/session.svelte.js";
  import { read, write } from "#lib/storage.js";
  import { subjectsQuery } from "#lib/subjects/queries.js";

  /** The phone's list at `/`: the same rows as the whole page, with nothing to fold. */
  let { list = false }: { list?: boolean } = $props();

  const client = useQueryClient();
  const subjects = createQuery(() => subjectsQuery());
  const standings = createQuery(() => standingsQuery());
  const jobs = createQuery(() => jobsQuery());
  const status = createQuery(() => statusSeen());
  const unlisted = $derived(said(subjects, status.data));

  const onTest = $derived(page.route.id === "/s/[subject]/test");
  const roomy = new MediaQuery("min-width: 1100px");
  // In a narrow window and during a test it starts folded, and opening it lays it over the page.
  const docked = $derived(roomy.current && !onTest);
  const KEY = "groundly:sidebar";
  let choice = $state(read(KEY));
  let over = $state(false);
  const folded = $derived(!list && !over && (!docked || choice === "folded"));
  const overlaid = $derived(!list && over);

  // The overlay lasts until the student leaves the page; another tab is the same page.
  const path = $derived(page.url.pathname);
  $effect(() => {
    void [path, docked];
    over = false;
  });

  let toggle = $state<HTMLElement | null>(null);

  async function fold(next: boolean) {
    if (docked && !over) {
      choice = next ? "folded" : "open";
      write(KEY, choice);
    } else {
      over = !next;
    }
    await tick();
    toggle?.focus();
  }

  let adding = $state(false);
  let openings = $state(0);

  function add() {
    openings++;
    adding = true;
  }

  // A reply that comes after the dialog was opened again leaves it alone.
  const closing = (opening: number) => () => {
    if (opening === openings) adding = false;
  };

  function onkeydown(event: KeyboardEvent) {
    // A dialog over the sidebar takes its own Escape.
    if (event.key === "Escape" && overlaid && !adding && !event.defaultPrevented) void fold(true);
  }

  const isOpen = (name: string) =>
    page.route.id === "/s/[subject]" && page.params.subject === name;

  const rows = $derived.by(() => {
    const found = subjects.data;
    if (!found) return [];
    const all = jobs.data?.jobs ?? [];
    const courses = [
      ...found.subjects.map((course) => ({ name: course.name, course })),
      ...found.broken.map((b) => ({ name: b.name, course: undefined })),
    ].map(({ name, course }) => {
      const standing = standings.data?.subjects.find((s) => s.subject === name);
      const own = jobsOf(name, found, all);
      return {
        name,
        title: course?.title,
        current: page.params.subject === name,
        mastered: standing?.topics ? standing.mastered / standing.topics : 0,
        jobs: own,
        line: lineOf({
          name,
          course,
          brokenCourse: !course,
          standing,
          brokenStanding: !!standings.data?.broken.some((b) => b.name === name),
          ready: jobs.data !== undefined && standings.data !== undefined,
          jobs: own,
          seen: seenAt(name),
          open: isOpen(name),
          unfinished: standings.isFetched ? unfinished(name, standing?.bank) : null,
        }),
      };
    });
    // A failure that was opened goes with its page.
    const unseen = ({ subject, finished_at }: JobInfo) => {
      const seen = seenAt(subject);
      return seen === null || seen < (finished_at ?? "");
    };
    const imports = newImports(found, all, subjects.dataUpdatedAt)
      .filter((job) => !endedBadly(job) || isOpen(job.subject) || unseen(job))
      .map((job) => ({
        name: job.subject,
        title: undefined,
        current: page.params.subject === job.subject,
        mastered: 0,
        jobs: [job],
        line: importLine(job),
      }));
    return [...courses, ...imports];
  });

  // Why Core refused to stop a job, shown under its row until the job ends or is pressed again.
  let refusals = $state<Record<number, string>>({});
  const refusedOf = (own: JobInfo[]) =>
    own.map((j) => (FINISHED.has(j.state) ? undefined : refusals[j.id])).find(Boolean) ?? null;

  async function stop(id: number) {
    delete refusals[id];
    let text: string | null = null;
    try {
      const { error } = await api.POST("/api/jobs/{job_id}/cancel", {
        params: { path: { job_id: id } },
        body: {},
      });
      if (error) text = message(error, `could not stop job ${id}`);
    } catch {
      text = UNREACHABLE;
    }
    await client.invalidateQueries({ queryKey: ["jobs"], exact: true });
    if (text) refusals[id] = text;
  }

  // The name of an import sent from the phone's empty list. That form goes when the first row
  // appears, so the row takes the focus, unless the student has put it elsewhere.
  let sent = $state<string | null>(null);
  let nav = $state<HTMLElement>();
  $effect(() => {
    if (sent === null || !rows.some((r) => r.name === sent)) return;
    const href = `/s/${encodeURIComponent(sent)}`;
    sent = null;
    if (document.activeElement === document.body) {
      nav?.querySelector<HTMLElement>(`a[href="${href}"]`)?.focus();
    }
  });
</script>

<svelte:window {onkeydown} />

{#snippet mark()}
  <img src="/groundly-mark-light.svg" alt="" class="size-6 shrink-0 dark:hidden" />
  <img src="/groundly-mark-dark.svg" alt="" class="hidden size-6 shrink-0 dark:block" />
{/snippet}

<!-- Laid over the page, the sidebar leaves the strip's width behind it, so nothing moves. -->
{#if overlaid}
  <div class="w-[72px] shrink-0"></div>
  <div aria-hidden="true" class="fixed inset-0 z-30 bg-black/40" onclick={() => fold(true)}></div>
{/if}

<nav
  bind:this={nav}
  aria-label="Courses"
  class={[
    "flex flex-col gap-3",
    list
      ? "min-h-dvh p-4"
      : [
          "h-dvh shrink-0 overflow-y-auto border-r border-border bg-sidebar",
          folded ? "sticky top-0 w-[72px] px-1.5 py-3" : "w-64 p-3",
          overlaid ? "fixed top-0 left-0 z-30 shadow-xl" : !folded && "sticky top-0",
        ],
  ]}
>
  <div class={["flex items-center gap-2", folded ? "flex-col" : "px-1"]}>
    {@render mark()}
    {#if !folded}
      <svelte:element this={list ? "h1" : "span"} class="font-semibold">Groundly</svelte:element>
    {/if}
    {#if !list}
      <!-- One button for both states, so it keeps the focus. -->
      <Button
        bind:ref={toggle}
        variant="ghost"
        size="icon-sm"
        class={folded ? "" : "ml-auto"}
        aria-label={folded ? "Open the sidebar" : "Fold the sidebar"}
        onclick={() => fold(!folded)}
      >
        {#if folded}<PanelLeftOpen />{:else}<PanelLeftClose />{/if}
      </Button>
    {/if}
  </div>

  {#if !folded}
    <div class="flex items-center justify-between px-1">
      <h2 class="text-sm font-semibold text-muted-foreground">Courses</h2>
      <Button variant="ghost" size="icon-sm" aria-label="Add a course" onclick={add}>
        <Plus />
      </Button>
    </div>
  {/if}

  {#if !subjects.data && subjects.isError}
    {#if !folded && unlisted}
      <div class="flex flex-col items-start gap-2 px-1 text-sm [overflow-wrap:anywhere]">
        <p class="text-destructive">{unlisted}</p>
        <Button variant="outline" size="sm" onclick={() => subjects.refetch()}>Try again</Button>
      </div>
    {/if}
  {:else if list && subjects.data && rows.length === 0}
    <AddCourse onqueued={(name) => (sent = name)} />
  {:else}
    <ul class="flex flex-col gap-0.5">
      {#each rows as { jobs: own, ...row } (row.name)}
        <CourseRow
          {...row}
          {folded}
          still={onTest}
          refused={refusedOf(own)}
          onstop={stop}
        />
      {/each}
    </ul>
  {/if}

  <div class="mt-auto flex shrink-0 flex-col gap-1">
    <!-- Opened from the strip it lies over the page, for the moment: the choice stays. -->
    <StatusGroup {folded} onunfold={() => (over = true)} />
    <a
      href="/settings"
      aria-current={page.route.id === "/settings" ? "page" : undefined}
      aria-label={folded ? "Settings" : undefined}
      title={folded ? "Settings" : undefined}
      class={[
        "flex shrink-0 items-center gap-2.5 rounded-md py-2 text-sm hover:bg-accent focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ring aria-[current=page]:bg-border",
        folded ? "justify-center" : "px-3",
      ]}
    >
      <Settings aria-hidden="true" class="size-4" />
      {#if !folded}Settings{/if}
    </a>
  </div>
</nav>

<Dialog.Root bind:open={adding}>
  <Dialog.Portal>
    <Dialog.Overlay class="fixed inset-0 z-40 bg-black/40" />
    <Dialog.Content
      class="fixed top-1/2 left-1/2 z-50 flex max-h-[85dvh] w-[min(32rem,calc(100vw-2rem))] -translate-x-1/2 -translate-y-1/2 flex-col gap-3 overflow-y-auto rounded-xl border border-border bg-background p-4 [overflow-wrap:anywhere]"
    >
      <div class="flex items-center justify-between gap-3">
        <Dialog.Title class="font-semibold">Add a course</Dialog.Title>
        <Dialog.Close class="text-sm text-muted-foreground underline underline-offset-4 hover:text-foreground">
          Close
        </Dialog.Close>
      </div>
      <AddCourse onqueued={closing(openings)} />
    </Dialog.Content>
  </Dialog.Portal>
</Dialog.Root>
