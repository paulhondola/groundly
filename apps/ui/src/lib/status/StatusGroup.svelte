<script lang="ts">
  import { createQuery } from "@tanstack/svelte-query";
  import Activity from "@lucide/svelte/icons/activity";
  import ChevronDown from "@lucide/svelte/icons/chevron-down";
  import ChevronRight from "@lucide/svelte/icons/chevron-right";
  import Mark from "#lib/components/Mark.svelte";
  import { down, type Status, statusQuery } from "#lib/status/queries.js";

  interface Props {
    /** The 72 px strip: an icon, and pressing it opens the sidebar. */
    folded: boolean;
    onunfold: () => void;
  }

  let { folded, onunfold }: Props = $props();

  let open = $state(false);
  const query = createQuery(() => statusQuery(open && !folded));
  const read = $derived(query.data);
  const status = $derived(read?.status);

  interface Row {
    name: string;
    words: string;
    notes: string[];
    asleep?: boolean;
    /** How the summary names it when it is a problem. */
    problem?: string;
  }

  const megabytes = (...parts: (number | null)[]) => {
    const known = parts.filter((mb) => mb !== null);
    return known.length ? `${known.reduce((a, b) => a + b, 0)} MB` : null;
  };

  function service(name: string, s: Status["bridge"]): Row {
    if (s.state === "running")
      return { name, words: megabytes(s.memory_mb, s.children_mb) ?? "Running", notes: [] };
    if (s.state === "starting") return { name, words: "Starting", notes: [] };
    if (s.state === "not_answering") {
      const notes = ["Run groundly stop, then groundly start"];
      return { name, words: "Not answering", notes, problem: `${name} isn't answering` };
    }
    // One that never started reads as one put to sleep: both start when needed.
    if (s.ended !== "failed") return { name, words: "Asleep", notes: [], asleep: true };
    const notes = s.cause ? [s.cause] : [];
    return { name, words: "Stopped", notes, problem: `${name} stopped` };
  }

  // A cause with nothing that ended is Core's word that this computer has no sandbox.
  function sandbox(s: Status["sandbox"]): Row {
    if (s.cause && !s.ended)
      return { name: "Agent sandbox", words: "None on this computer", notes: [s.cause] };
    return service("Agent sandbox", s);
  }

  const services = $derived(
    status
      ? [
          service("Reading and search", status.rag),
          service("Agent bridge", status.bridge),
          sandbox(status.sandbox),
        ]
      : [],
  );
  const problems = $derived(services.flatMap((s) => s.problem ?? []));

  const summary = $derived.by(() => {
    if (!read) return null;
    if (down(read)) return { words: "Not running", trouble: true };
    if (read.error) return { words: "Status can't be read", trouble: true };
    if (problems.length === 0) return { words: "Running", trouble: false };
    const words = problems.length === 1 ? problems[0]! : `${problems.length} problems`;
    return { words, trouble: true };
  });
  const name = $derived(summary ? `Groundly: ${summary.words}` : "Groundly");

  const rows = $derived.by((): Row[] => {
    if (!read || (read.error && !down(read))) return [];
    const own: Row = {
      name: "Groundly",
      words: [status?.version, summary!.words].filter(Boolean).join(" · "),
      notes: [],
    };
    if (down(read) || !status) return [own];
    const { running, queued } = status.jobs;
    return [
      own,
      { name: "Core", words: megabytes(status.core.memory_mb) ?? "Memory unknown", notes: [] },
      ...services,
      {
        name: "Jobs",
        words: running || queued ? `${running} running, ${queued} waiting` : "None",
        notes: [],
      },
    ];
  });

  function press() {
    if (!folded) return void (open = !open);
    open = true;
    onunfold();
  }
</script>

<div class="flex flex-col gap-1 text-sm">
  <!-- One button for both widths of the sidebar, so it keeps the focus. -->
  <button
    type="button"
    aria-expanded={open && !folded}
    aria-label={name}
    title={folded ? name : undefined}
    onclick={press}
    class={[
      "flex items-center gap-2.5 rounded-md py-2 text-left hover:bg-accent focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ring",
      folded ? "justify-center" : "px-3",
    ]}
  >
    {#if summary?.trouble}
      <Mark tone="trouble" mastered={0} still />
    {:else}
      <Activity aria-hidden="true" class="size-4 shrink-0" />
    {/if}
    {#if !folded}
      <span class="min-w-0 flex-1 [overflow-wrap:anywhere]">
        <span class="block font-medium">Groundly</span>
        {#if summary}<span class="block text-xs text-muted-foreground">{summary.words}</span>{/if}
      </span>
      {#if open}
        <ChevronDown aria-hidden="true" class="size-4 shrink-0" />
      {:else}
        <ChevronRight aria-hidden="true" class="size-4 shrink-0" />
      {/if}
    {/if}
  </button>

  {#if open && !folded && read}
    <div class="px-3 pb-1 text-xs [overflow-wrap:anywhere]">
      {#if rows.length === 0}
        <p class="text-destructive">{read.error}</p>
      {:else}
        <ul aria-label="Groundly status" class="flex flex-col gap-1.5">
          {#each rows as row (row.name)}
            <li>
              <div class="flex flex-wrap justify-between gap-x-3">
                <span class="text-muted-foreground">{row.name}</span>
                <span class={["tabular-nums", row.problem && "font-semibold text-destructive"]}>
                  {row.words}
                </span>
              </div>
              {#each row.notes as note (note)}
                <p class="text-muted-foreground">{note}</p>
              {/each}
            </li>
          {/each}
        </ul>
        {#if !down(read) && services.some((s) => s.asleep)}
          <p class="pt-2 text-muted-foreground">Asleep parts start when needed.</p>
        {/if}
      {/if}
    </div>
  {/if}
</div>
