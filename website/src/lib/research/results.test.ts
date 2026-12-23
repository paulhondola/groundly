import { expect, test } from "vite-plus/test";

import page from "../../routes/research/+page.svelte?raw";
import census from "./Census.svelte?raw";
import * as results from "./results.ts";

// The page shows the same words either way, so this looks at where they are written.
test("sentences about the measurements are written beside their data, not in the markup", () => {
  const markup = `${page} ${census}`.replace(/\s+/g, " ");
  const data = Object.values(results).filter((value) => typeof value === "string");
  for (const clause of [
    "two of them invented text",
    "Query 3 moved",
    "took 241 s",
    "come from one scanned course",
    "between the second and third rows",
    "one course on one 16 GB M1 Pro",
    "median of three runs",
    "in the top eight most often",
  ]) {
    expect(markup).not.toContain(clause);
    expect(data.filter((value) => value.includes(clause))).toHaveLength(1);
  }
});

test("the short answer takes every number from the data", () => {
  const short = /<section[^>]*id="short".*?<\/section>/s.exec(page)![0];
  const written = short.replace(/<[^>]*>|\{[^}]*\}/g, "");
  expect(written).toContain("was a tie");
  expect(written).not.toMatch(/\d/);
});
