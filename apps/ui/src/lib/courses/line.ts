import { endedBadly, FINISHED, type JobInfo, lastFirst, storedNothing } from "#lib/jobs/queries.js";
import type { components } from "#lib/api/schema.js";
import type { Unfinished } from "#lib/practice/session.svelte.js";

type SubjectList = components["schemas"]["SubjectList"];
type SubjectInfo = components["schemas"]["SubjectInfo"];
type Standing = components["schemas"]["Standing"];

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
  if (job.kind === "import") {
    const { done, total } = job.progress ?? {};
    return total ? `Importing, ${Math.floor((done! * 100) / total)}%` : "Importing";
  }
  const counted = (words: string, n: number | undefined, unit: string) =>
    n ? `${words}, ${n} ${unit}` : words;
  if (flow === "map") return "Making the map";
  if (flow === "write")
    return counted("Writing questions", job.run?.gate_writes?.questions, "stored");
  if (flow === "grade") return counted("Grading answers", job.run?.gate_writes?.reviews, "graded");
  return counted("Reading files", job.files?.read, "read");
}

/** A job has ended when it finished in any way but cancelled: a job the student stopped never
 * hides an earlier failure. */
const ended = (job: JobInfo) => FINISHED.has(job.state) && job.state !== "cancelled";

const newestReading = (jobs: JobInfo[]): JobInfo | undefined =>
  jobs.filter((j) => j.kind !== "run" && ended(j)).toSorted(lastFirst)[0];

/** What to say of the course's newest ended index or import job, or null when it ended well. */
export function endedReading(
  course: SubjectInfo | undefined,
  jobs: JobInfo[],
): {
  job: JobInfo;
  text: "Reading stopped early" | "Import failed" | "Import stopped early";
} | null {
  const job = newestReading(jobs);
  if (!job || job.state === "succeeded") return null;
  if (job.kind === "index") return { job, text: "Reading stopped early" };
  if (job.state === "failed") return { job, text: "Import failed" };
  // An import asked for before the course was made was placed: it made the course anew.
  return course && job.created_at > course.created_at
    ? { job, text: "Import stopped early" }
    : null;
}

export interface Facts {
  name: string;
  /** Undefined when it is under `broken`. */
  course: SubjectInfo | undefined;
  brokenCourse: boolean;
  standing: Standing | undefined;
  brokenStanding: boolean;
  /** The job list and the standings were each read once. */
  ready: boolean;
  /** This course's, from `jobsOf`. */
  jobs: JobInfo[];
  seen: string | null;
  /** Its page is on screen. */
  open: boolean;
  unfinished: Unfinished | null;
}

export interface Line {
  text: string;
  tone: "calm" | "live" | "waiting" | "news" | "trouble";
  /** The job that Stop or Cancel acts on. */
  job?: JobInfo;
}

const NOTHING = { map: "Made no map", write: "Wrote no questions", grade: "Graded no answers" };
const BROKE = {
  map: "Making the map failed",
  write: "Writing questions failed",
  grade: "Grading answers failed",
};

const some = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;

/** The job that is working, stopping or waiting, in the order the lines beat each other. */
function unfinishedJob(jobs: JobInfo[]): JobInfo | undefined {
  const live = jobs.filter((j) => !FINISHED.has(j.state)).toSorted((a, b) => a.id - b.id);
  const working = live.filter((j) => j.state === "running");
  return (
    working.find((j) => j.kind === "index") ??
    working.find((j) => j.kind === "run") ??
    working[0] ??
    live.find((j) => j.state === "cancelling") ??
    // With several waiting, the one that starts first: the reading or import, or the oldest run.
    live.find((j) => j.kind !== "run") ??
    live[0]
  );
}

/**
 * The import to show for a name no course has, or null. `readAt` is when the course list was read:
 * one that succeeded since keeps showing until a list that holds its course arrives.
 */
