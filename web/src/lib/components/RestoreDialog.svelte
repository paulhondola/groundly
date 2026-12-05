<script lang="ts">
  import { createMutation, createQuery, useQueryClient } from "@tanstack/svelte-query";
  import X from "@lucide/svelte/icons/x";
  import { Dialog } from "bits-ui";
  import { ApiError, apiClient, unwrap } from "../api/client";
  import { queryKeys } from "../api/queries";
  import { dateTime, formatBytes } from "../time";
  import Button, { buttonVariants } from "./ui/Button.svelte";

  let { open = $bindable(false) }: { open?: boolean } = $props();

  const qc = useQueryClient();

  // Course names, the machine name and every cause come from the backup: text nodes only.
  let paths = $state("");
  let ticked = $state<Record<string, boolean>>({});
  let restoreConfig = $state(false);
  let confirming = $state(false);
  let started = $state(false);

  const inspect = createMutation(() => ({
    mutationFn: async (list: string[]) =>
      unwrap(await apiClient.POST("/api/restore/inspect", { body: { paths: list } })),
    onSuccess: (data) => {
      ticked = Object.fromEntries(data.courses.map((c) => [c.name, c.status === "new" && c.pin_matches]));
      confirming = false;
    },
  }));

  const start = createMutation(() => ({
    mutationFn: async (body: { courses: string[]; replace: string[]; restore_config: boolean }) =>
      unwrap(await apiClient.POST("/api/restore", { body })),
    onSuccess: () => {
      started = true;
      confirming = false;
    },
  }));

  const status = createQuery(() => ({
    queryKey: queryKeys.restore(),
    queryFn: async ({ signal }) => unwrap(await apiClient.GET("/api/restore", { signal })),
    enabled: started,
    staleTime: 0,
    refetchInterval: (query) => (query.state.data?.running === false ? false : 1000),
  }));

  const preview = $derived(inspect.data);
  const finished = $derived(started && status.data?.running === false);
  const chosen = $derived((preview?.courses ?? []).filter((c) => ticked[c.name]));
  const replacing = $derived(chosen.filter((c) => c.status === "exists"));
  const failure = $derived.by(() => {
    const err = inspect.error ?? start.error;
    return err instanceof ApiError ? err.message : err ? "Could not reach Groundly" : null;
  });

  $effect(() => {
    if (finished) {
      void qc.invalidateQueries({ queryKey: queryKeys.subjects() });
    }
  });

  function read(): void {
    inspect.mutate(paths.split("\n").map((p) => p.trim()).filter(Boolean));
  }

  function restore(): void {
    start.mutate({
      courses: chosen.map((c) => c.name),
      replace: replacing.map((c) => c.name),
      restore_config: restoreConfig,
    });
  }

  function reset(): void {
    inspect.reset();
    start.reset();
    started = false;
    confirming = false;
    restoreConfig = false;
    qc.removeQueries({ queryKey: queryKeys.restore() });
  }
</script>

