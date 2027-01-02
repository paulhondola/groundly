import { counted } from "#lib/utils.js";

/** The counts of files a read left out, as one sentence, in the CLI's words; null when none. */
export function leftOut(waiting: number, failed: number): string | null {
  if (!waiting) {
    return failed ? `${counted(failed, "file")} failed to be indexed.` : null;
  }
  return `${counted(waiting, "file is", "files are")} waiting to be indexed${failed ? ` and ${failed} failed` : ""}.`;
}
