/* Keeps a copy of the site in the visitor's browser, so that changing pages needs no network. Each build
   has its own copy, saved whole or not at all. */
import { dev, version } from "$app/env";
import { assets, immutable } from "$app/manifest";
import { self } from "$app/service-worker";

import { PAGES } from "#lib/pages.ts";

const COPY = `groundly-site-${version}`;
const UNSEEN = ["share.png", "llms.txt", "sitemap.xml"]; // only crawlers and agents read these

/** This script is at the site's root, so every path starts from it, under any folder. */
const address = (path: string) => new URL(path, self.location.href).href;

const pages = Object.values(PAGES).map(({ href }) => address(href));
const files = [...immutable, ...assets.filter(({ path }) => !UNSEEN.includes(path))].map(
  ({ path }) => address(path),
);

async function save() {
  const copy = await caches.open(COPY);
  // reload: the browser's own cache may still hold files of the build before.
  await copy.addAll([...pages, ...files].map((url) => new Request(url, { cache: "reload" })));
  await self.skipWaiting();
}

async function answer(request: Request) {
  const { origin, pathname } = new URL(request.url);
  const url = origin + pathname;
  const copy = await caches.open(COPY);
  return (await copy.match(url === address("./") ? address("index.html") : url)) ?? fetch(request);
}

// The dev server registers this too, where a copy would hide every edit.
if (!dev) {
  self.addEventListener("install", (event) => event.waitUntil(save()));
  self.addEventListener("activate", (event) => event.waitUntil(self.clients.claim()));
  self.addEventListener("fetch", (event) => {
    const { method, url } = event.request;
    if (method === "GET" && url.startsWith(address("./"))) event.respondWith(answer(event.request));
  });
}
