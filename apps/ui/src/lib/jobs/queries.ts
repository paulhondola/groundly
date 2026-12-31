import { queryOptions } from "@tanstack/svelte-query";
import { api } from "#lib/api/client.js";
import { message } from "#lib/api/errors.js";
import type { components } from "#lib/api/schema.js";

export type RunInfo = components["schemas"]["RunInfo"];
export type JobInfo = components["schemas"]["JobInfo"];

/** The states a job never leaves. */
export const FINISHED = new Set<string>(["succeeded", "failed", "interrupted", "cancelled"]);

export const jobsQuery = () =>
  queryOptions({
    queryKey: ["jobs"],
    queryFn: async () => {
      const { data, error } = await api.GET("/api/jobs");
      if (error) throw new Error(message(error, "could not list jobs"));
      return data;
    },
  });

export const jobQuery = (id: number) =>
  queryOptions({
    queryKey: ["jobs", id],
    queryFn: async () => {
      const { data, error } = await api.GET("/api/jobs/{job_id}", {
        params: { path: { job_id: id } },
      });
      if (error) throw new Error(message(error, "could not load the job"));
      return data;
    },
  });

// A constant: asking Core for the agents would start the services, and a strip only reads the job.
const AGENTS: Record<string, string> = { claude: "Claude", codex: "Codex" };

/** Who ran it, such as "Claude · Opus · high effort". A default has no part of its own. */
export function agentWords({ agent, model, model_label, effort }: RunInfo): string {
  const parts = [AGENTS[agent] ?? agent, model_label ?? model, effort && `${effort} effort`];
  return parts.filter(Boolean).join(" · ");
}

/** What Core counted under the run's token; null while it has counted nothing. `state` is the
 * job's: a working run shows no counts until it has stored something. */
export function countWords(run: RunInfo, state?: string): string | null {
  const writes = run.gate_writes;
  if (!writes) return null;
  const stored = { map: writes.maps, write: writes.questions, grade: writes.reviews }[run.flow];
  if (!stored && (state === "running" || state === "cancelling")) return null;
  if (run.flow === "map") return writes.maps ? "Stored the map" : "Stored no map";
  const count = (n: number, noun: string) => `${n} ${noun}${n === 1 ? "" : "s"}`;
  if (run.flow === "grade") return `Reviewed ${count(writes.reviews, "answer")}`;
  return `Stored ${count(writes.questions, "question")}, ${writes.rejected} rejected`;
}

/** A run that succeeded and stored no map, no question or no review for its chore. */
export function storedNothing(job: JobInfo): boolean {
  const writes = job.run?.gate_writes;
  if (job.state !== "succeeded" || !job.run || !writes) return false;
  return !{ map: writes.maps, write: writes.questions, grade: writes.reviews }[job.run.flow];
}

/** Failed, interrupted, or stored nothing. The one rule for lines, strips and tab marks. */
export function endedBadly(job: JobInfo): boolean {
  return job.state === "failed" || job.state === "interrupted" || storedNothing(job);
}

/** Sorts the job that ended last first: a run that waited can end after one asked for later. */
export function lastFirst(a: JobInfo, b: JobInfo): number {
  const [x, y] = [a.finished_at ?? "", b.finished_at ?? ""];
  return x === y ? b.id - a.id : x < y ? 1 : -1;
}
