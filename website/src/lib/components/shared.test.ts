import { createRawSnippet } from "svelte";
import { render } from "svelte/server";
import { expect, test } from "vite-plus/test";

import SitePage from "./SitePage.svelte";
import Start from "./Start.svelte";

type Current = "study" | "research" | "engineering";

const children = createRawSnippet(() => ({ render: () => "<p>content</p>" }));

const HOME = ["index.html", "Groundly home"] as const;
const PAGES = {
  study: {
    brand: ["#top", "Groundly, top of page"],
    nav: ["#top", "research.html", "engineering.html"],
    footer: ["Research", "Engineering", "GitHub"],
  },
  research: {
    brand: HOME,
    nav: ["index.html", "research.html", "engineering.html"],
    footer: ["Study", "Engineering", "GitHub"],
  },
  engineering: {
    brand: HOME,
    nav: ["index.html", "research.html", "engineering.html"],
    footer: ["Study", "Research", "GitHub"],
  },
} as const;

/** Every link in a piece of HTML: its attributes and its text without tags. */
const links = (html: string) =>
  [...html.matchAll(/<a\b([^>]*)>(.*?)<\/a>/gs)].map(([, attributes, inner]) => ({
    href: /href="([^"]*)"/.exec(attributes)![1],
    label: /aria-label="([^"]*)"/.exec(attributes)?.[1],
    rel: /rel="([^"]*)"/.exec(attributes)?.[1],
    current: /aria-current="([^"]*)"/.exec(attributes)?.[1],
    text: inner.replace(/<[^>]*>/g, "").trim(),
  }));

const part = (html: string, tag: string) => new RegExp(`<${tag}\\b.*</${tag}>`, "s").exec(html)![0];

test.each(Object.keys(PAGES) as Current[])("the %s page has its links", (current) => {
  const { head, body } = render(SitePage, {
    props: { current, title: "A title", description: "A description", children },
  });
  const expected = PAGES[current];
  const [brand, ...nav] = links(part(body, "header"));
  expect([brand.href, brand.label]).toEqual(expected.brand);
  expect(nav.map((a) => a.text)).toEqual(["Study", "Research", "Engineering", ""]);
  expect(nav.slice(0, 3).map((a) => a.href)).toEqual(expected.nav);
  expect(nav[3].label).toBe("GitHub");
  expect(nav.map((a) => a.current)).toEqual(
    ["study", "research", "engineering", ""].map((id) => (id === current ? "page" : undefined)),
  );
  expect(links(part(body, "footer")).map((a) => a.text)).toEqual(expected.footer);
  for (const link of links(body).filter((a) => a.href.endsWith(".html")))
    expect(link.rel).toBe("external");

  expect(body).toContain("<p>content</p>");
  expect(/<main[^>]*id="top"/.test(body)).toBe(current === "study");

  expect(head).toContain("<title>A title</title>");
  expect(head).toContain('<meta name="description" content="A description"');
  expect(head).toContain('<meta property="og:type" content="website"');
  expect(head).toContain('<meta property="og:title" content="A title"');
  expect(head).toContain('<meta property="og:description" content="A description"');
  const site = "https://paulhondola.github.io/groundly/";
  const url =
    site + { study: "", research: "research.html", engineering: "engineering.html" }[current];
  expect(head).toContain(`<link rel="canonical" href="${url}"`);
  expect(head).toContain(`<meta property="og:url" content="${url}"`);
  expect(head).toContain(`<link rel="describedby" href="${site}llms.txt"`);
  expect(head).toContain(`<meta property="og:image" content="${site}share.png"`);
  expect(head).toMatch(/<meta property="og:image:alt" content="[^"]+"/);
  expect(head).toContain('<meta name="twitter:card" content="summary_large_image"');
});

test("the social description replaces the description in og:description only", () => {
  const { head } = render(SitePage, {
    props: { current: "study", title: "T", description: "Long", social: "Short", children },
  });
  expect(head).toContain('<meta name="description" content="Long"');
  expect(head).toContain('<meta property="og:description" content="Short"');
});

test("the closing section holds every command with its copy button", () => {
  const { body } = render(Start, { props: { title: ["Run it", "yourself"], lead: "A lead" } });
  expect(body).toContain('id="start"');
  expect(body).toContain('id="cmds"');
  for (const command of [
    "uv tool install groundly",
    "groundly start",
    "groundly index apd ~/Courses/parallel-algorithms",
    "claude mcp add --scope user groundly -- groundly mcp",
    "groundly skill install",
  ]) {
    expect(body).toMatch(new RegExp(`<code[^>]*>${command}</code>`));
    expect(body).toContain(`aria-label="Copy: ${command}"`);
  }
});
