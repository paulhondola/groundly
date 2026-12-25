/** The counts of files a read left out, as one sentence, in the CLI's words; null when none. */
export function leftOut(waiting: number, failed: number): string | null {
  if (!waiting) {
    return failed ? `${failed} ${failed === 1 ? "file" : "files"} failed to be indexed.` : null;
  }
  const what = waiting === 1 ? "file is" : "files are";
  return `${waiting} ${what} waiting to be indexed${failed ? ` and ${failed} failed` : ""}.`;
}
