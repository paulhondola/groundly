/** OCR scores, counted the way Groundly's benchmark does: words of three letters or more, repeats included. */
export const PAGE =
  "Dynamic scheduling splits the loop into small chunks. Each thread asks for a new chunk when it finishes the last one. Fast threads never wait for slow ones.";

export const MISTAKES: readonly { name: string; reading: string; why: string }[] = [
  {
    name: "No mistakes",
    reading: PAGE,
    why: "Every word matches, so every score is 1.",
  },
  {
    name: "Misread letters",
    reading:
      "Dynamic schedu1ing splits the loop into srnall chunks. Each thread asks for a new chunk when it finlshes the last one. Fast threacls never wait for slow ones.",
    why: "A 1 for an l, or rn for an m, looks almost right to a person. To search it’s a different word, so every score drops.",
  },
  {
    name: "Invented sentence",
    reading: PAGE + " The compiler picks the best number of threads.",
    why: "Nothing is missing, so recall stays at 1. Precision shows that the engine made something up.",
  },
  {
    name: "Missed line",
    reading: PAGE.replace(/ Fast.*/, ""),
    why: "Everything it read is right, so precision stays at 1. Recall shows that part of the page never arrived.",
  },
  {
    name: "Mixed-up columns",
    reading:
      "Dynamic scheduling splits a new chunk when it finishes the loop into small chunks. the last one. Fast threads never Each thread asks for wait for slow ones.",
    why: "Every word is there, so recall and precision stay at 1. Only the word pairs show that it read across two columns instead of down each one.",
  },
];

const isScored = (word: string) => [...word].length > 2;
const wordsOf = (text: string) =>
  (
    text
      .normalize("NFC")
      .toLowerCase()
      .match(/[\p{L}\p{N}_]+/gu) ?? []
  ).filter(isScored);
const pairsOf = (words: string[]) => words.slice(1).map((word, i) => `${words[i]} ${word}`);

function tally(items: string[]): Map<string, number> {
  const counts = new Map<string, number>();
  for (const item of items) counts.set(item, (counts.get(item) ?? 0) + 1);
  return counts;
}

/** The share of these items that also appear in the others. */
function share(items: string[], others: string[]): number {
  const available = tally(others);
  let found = 0;
  for (const [item, n] of tally(items)) found += Math.min(n, available.get(item) ?? 0);
  return found / items.length;
}

function f1(reference: string[], reading: string[]): number {
  const recall = share(reference, reading);
  const precision = share(reading, reference);
  return recall + precision ? (2 * recall * precision) / (recall + precision) : 0;
}

/** words and pairs are F1 scores, over words and over neighbouring word pairs. */
export function score(page: string, reading: string) {
  const reference = wordsOf(page);
  const read = wordsOf(reading);
  return {
    recall: share(reference, read),
    precision: share(read, reference),
    words: f1(reference, read),
    pairs: f1(pairsOf(reference), pairsOf(read)),
  };
}

/** The text in pieces, with every scored word the other text doesn't have marked as missing. */
export function marked(text: string, other: string): { text: string; missing: boolean }[] {
  const left = tally(wordsOf(other));
  return text.split(/([\p{L}\p{N}_]+)/u).map((piece) => {
    const word = piece.toLowerCase();
    if (!/\p{L}/u.test(piece) || !isScored(piece)) return { text: piece, missing: false };
    const count = left.get(word);
    if (!count) return { text: piece, missing: true };
    left.set(word, count - 1);
    return { text: piece, missing: false };
  });
}