<Dialog.Root bind:open onOpenChange={(o) => !o && reset()}>
  <Dialog.Portal>
    <Dialog.Overlay class="fixed inset-0 z-50 bg-black/50" />
    <Dialog.Content
      class="fixed top-1/2 left-1/2 z-50 max-h-[calc(100vh-2rem)] w-[32rem] max-w-[calc(100vw-2rem)] -translate-x-1/2 -translate-y-1/2 overflow-y-auto rounded-[14px] border border-border bg-card p-6 text-card-foreground shadow-xl focus:outline-none"
    >
      <div class="mb-5 flex items-start justify-between gap-3">
        <div class="min-w-0">
          <Dialog.Title class="text-lg font-semibold text-foreground">Restore from backup</Dialog.Title>
          <Dialog.Description class="text-sm text-muted-foreground">
            Pick a backup folder, or the zip files Google Drive gave you.
          </Dialog.Description>
        </div>
        <Dialog.Close
          class={buttonVariants({ variant: "ghost", size: "icon" }) + " shrink-0 text-muted-foreground"}
          aria-label="Close"
        >
          <X size={16} aria-hidden="true" />
        </Dialog.Close>
      </div>

      <div class="flex flex-col gap-4">
        {#if !started}
          <label class="flex flex-col gap-1.5 text-xs text-muted-foreground">
            Folder or zip, one path per line
            <textarea
              bind:value={paths}
              rows="2"
              placeholder="/Users/you/Google Drive/Groundly"
              class="rounded-md border border-input bg-background px-3 py-2 font-mono text-xs text-foreground focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none"
            ></textarea>
          </label>
          <div>
            <Button variant="outline" disabled={paths.trim() === "" || inspect.isPending} onclick={read}>Read</Button>
          </div>
          {#if inspect.isPending}
            <p class="shimmer text-sm" role="status">Reading the backup…</p>
          {/if}
        {/if}

        {#if failure}
          <p class="text-sm break-words [overflow-wrap:anywhere] text-destructive" role="alert">{failure}</p>
        {/if}

        {#if preview && !started}
          <p class="text-sm break-words [overflow-wrap:anywhere] text-muted-foreground">
            Backup from {preview.machine}, made {dateTime(preview.created_at)}
          </p>
          {#each preview.problems as problem (problem)}
            <p class="text-sm break-words [overflow-wrap:anywhere] text-destructive">{problem}</p>
          {/each}
          <ul class="flex flex-col gap-2" role="list">
            {#each preview.courses as c (c.name)}
              <li>
                <label class="flex items-start gap-2.5 text-sm">
                  <input
                    type="checkbox"
                    class="mt-0.5 size-4 accent-primary"
                    disabled={!c.pin_matches}
                    bind:checked={ticked[c.name]}
                    onchange={() => (confirming = false)}
                  />
                  <span class="min-w-0">
                    <span class="font-medium break-words text-foreground">{c.name}</span>
                    — {c.status === "new" ? "new" : "already here"}
                    <span class="block text-xs text-muted-foreground tabular-nums">
                      {formatBytes(c.bytes)}{c.tests != null ? " · " + c.tests + (c.tests === 1 ? " test" : " tests") : ""}
                    </span>
                    {#if !c.pin_matches}
                      <span class="block text-xs break-words [overflow-wrap:anywhere] text-destructive">
                        built with a different embedding model — run `groundly restore` in a terminal to re-embed it
                      </span>
                    {/if}
                  </span>
                </label>
              </li>
            {/each}
          </ul>
          <label class="flex items-center gap-2.5 text-sm">
            <input type="checkbox" class="size-4 accent-primary" bind:checked={restoreConfig} />
            Also restore course settings
          </label>

          {#if replacing.length > 0}
            <p class="text-sm text-destructive" role="alert">
              Replacing deletes this course's questions and test history on this computer.
            </p>
          {/if}
          {#if confirming}
            <div class="flex gap-2">
              <Button variant="destructive" disabled={start.isPending} onclick={restore}>
                Replace and restore
              </Button>
              <Button variant="outline" onclick={() => (confirming = false)}>Cancel</Button>
            </div>
          {:else}
            <div>
              <Button
                disabled={chosen.length === 0 || start.isPending}
                onclick={() => (replacing.length > 0 ? (confirming = true) : restore())}
              >
                Restore {chosen.length} {chosen.length === 1 ? "course" : "courses"}
              </Button>
            </div>
          {/if}
        {/if}

        {#if started}
          {#if status.data?.running}
            <p class="shimmer text-sm" role="status">
              Restoring{status.data.current ? " " + status.data.current : ""}…
            </p>
          {/if}
          {#if status.data && !status.data.running}
            {#if status.data.error}
              <p class="text-sm break-words [overflow-wrap:anywhere] text-destructive" role="alert">{status.data.error}</p>
            {/if}
            <p class="text-sm text-foreground">
              Restored {status.data.restored.length} {status.data.restored.length === 1 ? "course" : "courses"}.
            </p>
            <ul class="flex flex-col gap-1.5" role="list">
              {#each Object.entries(status.data.skipped) as [name, cause] (name)}
                <li class="text-sm break-words [overflow-wrap:anywhere] text-muted-foreground">Skipped {name}: {cause}</li>
              {/each}
              {#each Object.entries(status.data.failed) as [name, cause] (name)}
                <li class="text-sm break-words [overflow-wrap:anywhere] text-destructive">Failed {name}: {cause}</li>
              {/each}
            </ul>
            <div>
              <Dialog.Close class={buttonVariants({ variant: "outline" })}>Done</Dialog.Close>
            </div>
          {/if}
        {/if}
      </div>
    </Dialog.Content>
  </Dialog.Portal>
</Dialog.Root>
