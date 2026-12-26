/* Keeps a copy of the site in the visitor's browser, so that changing pages needs no network. Each build
   has its own copy, saved whole or not at all. */
import { dev, version } from "$app/env";
import { assets, immutable } from "$app/manifest";
import { self } from "$app/service-worker";

import { PAGES } from "#lib/pages.ts";

const OURS = "groundly-site-"; // other sites share this one's origin, and its caches
const COPY = OURS + version;
const UNSEEN = ["share.png", "llms.txt", "sitemap.xml"]; // only crawlers and agents read these

/** This script is at the site's root, so every path starts from it, under any folder. */
const address = (path: string) => new URL(path, self.location.href).href;

const pages = Object.values(PAGES).map(({ href }) => address(href));
const files = [...immutable, ...assets.filter(({ path }) => !UNSEEN.includes(path))].map(
  ({ path }) => address(path),
);

async function save() {
  try {
    const copy = await caches.open(COPY);
    // reload: the browser's own cache may still hold files of the build before.
    await copy.addAll([...pages, ...files].map((url) => new Request(url, { cache: "reload" })));
    for (const page of pages) {
      const html = await (await copy.match(page))!.text();
      // A publish caught half-way: the page would stay old until the next one.
      if (!html.includes(version)) throw new Error(`${page} is not from this build`);
    }
  } catch (error) {
    await caches.delete(COPY);
    throw error;
  }
  await self.skipWaiting();
}

/** The copy before this one stays until the next build: a page from it may still be loading. */
async function takeOver() {
  const names = await caches.keys(); // oldest first
  const others = names.filter((name) => name.startsWith(OURS) && name !== COPY);
  await Promise.all(others.slice(0, -1).map((name) => caches.delete(name)));
  await self.clients.claim();
}

async function saved(request: Request) {
  const { origin, pathname } = new URL(request.url);
  const url = origin + pathname;
  const copy = await caches.open(COPY);
  const found = await copy.match(url === address("./") ? address("index.html") : url);
  // Only these have a name of their own in each build, so the copy before can't give a wrong one.
  return found ?? (pathname.includes("/immutable/") ? caches.match(url) : undefined);
}

async function answer(request: Request) {
  // Storage can fail, and the network still has the page.
  return (await saved(request).catch(() => undefined)) ?? fetch(request);
}

// The dev server registers this too, where a copy would hide every edit.
if (!dev) {
  self.addEventListener("install", (event) => event.waitUntil(save()));
  self.addEventListener("activate", (event) => event.waitUntil(takeOver()));
  self.addEventListener("fetch", (event) => {
    const { method, url } = event.request;
    if (method === "GET" && url.startsWith(address("./"))) event.respondWith(answer(event.request));
  });
}
