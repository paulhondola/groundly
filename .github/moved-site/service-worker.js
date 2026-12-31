// Takes the place of the old site's worker, which answered from a saved copy and would never forward.
// Other sites share this one's storage, so only the old site's copies go.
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
