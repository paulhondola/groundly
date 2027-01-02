import { queryOptions } from "@tanstack/svelte-query";
import { api } from "#lib/api/client.js";
import { message, unwrap } from "#lib/api/errors.js";

export const treeQuery = (subject: string) =>
  queryOptions({
    queryKey: ["tree", subject],
    queryFn: async () => {
      return unwrap(
        await api.GET("/api/subjects/{subject}/tree", {
          params: { path: { subject } },
        }),
        `could not load ${subject}`,
      );
    },
  });

export const progressQuery = (subject: string) =>
  queryOptions({
    queryKey: ["progress", subject],
    queryFn: async () => {
      return unwrap(
        await api.GET("/api/subjects/{subject}/progress", {
          params: { path: { subject } },
        }),
        `could not load the progress of ${subject}`,
      );
    },
  });

export const attemptsQuery = (subject: string) =>
  queryOptions({
    queryKey: ["attempts", subject],
    queryFn: async () => {
      const answer = await api.GET("/api/subjects/{subject}/attempts", {
        params: { path: { subject } },
      });
      // A definitive absence replaces previously cached past-test links.
      if (answer.response.status === 404)
        return { notFound: message(answer.error, `could not load the tests of ${subject}`) };
      return unwrap(answer, `could not load the tests of ${subject}`);
    },
  });

export const attemptQuery = (subject: string, id: number) =>
  queryOptions({
    queryKey: ["attempt", subject, id],
    queryFn: async () => {
      const answer = await api.GET("/api/subjects/{subject}/attempts/{attempt_id}", {
        params: { path: { subject, attempt_id: id } },
      });
      // A definitive absence replaces previously cached result data; a transient failure
      // continues to expose the last successful read with its error.
      if (answer.response.status === 404)
        return { notFound: message(answer.error, "could not load this result") };
      return unwrap(answer, "could not load this result");
    },
  });
