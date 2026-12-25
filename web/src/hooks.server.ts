import type { Handle } from "@sveltejs/kit/hooks";

import { building } from "$app/env";
import { resolve as address } from "$app/paths";

/** The built 404 page is empty until its scripts run, so it gets a title, and what to show without scripts. */
export const handle: Handle = ({ event, resolve }) => {
  // While building, only that page has no route.
  if (!building || event.route.id) return resolve(event);
  return resolve(event, {
    transformPageChunk: ({ html }) =>
      html
        .replace("</head>", "<title>Groundly: page not found</title></head>")
        .replace(
          "<body>",
          `<body><noscript><main class="band"><div class="in"><h1>Page not found</h1><p class="lead"><a href="${address("/")}">Go to the study page</a></p></div></main></noscript>`,
        ),
  });
};
