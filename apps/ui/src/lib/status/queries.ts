import { type QueryClient, queryOptions } from "@tanstack/svelte-query";
import { api, unreached } from "#lib/api/client.js";
import { message } from "#lib/api/errors.js";
import type { components } from "#lib/api/schema.js";

export type Status = components["schemas"]["Status"];

/** One status read. `status` is the last one Core gave, which this read may not have. */
export interface StatusRead {
  reached: boolean;
  status?: Status;
  /** Core's cause, when it answered with an error. */
  error?: string;
  /** When this read ended, in milliseconds since 1970. */
  at: number;
  /** When the last read that found Core gone ended. */
  goneAt?: number;
}

const KEY = ["status"];

/**
 * A read never throws: TanStack Query clears the error of a query without data at every refetch,
 * so only data can say "Core is down" from the read that found it until one gets an answer.
 */
export const statusQuery = (open: boolean) =>
  queryOptions({
    queryKey: KEY,
    queryFn: async ({ client }): Promise<StatusRead> => {
      const last = () => client.getQueryData<StatusRead>(KEY);
      const answered = () => ({ reached: true, at: Date.now(), goneAt: last()?.goneAt });
      try {
        const { data, error } = await api.GET("/api/status");
        if (error !== undefined)
          return {
            ...answered(),
            status: last()?.status,
            error: message(error, "could not read the status"),
          };
        return { ...answered(), status: data };
      } catch {
        const at = Date.now();
        return { reached: false, status: last()?.status, at, goneAt: at };
      }
    },
    refetchInterval: open ? 5000 : false,
  });

export const down = (read: StatusRead | undefined): boolean => read?.reached === false;

/** The last status read, without asking for one. */
export const statusSeen = () => queryOptions({ ...statusQuery(false), enabled: false });

/** What a read that failed says about itself. */
export interface Failed {
  error: Error | null;
  errorUpdatedAt: number;
}

/** Whether Groundly being gone explains why this read failed. True until the read is made again. */
function away({ error, errorUpdatedAt }: Failed, status: StatusRead | undefined): boolean {
  if (!unreached(error)) return false;
  return !status || status.at < errorUpdatedAt || (status.goneAt ?? 0) >= errorUpdatedAt;
}

// Both destructure the whole query first: svelte-query passes on only changes of fields that were
// read before, so a field first read behind `||` can be old.

/** The message a failed read shows. None while the page's alert says Groundly isn't running. */
export function said(
  { error, errorUpdatedAt }: Failed,
  status: StatusRead | undefined,
): string | null {
  if (!error || down(status) || away({ error, errorUpdatedAt }, status)) return null;
  return error.message;
}

/** Whether a failed read takes with it what it decides. What was read outlives Groundly. */
export function lost(
  { isError, error, data, errorUpdatedAt }: Failed & { isError: boolean; data: unknown },
  status: StatusRead | undefined,
): boolean {
  return isError && !(data !== undefined && away({ error, errorUpdatedAt }, status));
}

/** Reads the status anew. A read in flight may predate what asked for this one, so it isn't
 * reused. */
export async function readStatus(client: QueryClient): Promise<void> {
  await client.cancelQueries({ queryKey: KEY });
  await client.invalidateQueries({ queryKey: KEY });
}
