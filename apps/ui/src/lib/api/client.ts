import createClient from "openapi-fetch";
import type { paths } from "./schema.js";

/** Core's /api, typed from the committed OpenAPI document. Same origin as the page. */
export const api = createClient<paths>({ baseUrl: "" });

/** What a request that never reached Core shows: the server stopped or the network is down. */
export const UNREACHABLE = "Groundly isn't reachable — check that it is running: groundly start";

/** A request that never reached Core. An answer of Core's can read the same, so test the type. */
export class Unreached extends Error {
  constructor() {
    super(UNREACHABLE);
  }
}

export const unreached = (error: unknown): boolean => error instanceof Unreached;

const listeners = new Set<() => void>();

/** Calls `listener` for every request that couldn't reach Core, the status read excepted: that
 * read is how a listener would find out. Returns a function that removes it. */
export function onUnreachable(listener: () => void): () => void {
  listeners.add(listener);
  return () => void listeners.delete(listener);
}

// Queries show an error's message, which would otherwise be the browser's "Failed to fetch".
api.use({
  onError: ({ schemaPath }) => {
    if (schemaPath !== "/api/status") for (const listener of listeners) listener();
    return new Unreached();
  },
});
