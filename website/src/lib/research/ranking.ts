/** How the searches combine, on an invented course: each search ranks the same six pages. */
export const TARGET = 35;
export const TITLES: Readonly<Record<number, string>> = {
  12: "Chunking an array",
  33: "Static scheduling",
  35: "Dynamic scheduling",
  36: "Guided scheduling",
  41: "Thread numbering",
  47: "Mandelbrot load balance",
};
export const PAGES = Object.keys(TITLES).map(Number);

export type Column = { name: string; short?: string; order: readonly number[] }; // best first

export const SEARCHES: readonly Column[] = [
  { name: "Keywords", order: [33, 35, 12, 36, 41, 47] },
  { name: "Meaning", order: [35, 36, 47, 33, 41, 12] },
  { name: "Weighted terms", short: "Terms", order: [12, 35, 33, 41, 36, 47] },
];
const RERANKER: Readonly<Record<number, number>> = {
  35: 4.1,
  36: 2.6,
  47: 1.2,
  33: 0.9,
  41: -0.6,
  12: -1.8,
};

export type Ranking = {
  active: readonly Column[];
  rerank: boolean;
  score: Readonly<Record<number, number>>;
  combined: readonly number[];
  final: readonly number[];
};

export const place = (order: readonly number[], page: number) => order.indexOf(page) + 1;

/** Reciprocal rank fusion: each list adds 1 / (60 + place). enabled follows SEARCHES. */
export function rank(enabled: readonly boolean[], rerank: boolean): Ranking {
  const active = SEARCHES.filter((_, i) => enabled[i]);
  const score: Record<number, number> = {};
  for (const page of PAGES)
    score[page] = active.reduce((sum, { order }) => sum + 1 / (60 + place(order, page)), 0);
  const combined = [...PAGES].sort((a, b) => score[b] - score[a] || a - b);
  const reranked = [...PAGES].sort((a, b) => RERANKER[b] - RERANKER[a]);
  return { active, rerank, score, combined, final: rerank ? reranked : combined };
}

export function columns({ active, rerank, combined, final }: Ranking): Column[] {
  return [
    ...active,
    { name: "Combined", order: combined },
    ...(rerank ? [{ name: "Reranked", order: final }] : []),
  ];
}

export function headline({ final }: Ranking): string {
  const found = place(final, TARGET);
  return found === 1
    ? "Page 35 comes first."
    : `Page ${final[0]} comes first. Page 35 is number ${found}.`;
}

export function explain({ active, rerank, combined, final }: Ranking): string {
  const winner = final[0];
  if (rerank)
    return combined[0] === TARGET
      ? "The reranker reads the question and each passage together. It agrees with the fused order here and keeps p. 35 on top."
      : `Fusion alone put p. ${combined[0]} first. The reranker reads the question and each passage together, and moves p. 35 up from ${place(combined, TARGET)} to 1.`;
  if (active.length === 1)
    return {
      Keywords: `The words “chunk” and “work” appear most on p. ${winner}, which describes fixed assignment.`,
      Meaning: "Comparing meaning finds the right page without any shared keywords.",
      "Weighted terms": `Rare terms get extra weight, which favours p. ${winner}, about splitting an array.`,
    }[active[0].name]!;
  return winner === TARGET
    ? "Page 35 ranks near the top of every selected list, so its votes add up to the highest score."
    : `Page ${winner} came first in one list. Two second places score slightly less than a first and a third, so p. 35 falls to ${place(final, TARGET)}.`;
}

/** What a page's place rests on: its reranker score, or the sum of its votes. */
export function worth({ active, rerank, score }: Ranking, page: number): string {
  if (rerank) return RERANKER[page].toFixed(1);
  const votes = active.map(({ order }) => `1/${60 + place(order, page)}`).join(" + ");
  return `${votes} = ${score[page].toFixed(5)}`;
}
