<script lang="ts">
  import { createQuery } from "@tanstack/svelte-query";
  import { Dialog } from "bits-ui";
  import { onDestroy, tick } from "svelte";
  import { api } from "#lib/api/client.js";
  import { message } from "#lib/api/errors.js";
  import DialogFrame from "#lib/components/DialogFrame.svelte";
  import { Button } from "#lib/components/ui/button/index.js";
  import { leftOut } from "#lib/course/waiting.js";
  import { exportInfoQuery } from "#lib/subjects/queries.js";
  import { counted, fileSize } from "#lib/utils.js";

  let { subject, title }: { subject: string; title: string | null | undefined } = $props();

  let open = $state(false);
  // Closed, it watches no course, so the last reading is dropped and the next one starts fresh.
  const info = createQuery(() => exportInfoQuery(open ? subject : "", open));

  let include = $state(true);
  let preparing = $state(false);
  let failure = $state<string | null>(null);
  // The file, with what its import will not keep: one state, so they are cleared together.
  let downloading = $state<{ file: string; marked: number; unread: number } | null>(null);
  let failureLine = $state<HTMLElement | null>(null);
  let status = $state<HTMLElement | null>(null);
  // Raised by each press and by leaving. A reply to an older number downloads and says nothing.
  // The request isn't aborted: the client would take that for a lost Core.
  let latest = 0;

  function leave() {
    latest++;
    include = true;
    preparing = false;
    failure = downloading = null;
  }
  onDestroy(leave);

  const lines = $derived(
    (info.data?.parts ?? []).map(({ name, count, size }) => {
      if (name === "materials") return `${counted(count, "file")}, ${fileSize(size ?? 0)}`;
      if (name === "index") return counted(count, "passage");
      if (name === "map") return counted(count, "topic");
      return `${counted(count, "question")}, with ${count === 1 ? "its answer" : "their answers"}`;
    }),
  );
  const missing = $derived(info.data ? leftOut(info.data.waiting, info.data.failed) : null);

  async function download() {
    if (preparing) return;
    const mine = ++latest;
    preparing = true;
    failure = downloading = null;
    const fallback = "could not prepare the bundle";
    try {
      const { data, error } = await api.POST("/api/subjects/{subject}/export", {
        params: { path: { subject } },
        body: { parts: include ? null : "index,map,questions" },
      });
      if (mine !== latest) return;
      if (error) {
        failure = message(error, fallback);
      } else {
        const link = document.createElement("a");
        link.href = `/api/exports/${encodeURIComponent(data.id)}`;
        link.download = data.file_name;
        link.click();
        downloading = { file: data.file_name, marked: data.marked, unread: data.unread };
      }
    } catch (error) {
      if (mine !== latest) return;
      failure = message(error, fallback);
    }
    preparing = false;
    // A long cause or the counts can end outside the dialog's visible area.
    await tick();
    (failureLine ?? status)?.scrollIntoView({ block: "nearest" });
  }
</script>

<Dialog.Root bind:open onOpenChange={(next) => !next && leave()}>
  <Dialog.Trigger>
    {#snippet child({ props })}
      <Button {...props} variant="outline" size="sm">Share</Button>
    {/snippet}
  </Dialog.Trigger>
  <DialogFrame title={`Share ${title || subject}`}>
    {#if info.isError && !info.data}
      <p class="text-sm text-destructive" role="alert">{info.error.message}</p>
    {:else if !info.data}
      <p class="text-sm text-muted-foreground">Loading…</p>
    {:else}
      <ul class="list-disc pl-5 text-sm tabular-nums">
        {#each lines as line (line)}
          <li>{line}</li>
        {/each}
      </ul>
      {#if missing}
        <p class="text-sm">{missing} They are not in the bundle. Passages your map or questions quote from them are.</p>
      {/if}
      <label class="flex items-center gap-2 text-sm">
        <input
          type="checkbox"
          class="size-4 accent-primary"
          bind:checked={include}
          disabled={preparing}
          onchange={() => (failure = null)}
        />
        Include the course files
      </label>
      {#if !include}
        <p class="text-sm text-muted-foreground">
          Without them, citations show their text but open no page.
        </p>
      {/if}
      <p class="text-sm text-muted-foreground">Your test history is never included.</p>
      {#if failure}
        <p bind:this={failureLine} class="text-sm text-destructive" role="alert">{failure}</p>
      {/if}
      <!-- aria-disabled, so the button that was pressed keeps the focus. -->
      <Button
        class="self-start aria-disabled:opacity-50"
        size="sm"
        aria-disabled={preparing}
        onclick={download}
      >
        Download
      </Button>
      <div bind:this={status} class="space-y-2 text-sm" role="status">
        {#if preparing}
          <p>Preparing the bundle. A large course can take a while.</p>
        {:else if downloading}
          {@const { file, marked, unread } = downloading}
          <p>Your browser is downloading {file}.</p>
          {#if marked === 1}
            <p>
              1 citation is marked as changed: this index doesn't hold its text. After an import, a
              question that rests only on it isn't drawn until an index holds the text again.
            </p>
          {:else if marked}
            <p>
              {marked} citations are marked as changed: this index doesn't hold their text. After an
              import, a question that rests only on such citations isn't drawn until an index holds
              the text again.
            </p>
          {/if}
          {#if unread === 1}
            <p>
              1 citation comes from a file this index could not read. That file isn't in the bundle,
              so after an import the citation reads as removed.
            </p>
          {:else if unread}
            <p>
              {unread} citations come from files this index could not read. Those files aren't in the
              bundle, so after an import the citations read as removed.
            </p>
          {/if}
        {/if}
      </div>
    {/if}
  </DialogFrame>
</Dialog.Root>
