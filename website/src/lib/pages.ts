/* The site's address and its pages. sitemap.xml, llms.txt and the tests keep their own lists, so that
   the tests can compare them. */

/** Where the site is published, whatever address this copy is served from. */
export const SITE = "https://paulhondola.github.io/groundly/";

/** In the footer's order; the top bar places its own links. An address is relative, so it works under any folder. */
export const PAGES = {
  study: { href: "index.html", name: "Study" },
  research: { href: "research.html", name: "Research" },
  engineering: { href: "engineering.html", name: "Engineering" },
};

export type PageId = keyof typeof PAGES;
