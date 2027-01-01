<script lang="ts">
  import { createQuery } from "@tanstack/svelte-query";
  import { Dialog } from "bits-ui";
  import { onDestroy, tick } from "svelte";
  import { api } from "#lib/api/client.js";
  import { message } from "#lib/api/errors.js";
  import { Button } from "#lib/components/ui/button/index.js";
  import { leftOut } from "#lib/course/waiting.js";
  import { exportInfoQuery } from "#lib/subjects/queries.js";
  import { fileSize } from "#lib/utils.js";

  let { subject, title }: { subject: string; title: string | null | undefined } = $props();

  let open = $state(false);
  // Closed, it watches no course, so the last reading is dropped and the next one starts fresh.
  const info = createQuery(() => exportInfoQuery(open ? subject : "", open));

  let include = $state(true);
  let preparing = $state(false);
  let failure = $state<string | null>(null);
  let downloading = $state<string | null>(null);
  let failureLine = $state<HTMLElement | null>(null);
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

  const counted = (n: number, one: string) => `${n} ${one}${n === 1 ? "" : "s"}`;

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
        downloading = data.file_name;
      }
    } catch (error) {
      if (mine !== latest) return;
      failure = message(error, fallback);
    }
    preparing = false;
    // A long cause can end outside the dialog's visible area.
    await tick();
    failureLine?.scrollIntoView({ block: "nearest" });
  }
</script>

<Dialog.Root bind:open onOpenChange={(next) => !next && leave()}>
  <Dialog.Trigger>
    {#snippet child({ props })}
      <Button {...props} variant="outline" size="sm">Share</Button>
    {/snippet}
  </Dialog.Trigger>
  <Dialog.Portal>
    <Dialog.Overlay class="fixed inset-0 z-40 bg-black/40" />
    <Dialog.Content
      class="fixed top-1/2 left-1/2 z-50 flex max-h-[85dvh] w-[min(32rem,calc(100vw-2rem))] -translate-x-1/2 -translate-y-1/2 flex-col gap-3 overflow-y-auto rounded-xl border border-border bg-background p-4 [overflow-wrap:anywhere]"
    >
      <div class="flex items-start justify-between gap-3">
        <Dialog.Title class="min-w-0 font-semibold">Share {title || subject}</Dialog.Title>
        <Dialog.Close class="shrink-0 text-sm text-muted-foreground underline underline-offset-4 hover:text-foreground">
          Close
        </Dialog.Close>
      </div>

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
        <p class="text-sm" role="status">
          {#if preparing}
            Preparing the bundle. A large course can take a while.
          {:else if downloading}
            Your browser is downloading {downloading}.
          {/if}
        </p>
      {/if}
    </Dialog.Content>
  </Dialog.Portal>
</Dialog.Root>
