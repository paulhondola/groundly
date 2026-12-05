<script lang="ts">
  import { createMutation, createQuery, useQueryClient } from "@tanstack/svelte-query";
  import { ApiError, apiClient, unwrap } from "../api/client";
  import { queryKeys } from "../api/queries";
  import { dateTime } from "../time";
  import Button from "./ui/Button.svelte";
  import Input from "./ui/Input.svelte";

  let { onrestore }: { onrestore: () => void } = $props();

  const qc = useQueryClient();

  // Every string from another machine's backup (machine, errors) is layer 3: text nodes only.
  type Foreign = { machine: string | null; courses: number | null; created_at: string | null };

  const infoQuery = createQuery(() => ({
    queryKey: queryKeys.backup(),
    queryFn: async ({ signal }) => unwrap(await apiClient.GET("/api/backup", { signal })),
    staleTime: 0,
    refetchInterval: (query) => (query.state.data?.running ? 2000 : 60_000),
  }));

  const info = $derived(infoQuery.data);
  let folder = $state<string | null>(null);
  let foreign = $state<Foreign | null>(null);
  const field = $derived(folder ?? info?.dir ?? info?.suggested_dir ?? "");

  const saveMutation = createMutation(() => ({
    mutationFn: async (body: { dir: string | null; auto: boolean }) =>
      unwrap(await apiClient.POST("/api/backup/settings", { body })),
    onSuccess: (data) => {
      folder = null;
      qc.setQueryData(queryKeys.backup(), data);
    },
  }));

  // The 409 body carries the other machine's backup, which `unwrap` would drop.
  const runMutation = createMutation(() => ({
    mutationFn: async (replaceForeign: boolean) => {
      const result = await apiClient.POST("/api/backup/run", {
        body: { replace_foreign: replaceForeign },
      });
      const body = result.error as (Foreign & { error?: string }) | undefined;
      if (result.response.status === 409 && body?.error === "foreign_backup") {
        return { foreign: body };
      }
      unwrap(result);
      return { foreign: null };
    },
    onSuccess: (outcome) => {
      foreign = outcome.foreign;
      void qc.invalidateQueries({ queryKey: queryKeys.backup() });
    },
  }));

  function save(auto: boolean): void {
    const dir = field.trim();
    saveMutation.mutate({ dir: dir === "" ? null : dir, auto });
  }

  const last = $derived(info?.last ?? null);
  const status = $derived.by(() => {
    if (!info) return null;
    if (info.error) return { text: info.error, bad: true };
    if (last?.blocked_machine) {
      return { text: "Blocked — this folder holds " + last.blocked_machine + "'s backup", bad: true };
    }
    if (last?.ok === false) return { text: last.error ?? "The last backup failed", bad: true };
    if (last?.finished_at) return { text: "Last backup " + dateTime(last.finished_at), bad: false };
    return { text: "No backup yet", bad: false };
  });
  const failure = $derived.by(() => {
    const err = saveMutation.error ?? runMutation.error;
    return err instanceof ApiError ? err.message : err ? "Could not reach Groundly" : null;
  });
</script>

<section aria-labelledby="backup-heading" class="flex flex-col gap-4">
  <h2 id="backup-heading" class="text-sm font-medium text-foreground">Back up to a folder</h2>

  {#if infoQuery.isPending}
    <p class="text-sm text-muted-foreground">Loading backup…</p>
  {:else if infoQuery.isError && !info}
    <p class="text-sm text-destructive" role="alert">Could not load backup settings</p>
  {:else if info}
    {#if info.running}
      <p class="shimmer text-sm" role="status">Backing up…</p>
    {:else if status}
      <p class={(status.bad ? "text-sm text-destructive" : "text-sm text-foreground/85") + " break-words [overflow-wrap:anywhere]"} role={status.bad ? "alert" : undefined}>
        {status.text}
      </p>
    {/if}

    <div class="flex flex-col gap-2">
      <label class="flex flex-col gap-1.5 text-xs text-muted-foreground">
        Folder
        <Input
          value={field}
          oninput={(e: Event) => (folder = (e.currentTarget as HTMLInputElement).value)}
          placeholder="/Users/you/Google Drive/Groundly"
          class="font-mono text-xs"
        />
      </label>
      <div class="flex items-center justify-between gap-2">
        <label class="flex items-center gap-2 text-sm text-foreground">
          <input
            type="checkbox"
            role="switch"
            checked={info.auto}
            disabled={info.dir === null || saveMutation.isPending}
            onchange={(e) => save((e.currentTarget as HTMLInputElement).checked)}
            class="size-4 accent-primary"
          />
          Back up every hour
        </label>
        <Button size="sm" variant="outline" disabled={saveMutation.isPending || field.trim() === (info.dir ?? "")} onclick={() => save(info.auto)}>
          Save
        </Button>
      </div>
    </div>

    <p class="text-xs leading-relaxed text-muted-foreground">
      All {info.courses} courses, your test history and settings. Paired devices and models are left out.
    </p>

    {#if foreign}
      <div class="flex flex-col gap-2 rounded-lg border border-destructive/40 p-3" role="alert">
        <p class="text-sm break-words [overflow-wrap:anywhere] text-foreground">
          this folder holds a backup from {foreign.machine ?? "another computer"}, {foreign.courses ?? "?"} courses, made {foreign.created_at ? dateTime(foreign.created_at) : "earlier"} — replace it with this computer's {info.courses} courses?
        </p>
        <div class="flex gap-2">
          <Button size="sm" variant="destructive" onclick={() => runMutation.mutate(true)}>Replace</Button>
          <Button size="sm" variant="outline" onclick={() => (foreign = null)}>Cancel</Button>
        </div>
      </div>
    {/if}

    {#if failure}
      <p class="text-sm break-words [overflow-wrap:anywhere] text-destructive" role="alert">{failure}</p>
    {/if}

    <div class="flex gap-2">
      <Button
        disabled={info.running || info.dir === null || runMutation.isPending}
        onclick={() => runMutation.mutate(false)}
      >
        Back up now
      </Button>
      <Button variant="outline" onclick={onrestore}>Restore…</Button>
    </div>
  {/if}
</section>
