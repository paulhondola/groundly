/** Every measured number on the Research page is written here once, with the record it comes from. */
export type Source = { label: string; href: string };

const SPECS =
  "https://github.com/paulhondola/groundly/blob/3d0557e9502ef197970af347ccc2c2fd591a583d/docs/superpowers/specs/";
const CENSUS_URL = `${SPECS}2026-11-20-pdf-page-router-design.md#intent`;

export const SOURCES = {
  phase3: {
    label: "Phase 3 record",
    href: `${SPECS}2026-12-11-v2-phase-3-hybrid-retrieval-design.md#bench-record`,
  },
  phase5a: {
    label: "Phase 5a record",
    href: `${SPECS}2026-12-14-v2-phase-5a-pipeline-design.md#acceptance-and-fallback`,
  },
  census: { label: "Page census", href: CENSUS_URL },
  trial: { label: "Early trial", href: CENSUS_URL },
  gates: {
    label: "Measurements and limits",
    href: `${SPECS}2026-12-17-v2-phase-6a-topic-map-design.md#what-was-measured-first`,
  },
} satisfies Record<string, Source>;

export const QUERIES = 50;
export const FILES = 200;
export const QUERIES_NOTE =
  "Two queries move a hit rate by four points, so read small gaps as ties.";
export const TIMES_NOTE = `Times are from one ${FILES}-file course on a 16 GB M1 Pro, December 2026, median of three runs.`;
export const COURSE_NOTE =
  "All of this comes from one course on one 16 GB M1 Pro, in December 2026.";

/** hits: queries with the exact page in the top 8. ms: median search time. */
export const VERSIONS: readonly {
  name: string;
  hits: number;
  mrr: number;
  ms: number;
  note?: string;
  source: Source;
}[] = [
  { name: "Meaning (dense) alone", hits: 49, mrr: 0.771, ms: 38, source: SOURCES.phase3 },
  { name: "+ Weighted terms (sparse)", hits: 46, mrr: 0.69, ms: 84, source: SOURCES.phase3 },
  { name: "+ Keywords (BM25)", hits: 46, mrr: 0.707, ms: 28, source: SOURCES.phase3 },
  { name: "+ reranker", hits: 47, mrr: 0.835, ms: 624, source: SOURCES.phase3 },
  {
    name: "+ split by structure",
    hits: 48,
    mrr: 0.84,
    ms: 579,
    note: "Groundly today",
    source: SOURCES.phase5a,
  },
];
export const VERSIONS_NOTE =
  "Searching by meaning alone put the exact page in the top eight most often. Rereading the 12 best candidates moved the right page higher in the list, and it takes most of the search time.";
export const TERMS_NOTE = "Term lookup was made faster between the second and third rows.";

/**
 * Splitting by structure against the splitter before it, the last two rows of VERSIONS.
 * moves: the queries whose place changed, the better ones first; null is not in the top 8.
 * near: queries within one page, before and after.
 * seconds: indexing from nothing with the whole pipeline, one run before and the median of three after.
 * change: the difference in MRR with a 95% interval, from resampling the queries 100,000 times.
 */
export const SPLITTER: {
  moves: readonly { query: number; before: number | null; after: number | null }[];
  near: readonly [number, number];
  seconds: readonly [number, number];
  change: { low: number; middle: number; high: number };
  source: Source;
} = {
  moves: [
    { query: 32, before: 3, after: 1 },
    { query: 13, before: 2, after: 1 },
    { query: 35, before: 2, after: 1 },
    { query: 39, before: 2, after: 1 },
    { query: 18, before: null, after: 5 },
    { query: 3, before: 6, after: 5 },
    { query: 36, before: 4, after: 5 },
    { query: 9, before: 3, after: 4 },
    { query: 29, before: 2, after: 3 },
    { query: 31, before: 2, after: 3 },
    { query: 33, before: 3, after: 5 },
    { query: 12, before: 1, after: 4 },
    { query: 37, before: 1, after: 4 },
  ],
  near: [49, 50],
  seconds: [321, 257],
  change: { low: -0.057, middle: 0.005, high: 0.066 },
  source: SOURCES.phase5a,
};
/** Whether a query's right page moved up. */
export const improved = ({ before, after }: (typeof SPLITTER.moves)[number]) =>
  (before ?? 9) > (after ?? 9);
export const EXACT_ONLY_NOTE = "Query 3 moved only for the exact page.";
export const BUILD_NOTE =
  "The indexing times compare the whole pipeline, one run before with the median of three after. An earlier run of the old version took 241 s, so they don’t show that either splitter is faster.";
export const MOVES_LABEL =
  "Six queries moved up and seven moved down. Thirty-seven kept their place.";
const { low, middle, high } = SPLITTER.change;
export const INTERVAL_LABEL = `Plus ${middle.toFixed(3)}, with a 95 percent interval from minus ${Math.abs(low).toFixed(2)} to plus ${high.toFixed(2)}`;
export const INTERVAL_NOTE = `The interval includes zero, so ${QUERIES} queries can’t tell the two apart.`;

/** Indexing again from the text already read, with another splitter. */
export const REBUILD: { seconds: number; source: Source } = {
  seconds: 56,
  source: SOURCES.phase5a,
};

/** total wrong citations, of which passed got through; real items, of which realPassed did. */
export const GATES: Readonly<
  Record<
    "questions" | "topics",
    { total: number; passed: number; real: number; realPassed: number; source: Source }
  >
> = {
  questions: { total: 350, passed: 11, real: 80, realPassed: 78, source: SOURCES.gates },
  topics: { total: 420, passed: 23, real: 127, realPassed: 126, source: SOURCES.gates },
};
export const MAPS_NOTE = "One failed topic rejects a whole map, and no foreign map got through.";

/** Of every 100 pages, by kind; pages and files are what was counted. */
export const CENSUS: {
  picture: number;
  mixed: number;
  text: number;
  blank: number;
  pages: number;
  files: number;
  source: Source;
} = { picture: 27, mixed: 4, text: 64, blank: 5, pages: 4224, files: 81, source: SOURCES.census };
export const CENSUS_NOTE = "Nearly all the picture-only pages come from one scanned course.";

/** How many times as long as Docling the vision-language models took. */
export const TRIAL: { least: number; most: number; source: Source } = {
  least: 13,
  most: 42,
  source: SOURCES.trial,
};
export const TRIAL_NOTE = `Three vision-language models (MinerU, PaddleOCR-VL and Granite-Docling) took ${TRIAL.least} to ${TRIAL.most} times as long as Docling on digital pages, and two of them invented text or got stuck repeating it.`;
