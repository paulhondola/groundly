import type { Reroute } from "@sveltejs/kit/hooks";

/** The pages link to each other as research.html. A build has that file, the dev server only has /research. */
export const reroute: Reroute = ({ url }) => url.pathname.replace(/(\/index)?\.html$/, "") || "/";
