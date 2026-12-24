import { queryOptions } from "@tanstack/svelte-query";
import { api } from "#lib/api/client.js";
import { message } from "#lib/api/errors.js";

/** Every course's mastery and bank marker. Under `["subjects"]`, so what rereads the course list
 * by its key rereads this too. */
export const standingsQuery = () =>
  queryOptions({
    queryKey: ["subjects", "standings"],
    queryFn: async () => {
      const { data, error } = await api.GET("/api/progress");
      if (error) throw new Error(message(error, "could not read your progress"));
      return data;
    },
  });
