import { type QueryClient, queryOptions } from "@tanstack/svelte-query";
import { api } from "#lib/api/client.js";
import { message } from "#lib/api/errors.js";
import type { components } from "#lib/api/schema.js";

export type Status = components["schemas"]["Status"];

/** One status read. `status` is the last one Core gave, which this read may not have. */
export interface StatusRead {
  reached: boolean;
  status?: Status;
  /** Core's cause, when it answered with an error. */
  error?: string;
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
      const last = () => client.getQueryData<StatusRead>(KEY)?.status;
      try {
        const { data, error } = await api.GET("/api/status");
        if (error !== undefined)
          return {
            reached: true,
            status: last(),
            error: message(error, "could not read the status"),
          };
        return { reached: true, status: data };
      } catch {
        return { reached: false, status: last() };
      }
    },
    refetchInterval: open ? 5000 : false,
  });

export const down = (read: StatusRead | undefined): boolean => read?.reached === false;

/** Reads the status anew. A read in flight may predate what asked for this one, so it isn't
 * reused. */
export async function readStatus(client: QueryClient): Promise<void> {
  await client.cancelQueries({ queryKey: KEY });
  await client.invalidateQueries({ queryKey: KEY });
}
