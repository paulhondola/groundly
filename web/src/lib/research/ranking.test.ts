import { expect, test } from "vite-plus/test";

import recorded from "../../../recorded/research.json";
import { columns, explain, headline, rank, worth } from "./ranking.ts";

test("every combination of switches ranks as the old page did", () => {
  expect(recorded.ranks.length).toBe(14);
  for (const { searches, rerank, order, won, why, chart } of recorded.ranks) {
    const ranking = rank(searches, rerank);
    expect(ranking.final.map((page) => [page, worth(ranking, page)])).toEqual(order);
    expect(headline(ranking)).toBe(won);
    expect(explain(ranking)).toBe(why);
    expect(
      columns(ranking)
        .map(({ name, order }) => `${name}: ${order.map((page) => `p. ${page}`).join(", ")}`)
        .join(". "),
    ).toBe(chart);
  }
});
