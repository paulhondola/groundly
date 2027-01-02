<script lang="ts">
  import { tick } from "svelte";
  import { Button } from "#lib/components/ui/button/index.js";
  import Mark from "#lib/components/Mark.svelte";
  import type { Line } from "#lib/courses/line.js";
  import { stopWord } from "#lib/jobs/queries.js";

  interface Props {
    name: string;
    title: string | null | undefined;
    line: Line | null;
    mastered: number;
    /** The open course. */
    current: boolean;
    /** The 72 px strip: a mark and initials, with no room for Stop or Cancel. */
    folded: boolean;
    still: boolean;
    /** Why Core refused the last Stop or Cancel. */
    refused: string | null;
    onstop: (jobId: number) => void;
  }

  let { name, title, line, mastered, current, folded, still, refused, onstop }: Props = $props();

  const label = $derived(title || name);
  // A broken folder's name may hold spaces, which would read as two ids.
  const lineId = $derived(`line-${encodeURIComponent(name)}`);
  const href = $derived(`/s/${encodeURIComponent(name)}`);
  const initials = $derived.by(() => {
    const words = label.split(/[\s_-]+/).filter(Boolean);
    const picked =
      words.length > 1 ? words.slice(0, 2).map((w) => [...w][0]) : [...(words[0] ?? label)].slice(0, 2);
    return picked.join("").toUpperCase();
  });

  // A job that can be stopped or cancelled, and the words that say which.
  const action = $derived.by(() => {
    const job = line?.job;
    if (!job || (job.state !== "queued" && job.state !== "running")) return null;
    const word = stopWord(job);
    // "Remove your agent" would read as taking the agent out of Groundly.
    const run = word === "Remove" ? "your agent's run" : "your agent";
    const what = { index: "reading files", run, import: "importing", backup: "the backup" }[job.kind];
    return { id: job.id, word, name: `${word} ${what} in ${label}` };
  });

  // Ending takes the button away: its focus stays on the row.
  let item = $state<HTMLLIElement>();
  $effect.pre(() => {
    void action?.id;
    if (!item?.querySelector("button")?.matches(":focus")) return;
    void tick().then(() => {
      if (document.activeElement === document.body) item?.querySelector("a")?.focus();
    });
  });
</script>

<li
  bind:this={item}
  class={["group relative rounded-md", current ? "bg-border" : "hover:bg-accent"]}
>
  {#if current}
    <span data-current-bar class="absolute inset-y-1 left-0 w-[3px] bg-foreground"></span>
  {/if}
  {#if folded}
    <a
      {href}
      aria-current={current ? "page" : undefined}
      aria-label={line ? `${label}, ${line.text}` : label}
      title={line ? `${label}, ${line.text}` : label}
      class="flex flex-col items-center gap-1 rounded-md py-2 text-xs font-medium focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ring"
    >
      <Mark tone={line?.tone ?? "calm"} {mastered} {still} />
      <span aria-hidden="true">{initials}</span>
    </a>
  {:else}
    <div class="flex items-center gap-2.5 py-2 pr-2 pl-3">
      <Mark tone={line?.tone ?? "calm"} {mastered} {still} />
      <div class="min-w-0 flex-1 [overflow-wrap:anywhere]">
        <!-- The link's box covers the row, so all of it opens the course. -->
        <a
          {href}
          aria-current={current ? "page" : undefined}
          aria-describedby={lineId}
          class="block text-sm leading-5 font-medium after:absolute after:inset-0 after:rounded-md focus-visible:outline-none focus-visible:after:outline-2 focus-visible:after:-outline-offset-2 focus-visible:after:outline-ring"
        >{label}</a>
        <p id={lineId} class="text-xs text-muted-foreground">{line?.text}</p>
      </div>
      {#if action}
        <!-- Hidden by opacity, so the keyboard still reaches it. -->
        <Button
          variant="outline"
          size="sm"
          aria-label={action.name}
          class="relative h-7 px-2 text-xs opacity-0 group-focus-within:opacity-100 group-hover:opacity-100 [@media(hover:none)]:opacity-100"
          onclick={() => onstop(action.id)}
        >
          {action.word}
        </Button>
      {/if}
    </div>
    {#if refused}
      <p class="px-3 pb-2 text-xs text-destructive [overflow-wrap:anywhere]">{refused}</p>
    {/if}
  {/if}
</li>
