<script lang="ts">
  import { createQuery, useQueryClient } from "@tanstack/svelte-query";
  import { api, UNREACHABLE } from "#lib/api/client.js";
  import { Button } from "#lib/components/ui/button/index.js";

  // Mirrors the server's finished states; anything else is still moving, so it is polled.
  const FINISHED = new Set(["succeeded", "failed", "interrupted", "cancelled"]);
  const CANCELLABLE = new Set(["queued", "running"]);
  const RETRYABLE = new Set(["failed", "interrupted", "cancelled"]);

  const client = useQueryClient();
  // ponytail: one job expanded at a time, so one detail query; per-row queries if several are wanted.
  let expanded = $state<number | null>(null);
  let actionError = $state<string | null>(null);

  function detail(error: unknown, fallback: string): string {
    return String((error as { detail?: unknown } | undefined)?.detail ?? fallback);
  }

  const jobs = createQuery(() => ({
    queryKey: ["jobs"],
    queryFn: async () => {
      const before = client.getQueryData<{ jobs: { id: number; state: string }[] }>(["jobs"]);
      const { data, error } = await api.GET("/api/jobs");
      if (error) throw new Error(detail(error, "could not list jobs"));
      // A job that finished since the last poll changed its subject's materials and sources.
      const known = new Map(before?.jobs.map((j) => [j.id, j.state]));
      if (before && data.jobs.some((j) => FINISHED.has(j.state) && known.get(j.id) !== j.state)) {
        void client.invalidateQueries({ queryKey: ["subjects"] });
      }
      return data;
    },
    // Fast while a job moves; slow when idle, so jobs started from the CLI still appear.
    refetchInterval: (q) => (q.state.data?.jobs.some((j) => !FINISHED.has(j.state)) ? 1000 : 5000),
  }));

  const job = createQuery(() => ({
    queryKey: ["jobs", expanded],
    enabled: expanded !== null,
    queryFn: async () => {
      const { data, error } = await api.GET("/api/jobs/{job_id}", {
        params: { path: { job_id: expanded! } },
      });
      if (error) throw new Error(detail(error, "could not load the job"));
      return data;
    },
    refetchInterval: (q) => (q.state.data && !FINISHED.has(q.state.data.state) ? 1000 : false),
  }));

  async function act(id: number, action: "cancel" | "retry") {
    actionError = null;
    const path = action === "cancel" ? "/api/jobs/{job_id}/cancel" : "/api/jobs/{job_id}/retry";
    try {
      const { error } = await api.POST(path, { params: { path: { job_id: id } }, body: {} });
      if (error) actionError = detail(error, `could not ${action} job ${id}`);
    } catch {
      actionError = UNREACHABLE;
    }
    await client.invalidateQueries({ queryKey: ["jobs"] });
  }
</script>

<section class="flex flex-col gap-2" aria-label="Jobs">
  <h2 class="text-sm font-semibold">Jobs</h2>
  {#if actionError}<p class="text-sm text-destructive" role="alert">{actionError}</p>{/if}
  {#if jobs.isError}
    <p class="text-destructive" role="alert">{jobs.error.message}</p>
  {:else if jobs.data}
    <ul class="flex flex-col gap-2">
      {#each jobs.data.jobs as j (j.id)}
        <li class="rounded-md border p-3 text-sm">
          <div class="flex flex-wrap items-center gap-2">
            <button
              type="button"
              class="flex-1 text-left"
              aria-expanded={expanded === j.id}
              onclick={() => (expanded = expanded === j.id ? null : j.id)}
            >
              <span class="font-medium">{j.subject}</span>
              <span class="text-muted-foreground"> · #{j.id} · {j.state}</span>
              {#if j.sources}<span class="text-xs text-muted-foreground"> · {j.sources.join(", ")}</span>{/if}
            </button>
            {#if CANCELLABLE.has(j.state)}
              <Button size="sm" variant="outline" onclick={() => act(j.id, "cancel")}>Cancel</Button>
            {:else if RETRYABLE.has(j.state)}
              <Button size="sm" variant="outline" onclick={() => act(j.id, "retry")}>Retry</Button>
            {/if}
          </div>
          {#if j.reason}<p class="text-xs text-muted-foreground">{j.reason}</p>{/if}
          {#if j.error}<p class="text-xs text-destructive">{j.error}</p>{/if}
          {#if expanded === j.id}
            {#if job.isError}
              <p class="text-xs text-destructive" role="alert">{job.error.message}</p>
            {:else if job.data}
              <ol class="mt-2 flex flex-col gap-1 font-mono text-xs">
                {#each job.data.items as item, i (i)}
                  <li>
                    <span class={item.status === "failed" ? "text-destructive" : ""}>{item.status}</span>
                    {item.source}/{item.relative_path}
                    {#if item.status === "indexed"}<span class="text-muted-foreground"> · {item.chunks} chunks</span>{/if}
                    {#if item.error}<span class="block text-destructive">{item.error}</span>{/if}
                  </li>
                {:else}
                  <li class="text-muted-foreground">No files yet.</li>
                {/each}
              </ol>
            {/if}
          {/if}
        </li>
      {:else}
        <li class="text-sm text-muted-foreground">No jobs.</li>
      {/each}
    </ul>
  {/if}
</section>
