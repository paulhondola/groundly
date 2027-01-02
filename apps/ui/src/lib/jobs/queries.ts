import { type QueryClient, queryOptions } from "@tanstack/svelte-query";
import { api, UNREACHABLE } from "#lib/api/client.js";
import { message, unwrap } from "#lib/api/errors.js";
import type { components } from "#lib/api/schema.js";
import { counted } from "#lib/utils.js";

export type RunInfo = components["schemas"]["RunInfo"];
export type JobInfo = components["schemas"]["JobInfo"];

/** The states a job never leaves. */
export const FINISHED = new Set<string>(["succeeded", "failed", "interrupted", "cancelled"]);

export const jobsQuery = () =>
  queryOptions({
    queryKey: ["jobs"],
    queryFn: async () => {
      return unwrap(await api.GET("/api/jobs"), "could not list jobs");
    },
  });

export const jobQuery = (id: number) =>
  queryOptions({
    queryKey: ["jobs", id],
    queryFn: async () => {
      return unwrap(
        await api.GET("/api/jobs/{job_id}", {
          params: { path: { job_id: id } },
        }),
        "could not load the job",
      );
    },
  });

/** Core's refusal, or null once it took the request. The job list is read again either way,
 * and only the list: `exact` keeps a refusal from waiting for job details and time trees. */
export async function act(
  client: QueryClient,
  request: () => Promise<{ error?: unknown }>,
  fallback: string,
): Promise<string | null> {
  let text: string | null = null;
  try {
    const { error } = await request();
    if (error) text = message(error, fallback);
  } catch {
    text = UNREACHABLE;
  }
  await client.invalidateQueries({ queryKey: ["jobs"], exact: true });
  return text;
}

/** The word on the button that stops a running job or takes a waiting one out of its queue. */
export const stopWord = (job: Pick<JobInfo, "kind" | "state">) =>
  job.state !== "queued" ? "Stop" : job.kind === "run" ? "Remove" : "Cancel";

export const stopJob = (client: QueryClient, id: number) =>
  act(
    client,
    () => api.POST("/api/jobs/{job_id}/cancel", { params: { path: { job_id: id } }, body: {} }),
    `could not stop job ${id}`,
  );

export const retryJob = (client: QueryClient, id: number) =>
  act(
    client,
    () => api.POST("/api/jobs/{job_id}/retry", { params: { path: { job_id: id } }, body: {} }),
    `could not retry job ${id}`,
  );

// A constant: asking Core for the agents would start the services, and a strip only reads the job.
const AGENTS: Record<string, string> = { claude: "Claude", codex: "Codex" };

/** Who ran it, such as "Claude · Opus · high effort". A default has no part of its own. */
export function agentWords({ agent, model, model_label, effort }: RunInfo): string {
  const parts = [AGENTS[agent] ?? agent, model_label ?? model, effort && `${effort} effort`];
  return parts.filter(Boolean).join(" · ");
}

const STEP_WORDS = new Map([
  ["outline", "Reading the course outline"],
  ["search", "Searching the course"],
  ["get_page", "Reading a page"],
  ["submit_tree", "Saving the topic map"],
  ["topic", "Reading the topic"],
  ["progress", "Checking your progress"],
  ["submit_questions", "Saving questions"],
  ["answers_to_review", "Reading your answers"],
  ["review_answers", "Saving the reviews"],
]);

/** The page's sentence for a step. A tool's name comes from the agent and is never shown. */
export function runWords(tool: string, state: string): string {
  const words = STEP_WORDS.get(tool) ?? "Using a tool";
  return state === "failed" ? `${words} did not work` : words;
}

/** What Core counted under the run's token; null while it has counted nothing. `state` is the
 * job's: a working run shows no counts until it has stored something. */
export function countWords(run: RunInfo, state?: string): string | null {
  const writes = run.gate_writes;
  if (!writes) return null;
  const stored = { map: writes.maps, write: writes.questions, grade: writes.reviews }[run.flow];
  if (!stored && (state === "running" || state === "cancelling")) return null;
  if (run.flow === "map") return writes.maps ? "Stored the map" : "Stored no map";
  if (run.flow === "grade") return `Reviewed ${counted(writes.reviews, "answer")}`;
  return `Stored ${counted(writes.questions, "question")}, ${writes.rejected} rejected`;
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
