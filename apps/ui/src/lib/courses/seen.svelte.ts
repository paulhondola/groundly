/** What of each course the student has had on screen, kept in the browser. */
import { read, write } from "#lib/storage.js";

const key = (subject: string) => `groundly:seen:${subject}`;
// Storage raises no event in its own tab, so whatever reads a time follows this instead.
let marks = $state(0);

/** The largest finish time Core reported for a course while its page was on screen. */
export function seenAt(subject: string): string | null {
  void marks;
  return read(key(subject));
}

/** Raises the kept time; never lowers it. */
export function markSeen(subject: string, finishedAt: string): void {
  const kept = read(key(subject));
  if (kept !== null && kept >= finishedAt) return;
  write(key(subject), finishedAt);
  marks += 1;
}

/** Called when `/s/<subject>` is shown: returns the time kept before this opening. */
export function openCourse(subject: string): string | null {
  return read(key(subject));
}
