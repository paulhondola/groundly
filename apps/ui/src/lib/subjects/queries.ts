import { queryOptions } from "@tanstack/svelte-query";
import { api } from "#lib/api/client.js";
import { unwrap } from "#lib/api/errors.js";

export const subjectsQuery = () =>
  queryOptions({
    queryKey: ["subjects"],
    queryFn: async () => {
      return unwrap(await api.GET("/api/subjects"), "could not list subjects");
    },
  });

export const outlineQuery = (subject: string) =>
  queryOptions({
    queryKey: ["outline", subject],
    queryFn: async () => {
      return unwrap(
        await api.GET("/api/subjects/{subject}/outline", {
          params: { path: { subject } },
        }),
        `could not load ${subject}`,
      );
    },
  });

export const indexesQuery = (subject: string) =>
  queryOptions({
    queryKey: ["indexes", subject],
    queryFn: async () => {
      return unwrap(
        await api.GET("/api/subjects/{subject}/indexes", {
          params: { path: { subject } },
        }),
        `could not list the indexes of ${subject}`,
      );
    },
  });

// Read afresh at each opening. The course's name stays second in the key, so a finished job of the
// course reads it again.
export const exportInfoQuery = (subject: string, open: boolean) =>
  queryOptions({
    queryKey: ["export-info", subject],
    enabled: open,
    staleTime: 0,
    gcTime: 0,
    queryFn: async () => {
      return unwrap(
        await api.GET("/api/subjects/{subject}/export/info", {
          params: { path: { subject } },
        }),
        `could not read what ${subject} would share`,
      );
    },
  });

/**
 * A search runs only when it is asked for, because it starts a service: no focus, reconnect or
 * return to the tab repeats it, and it isn't kept once it leaves the screen.
 */
export const searchQuery = (subject: string, q: string | null) =>
  queryOptions({
    queryKey: ["search", subject, q],
    enabled: q !== null,
    queryFn: async () => {
      return unwrap(
        await api.GET("/api/subjects/{subject}/search", {
          params: { path: { subject }, query: { q: q! } },
        }),
        "search failed",
      );
    },
    staleTime: Number.POSITIVE_INFINITY,
    gcTime: 0,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
  });
