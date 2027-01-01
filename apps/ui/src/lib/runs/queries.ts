import { type MutationOptions, type QueryClient, queryOptions } from "@tanstack/svelte-query";
import { api, UNREACHABLE } from "#lib/api/client.js";
import { errorCode, message } from "#lib/api/errors.js";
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

/** A list that was read, or why it couldn't be. */
export interface Offered {
  options: Schemas["AgentOptions"] | null;
  cause: string | null;
}

// An object in second place: a failed start invalidates every key whose second part is its course.
const optionsKey = (agent: string) => ["agent-options", { agent }];

/** Never throws, so that a failed read keeps its cause on screen while it is read again. */
async function readOptions(agent: string, refresh: boolean): Promise<Offered> {
  try {
    const { data, error } = await api.GET("/api/runs/agents/{agent}/options", {
      params: { path: { agent }, query: { refresh } },
    });
    if (error) return { options: null, cause: message(error, "could not read the models") };
    return { options: data, cause: null };
  } catch (error) {
    return { options: null, cause: (error as Error).message };
  }
}

/** What an agent offers. Reading it starts the agent, so only an open picker asks. */
export const optionsQuery = (agent: string, open: boolean) =>
  queryOptions({
    queryKey: optionsKey(agent),
    queryFn: () => readOptions(agent, false),
    enabled: open,
    staleTime: 0,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
  });

/** Has Core read the agent again. */
export async function refreshOptions(client: QueryClient, agent: string): Promise<void> {
  // A read already under way must not land after this one.
  await client.cancelQueries({ queryKey: optionsKey(agent), exact: true });
  client.setQueryData(optionsKey(agent), await readOptions(agent, true));
}

const USAGE = "agent-usage";

/** Never throws: a limit that couldn't be read is one without pools. */
async function readUsage(agent: string): Promise<Schemas["AgentUsage"]> {
  try {
    const { data } = await api.GET("/api/runs/agents/{agent}/usage", {
      params: { path: { agent } },
    });
    return data ?? { pools: [] };
  } catch {
    return { pools: [] };
  }
}

/** How much of the agent's limit is used. Reading it can start the agent, as the models can. */
export const usageQuery = (agent: string, open: boolean) =>
  queryOptions({
    queryKey: [USAGE, { agent }],
    queryFn: () => readUsage(agent),
    enabled: open,
    staleTime: 0,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
  });

/** Reads the limit again where it shows. Nothing waits for it. */
export function rereadUsage(client: QueryClient): void {
  void client.invalidateQueries({ queryKey: [USAGE] });
}

/** Queues a run. Its job is in the cached list at once, so the strip doesn't wait for an event. */
export function startRun(
  client: QueryClient,
  subject: string,
): MutationOptions<JobInfo, Error, Schemas["RunRequest"]> {
  return {
    // Offline, a click has to say so now, not start a run when the network returns.
    networkMode: "always",
    mutationFn: async (body) => {
      const { data, error } = await api.POST("/api/subjects/{subject}/runs", {
        params: { path: { subject } },
        body,
      });
      if (error) {
        const failure = new Error(message(error, "could not start the run"));
        throw Object.assign(failure, { code: errorCode(error) });
      }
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
      rereadUsage(client);
      const stale = (key: readonly unknown[]) =>
        ["jobs", "agents", "subjects"].includes(key[0] as string) ||
        (key[0] !== "search" && key[1] === subject);
      await client.invalidateQueries({ predicate: ({ queryKey }) => stale(queryKey) });
    },
  };
}
