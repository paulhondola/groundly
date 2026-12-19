import { queryOptions } from "@tanstack/svelte-query";
import { api } from "#lib/api/client.js";
import { message } from "#lib/api/errors.js";

export const treeQuery = (subject: string) =>
  queryOptions({
    queryKey: ["tree", subject],
    queryFn: async () => {
      const { data, error } = await api.GET("/api/subjects/{subject}/tree", {
        params: { path: { subject } },
      });
      if (error) throw new Error(message(error, `could not load ${subject}`));
      return data;
    },
  });

export const progressQuery = (subject: string) =>
  queryOptions({
    queryKey: ["progress", subject],
    queryFn: async () => {
      const { data, error } = await api.GET("/api/subjects/{subject}/progress", {
        params: { path: { subject } },
      });
      if (error) throw new Error(message(error, `could not load the progress of ${subject}`));
      return data;
    },
  });

export const attemptsQuery = (subject: string) =>
  queryOptions({
    queryKey: ["attempts", subject],
    queryFn: async () => {
      const { data, error } = await api.GET("/api/subjects/{subject}/attempts", {
        params: { path: { subject } },
      });
      if (error) throw new Error(message(error, `could not load the tests of ${subject}`));
      return data;
    },
  });

export const attemptQuery = (subject: string, id: number) =>
  queryOptions({
    queryKey: ["attempt", subject, id],
    queryFn: async () => {
      const { data, error } = await api.GET("/api/subjects/{subject}/attempts/{attempt_id}", {
        params: { path: { subject, attempt_id: id } },
      });
      if (error) throw new Error(message(error, "could not load this result"));
      return data;
    },
  });
