import createClient from "openapi-fetch";
import type { paths } from "./schema.js";

/** Core's /api, typed from the committed OpenAPI document. Same origin as the page. */
export const api = createClient<paths>({ baseUrl: "" });
