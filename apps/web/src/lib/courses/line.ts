import { FINISHED, type JobInfo } from "#lib/jobs/queries.js";
import type { components } from "#lib/api/schema.js";

type SubjectList = components["schemas"]["SubjectList"];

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
