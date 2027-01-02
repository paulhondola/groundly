import { queryOptions } from "@tanstack/svelte-query";
import { api } from "#lib/api/client.js";
import { unwrap } from "#lib/api/errors.js";

/** Every course's mastery and bank marker. Under `["subjects"]`, so what rereads the course list
 * by its key rereads this too. */
export const standingsQuery = () =>
  queryOptions({
    queryKey: ["subjects", "standings"],
    queryFn: async () => {
      return unwrap(await api.GET("/api/progress"), "could not read your progress");
    },
  });
