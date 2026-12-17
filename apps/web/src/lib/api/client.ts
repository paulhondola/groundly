import createClient from "openapi-fetch";
import type { paths } from "./schema.js";

/** Core's /api, typed from the committed OpenAPI document. Same origin as the page. */
export const api = createClient<paths>({ baseUrl: "" });

/** What a request that never reached Core shows: the server stopped or the network is down. */
export const UNREACHABLE = "Groundly isn't reachable — check that it is running: groundly start";

// Queries show an error's message, which would otherwise be the browser's "Failed to fetch".
api.use({ onError: () => new Error(UNREACHABLE) });
