import { endedBadly, FINISHED, type JobInfo, lastFirst } from "#lib/jobs/queries.js";

/** When the current path was entered. A run that ended since then still shows its strip. */
let entered = $state(Date.now());

export const enteredAt = () => entered;

export function enter(): void {
  entered = Date.now();
}

/** `opened` is the time kept before this opening; undefined away from the course page. */
export function shows(run: JobInfo, opened: string | null | undefined): boolean {
  if (!FINISHED.has(run.state)) return true;
  const finished = run.finished_at ?? "";
  if (Date.parse(finished) >= enteredAt()) return true;
  if (opened === undefined) return false;
  // With no time kept, only a run that ended badly is news.
  return opened === null ? endedBadly(run) : finished > opened;
}

/** The run whose strip stands for one chore and topic, or undefined. */
export function stripOf(runs: JobInfo[], opened: string | null | undefined): JobInfo | undefined {
  const live = runs.find((run) => !FINISHED.has(run.state));
  if (live) return live;
  const ended = runs.toSorted(lastFirst);
  // A stopped run never hides an earlier failure.
  const spoken = ended.find((run) => run.state !== "cancelled");
  if (spoken && endedBadly(spoken) && shows(spoken, opened)) return spoken;
  return ended[0] && shows(ended[0], opened) ? ended[0] : undefined;
}
