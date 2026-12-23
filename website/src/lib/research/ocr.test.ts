import { expect, test } from "vite-plus/test";

import recorded from "../../../recorded/research.json";
import { marked, MISTAKES, PAGE, score } from "./ocr.ts";

const missing = (text: string, other: string) =>
  marked(text, other)
    .filter((piece) => piece.missing)
    .map((piece) => piece.text);

test("each mistake scores and marks as the old page did", () => {
  const got = MISTAKES.map(({ name, reading, why }) => {
    const { recall, precision, words, pairs } = score(PAGE, reading);
    return {
      name,
      scores: [recall, precision, words, pairs].map((value) => value.toFixed(2)),
      page: missing(PAGE, reading),
      got: missing(reading, PAGE),
      why,
    };
  });
  expect(got).toEqual(recorded.ocr);
});

test("marking keeps the whole text", () => {
  for (const { reading } of MISTAKES)
    expect(
      marked(reading, PAGE)
        .map((piece) => piece.text)
        .join(""),
    ).toBe(reading);
});
