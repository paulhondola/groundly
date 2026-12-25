import { FINISHED, type JobInfo, lastFirst } from "#lib/jobs/queries.js";
import type { components } from "#lib/api/schema.js";

type Schemas = components["schemas"];
type JobDetail = Schemas["JobDetail"];

export interface FailedFile {
  source: string;
  path: string;
  error: string | null;
}

/** The reading could reach this source and was asked for it, so it surely went through it. */
function covers(source: string, job: JobInfo): boolean {
  return (
    job.state === "succeeded" &&
    (job.sources === null || job.sources.includes(source)) &&
    !job.unavailable_sources?.includes(source)
  );
}

/** The ended index jobs that may have covered a source, newest first, up to the first that surely
 * did. A job that wasn't asked for the source is one too: a reading after a lost index also reads
 * the sources nobody chose. */
export function candidates(source: string, jobs: JobInfo[]): JobInfo[] {
  const ended = jobs
    .filter((j) => j.kind === "index" && FINISHED.has(j.state) && j.state !== "cancelled")
    .toSorted(lastFirst);
  const sure = ended.findIndex((job) => covers(source, job));
  return sure < 0 ? ended : ended.slice(0, sure + 1);
}

/** The items of the job that covered a source: the first candidate with an item for it, or else
 * the last one. None while a newer candidate is unread, so an older job's failures never show in
 * its place. */
function coveringItems(source: string, jobs: JobInfo[], details: Map<number, JobDetail>) {
  for (const job of candidates(source, jobs)) {
    const detail = details.get(job.id);
    if (!detail) break;
    const items = detail.items.filter((item) => item.source === source);
    if (items.length > 0) return items;
  }
  return [];
}

/** Adds each file below `node` to `found`, by source and path. */
function statuses(
  node: Schemas["OutlineNode"],
  source: string,
  path: string,
  found: Map<string, string | null | undefined>,
) {
  for (const child of node.children ?? []) {
    const below = path ? `${path}/${child.name}` : child.name;
    if (child.kind === "file") found.set(`${source}\0${below}`, child.status);
    else statuses(child, source, below, found);
  }
}

/** The outline's failures joined with those of the job that covered each source. A file the
 * outline's tree shows as anything but failed has changed since that job, and is left out. */
export function failedFiles(
  outline: Schemas["SubjectOutline"],
  jobs: JobInfo[],
  details: Map<number, JobDetail>,
): FailedFile[] {
  // Once for each source and path, the outline's cause first. A NUL is in neither name.
  const found = new Map<string, FailedFile>();
  const add = (file: FailedFile) => {
    const key = `${file.source}\0${file.path}`;
    if (!found.has(key)) found.set(key, file);
  };
  outline.failed?.forEach(add);
  for (const { name } of outline.sources) {
    for (const item of coveringItems(name, jobs, details)) {
      if (item.status === "failed")
        add({ source: name, path: item.relative_path, error: item.error });
    }
  }
  const shown = new Map<string, string | null | undefined>();
  for (const source of outline.sources) statuses(source, source.name, "", shown);
  return [...found]
    .filter(([key]) => !shown.has(key) || shown.get(key) === "failed")
    .map(([, file]) => file);
}