export function importOf(
  name: string,
  list: SubjectList | undefined,
  jobs: JobInfo[],
  readAt: number,
): JobInfo | null {
  const lower = name.toLowerCase();
  const same = (other: string) => other.toLowerCase() === lower;
  if (!list || [...list.subjects, ...list.broken].some((c) => same(c.name))) return null;
  const mine = jobs.filter((j) => same(j.subject));
  const live = unfinishedJob(mine);
  if (live) return live.kind === "import" ? live : null;
  const job = newestReading(mine);
  if (job?.kind !== "import") return null;
  if (job.state !== "succeeded") return job;
  return Date.parse(job.finished_at ?? "") > readAt ? job : null;
}

/** `importOf` for every name an import has, ignoring case. */
export function newImports(
  list: SubjectList | undefined,
  jobs: JobInfo[],
  readAt: number,
): JobInfo[] {
  const names = new Map(
    jobs.filter((j) => j.kind === "import").map((j) => [j.subject.toLowerCase(), j.subject]),
  );
  return [...names.values()].flatMap((name) => importOf(name, list, jobs, readAt) ?? []);
}

/** The line of an import into a course that doesn't exist. */
export function importLine(job: JobInfo): Line {
  if (!FINISHED.has(job.state)) {
    const tone = job.state === "queued" ? "waiting" : "live";
    return { text: jobWords(job), tone, job };
  }
  if (job.state === "succeeded") return { text: "Importing", tone: "live" };
  const text = job.state === "failed" ? "Import failed" : "Import stopped early";
  return { text, tone: "trouble" };
}

/** The line of a failure that finished since the course was last opened, or null. */
function failureOf({ course, jobs, seen }: Facts): string | null {
  const news = (job: JobInfo) => seen === null || (job.finished_at ?? "") > seen;

  const reading = newestReading(jobs);
  if (reading && news(reading)) {
    const failed = reading.files?.failed;
    if (reading.kind === "index" && reading.state === "succeeded" && failed)
      return `${some(failed, "file", "files")} couldn't be read`;
    const early = endedReading(course, jobs);
    if (early) return early.text;
  }

  // Only the newest ended run of each chore and topic counts.
  const newest = new Map<string, JobInfo>();
  for (const job of jobs.filter((j) => j.run && ended(j)).toSorted(lastFirst)) {
    const chore = `${job.run!.flow}/${job.run!.topic_id}`;
    if (!newest.has(chore)) newest.set(chore, job);
  }
  const bad = [...newest.values()].filter((j) => endedBadly(j) && news(j)).toSorted(lastFirst)[0];
  if (!bad) return null;
  return (storedNothing(bad) ? NOTHING : BROKE)[bad.run!.flow];
}

/** The one line under a course: the first that holds. It reads nothing itself. */
export function lineOf(facts: Facts): Line | null {
  const { course, standing, jobs, seen, open, unfinished } = facts;
  if (facts.brokenCourse) return { text: "Can't be opened", tone: "trouble" };

  const job = unfinishedJob(jobs);
  if (job) {
    const tone = job.state === "queued" ? "waiting" : "live";
    return { text: jobWords(job), tone, job };
  }

  if (!open) {
    const failure = failureOf(facts);
    if (failure) return { text: failure, tone: "trouble" };
  }
  if (unfinished)
    return { text: `Unfinished test, ${unfinished.answered} of ${unfinished.asked}`, tone: "calm" };
  if (standing?.awaiting_review)
    return {
      text: `${some(standing.awaiting_review, "answer", "answers")} not graded yet`,
      tone: "news",
    };
  if (!open && seen !== null) {
    const stored = jobs
      .filter((j) => j.run?.flow === "write" && (j.finished_at ?? "") > seen)
      .reduce((sum, j) => sum + (j.run!.gate_writes?.questions ?? 0), 0);
    if (stored) return { text: some(stored, "new question", "new questions"), tone: "news" };
  }
  if (course?.sources.some((s) => s.mode === "linked" && !s.available))
    return { text: "Folder not connected", tone: "calm" };
  if (course?.waiting)
    return { text: `${some(course.waiting, "file", "files")} not read yet`, tone: "trouble" };
  if (course && !course.mapped) return { text: "No topic map yet", tone: "calm" };
  if (facts.brokenStanding) return { text: "Progress can't be read", tone: "trouble" };
  if (facts.ready && standing?.topics)
    return { text: `${standing.mastered} of ${standing.topics} mastered`, tone: "calm" };
  return null;
}
