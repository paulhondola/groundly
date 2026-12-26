/* Instead of index.ts, this removes the saved copy from each browser that has one. Published only if the copy
   causes trouble: README.md says how. */
import { self } from "$app/service-worker";

self.addEventListener("install", (event) => event.waitUntil(self.skipWaiting()));
self.addEventListener("activate", (event) =>
  event.waitUntil(
    (async () => {
      for (const name of await caches.keys())
        if (name.startsWith("groundly-site-")) await caches.delete(name);
      await self.registration.unregister();
    })(),
  ),
);
