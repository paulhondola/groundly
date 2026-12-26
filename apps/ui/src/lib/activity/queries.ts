import { queryOptions } from "@tanstack/svelte-query";
import { api } from "#lib/api/client.js";
import { message } from "#lib/api/errors.js";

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
