import { type MutationOptions, type QueryClient, queryOptions } from "@tanstack/svelte-query";
import { api, UNREACHABLE } from "#lib/api/client.js";
import { message } from "#lib/api/errors.js";
import type { components } from "#lib/api/schema.js";

type Schemas = components["schemas"];
type JobInfo = Schemas["JobInfo"];

/** Which agents can run now. Asking starts the services, so only a place that offers a run asks. */
export const agentsQuery = () =>
  queryOptions({
    queryKey: ["agents"],
    queryFn: async () => {
      const { data, error } = await api.GET("/api/runs/agents");
      if (error) throw new Error(message(error, UNREACHABLE));
      return data;
    },
    staleTime: 60_000,
  });

/** Queues a run. Its job is in the cached list at once, so the strip doesn't wait for an event. */
export function startRun(
  client: QueryClient,
  subject: string,
  body: Schemas["RunRequest"],
): MutationOptions<JobInfo, Error, void> {
  return {
    // Offline, a click has to say so now, not start a run when the network returns.
    networkMode: "always",
    mutationFn: async () => {
      const { data, error } = await api.POST("/api/subjects/{subject}/runs", {
        params: { path: { subject } },
        body,
      });
      if (error) throw new Error(message(error, "could not start the run"));
      return data;
    },
    onSuccess: async (job) => {
      // A read in flight may predate the job.
      await client.cancelQueries({ queryKey: ["jobs"], exact: true });
      client.setQueryData<Schemas["JobList"]>(["jobs"], (list) =>
        list ? { ...list, jobs: [job, ...list.jobs.filter((j) => j.id !== job.id)] } : list,
      );
      void client.invalidateQueries({ queryKey: ["jobs"], exact: true });
    },
    // A refusal means the page is behind Core: read what decides the button again.
    onError: async () => {
      const stale = (key: readonly unknown[]) =>
        ["jobs", "agents", "subjects"].includes(key[0] as string) ||
        (key[0] !== "search" && key[1] === subject);
      await client.invalidateQueries({ predicate: ({ queryKey }) => stale(queryKey) });
    },
  };
}
