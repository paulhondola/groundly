import { FINISHED, type JobInfo, lastFirst } from "#lib/jobs/queries.js";
import type { components } from "#lib/api/schema.js";

type SubjectList = components["schemas"]["SubjectList"];
type SubjectInfo = components["schemas"]["SubjectInfo"];

/**
 * The jobs of the course `name`. A job belongs to the course with exactly its name, or else to the
 * one that differs only in case. One that finished before the course was created belongs to an
 * earlier course of that name. While the course list is unread, nobody can say whose a finished
 * job is, so only unfinished ones of exactly that name are given.
 */
export function jobsOf(name: string, list: SubjectList | undefined, jobs: JobInfo[]): JobInfo[] {
  if (!list) return jobs.filter((job) => job.subject === name && !FINISHED.has(job.state));
  // A broken course has no creation time, so it keeps all its jobs.
  const courses: { name: string; created_at?: string }[] = [...list.subjects, ...list.broken];
  return jobs.filter((job) => {
    const course =
      courses.find((c) => c.name === job.subject) ??
      courses.find((c) => c.name.toLowerCase() === job.subject.toLowerCase());
    if (course?.name !== name) return false;
    // Both times are Core's UTC ISO strings, which sort as text.
    return !(job.finished_at && course.created_at && job.finished_at < course.created_at);
  });
}

/** The words for a job that hasn't ended: waiting, working or stopping. */
export function jobWords(job: JobInfo): string {
  if (job.state === "cancelling") return "Stopping";
  const flow = job.run?.flow;
  if (job.state === "queued") {
    if (flow)
      return `Waiting to ${{ map: "make the map", write: "write questions", grade: "grade answers" }[flow]}`;
    return job.kind === "import" ? "Waiting to import" : "Waiting to read files";
  }
  if (job.kind === "import") return "Importing";
  const counted = (words: string, n: number | undefined, unit: string) =>
    n ? `${words}, ${n} ${unit}` : words;
  if (flow === "map") return "Making the map";
  if (flow === "write")
    return counted("Writing questions", job.run?.gate_writes?.questions, "stored");
  if (flow === "grade") return counted("Grading answers", job.run?.gate_writes?.reviews, "graded");
  return counted("Reading files", job.files?.read, "read");
}

/** What to say of the course's newest ended index or import job, or null when it ended well. */
export function endedReading(
  course: SubjectInfo | undefined,
  jobs: JobInfo[],
): {
  job: JobInfo;
  text: "Reading stopped early" | "Import failed" | "Import stopped early";
} | null {
  // A stopped job never hides an earlier failure.
  const [job] = jobs
    .filter((j) => j.kind !== "run" && FINISHED.has(j.state) && j.state !== "cancelled")
    .toSorted(lastFirst);
  if (!job || job.state === "succeeded") return null;
  if (job.kind === "index") return { job, text: "Reading stopped early" };
  if (job.state === "failed") return { job, text: "Import failed" };
  // An import asked for before the course was made was placed: it made the course anew.
  return course && job.created_at > course.created_at
    ? { job, text: "Import stopped early" }
    : null;
}
