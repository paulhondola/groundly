import { queryOptions } from "@tanstack/svelte-query";
import { api } from "#lib/api/client.js";
import { message } from "#lib/api/errors.js";

export const subjectsQuery = () =>
  queryOptions({
    queryKey: ["subjects"],
    queryFn: async () => {
      const { data, error } = await api.GET("/api/subjects");
      if (error) throw new Error(message(error, "could not list subjects"));
      return data;
    },
  });
