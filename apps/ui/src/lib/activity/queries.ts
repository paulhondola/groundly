import { queryOptions } from "@tanstack/svelte-query";
import { api } from "#lib/api/client.js";
import { message } from "#lib/api/errors.js";
import type { components } from "#lib/api/schema.js";

export type TimeStep = components["schemas"]["TimeStep"];
/** A call's or a job's tree. `gone`: Core keeps the call no longer. */
export type Times = components["schemas"]["TimeTree"] & { gone?: boolean };

/** Services write their last steps a few seconds after a call or a job ends. */
export const LATE = 10_000;
const UNREAD = "could not read where the time went";

/** Reads again until one read, failed or not, has ended after the late steps had their time. */
const untilWritten =
  (ended: number | null) =>
  ({ state }: { state: { dataUpdatedAt: number; errorUpdatedAt: number } }) =>
    ended !== null && Math.max(state.dataUpdatedAt, state.errorUpdatedAt) < ended + LATE
      ? 2000
      : false;

/** The agents and the newest calls. No event announces a call, so it is read again while shown. */
export const activityQuery = (down: boolean) =>
  queryOptions({
    queryKey: ["activity"],
    queryFn: async () => {
      const { data, error } = await api.GET("/api/activity");
      if (error) throw new Error(message(error, "could not read the agents' calls"));
      return data;
    },
    refetchInterval: down ? false : 5000,
  });

// One type of key for both trees, so that one query can read either.
export const callTimesQuery = (id: string, ended: number) =>
  queryOptions({
    queryKey: ["activity", id] as (string | number)[],
    queryFn: async (): Promise<Times> => {
      const { data, error, response } = await api.GET("/api/activity/{call}/trace", {
        params: { path: { call: id } },
      });
      // An answer and no failure, so it takes the place of a tree read before.
      if (response.status === 404) return { trace: null, gone: true };
      if (error) throw new Error(message(error, UNREAD));
      return data;
    },
    refetchInterval: untilWritten(ended),
  });

export const jobTimesQuery = (id: number, ended: number | null) =>
  queryOptions({
    queryKey: ["jobs", id, "trace"] as (string | number)[],
    queryFn: async (): Promise<Times> => {
      const { data, error } = await api.GET("/api/jobs/{job_id}/trace", {
        params: { path: { job_id: id } },
      });
      if (error) throw new Error(message(error, UNREAD));
      return data;
    },
    refetchInterval: untilWritten(ended),
  });
