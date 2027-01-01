import type { components } from "#lib/api/schema.js";

export type AgentCall = components["schemas"]["AgentCall"];

const many = (n: number, noun: string) => `${n} ${noun}${n === 1 ? "" : "s"}`;
/** ` · words` for a count Core kept, and nothing for one it didn't. */
const also = (n: number | null, words: (n: number) => string) =>
  n === null ? "" : ` · ${words(n)}`;

interface Sentence {
  done: (call: AgentCall, course: string) => string;
  failed: string;
}

const TOOLS = new Map<string, Sentence>([
  [
    "search",
    {
      done: (c, course) => `Searched ${course}${also(c.count, (n) => many(n, "passage"))}`,
      failed: "Search failed",
    },
  ],
  ["list_subjects", { done: () => "Listed the courses", failed: "Listing the courses failed" }],
  [
    "outline",
    {
      done: (_, course) => `Read the outline of ${course}`,
      failed: "Reading an outline failed",
    },
  ],
  [
    "get_page",
    { done: (_, course) => `Read a page of ${course}`, failed: "Reading a page failed" },
  ],
  [
    "submit_tree",
    {
      // No topic stored is a map the gate refused.
      done: (c, course) =>
        `Sent a topic map for ${course}` +
        (c.count === 0
          ? ` · refused${c.rejected === null ? "" : `, ${many(c.rejected, "fault")}`}`
          : also(c.count, (n) => `${many(n, "topic")} stored`)),
      failed: "Sending a topic map failed",
    },
  ],
  ["topic", { done: (_, course) => `Read a topic of ${course}`, failed: "Reading a topic failed" }],
  [
    "submit_questions",
    {
      done: (c, course) => {
        const counts = [
          c.count === null ? "" : `${c.count} stored`,
          c.rejected === null ? "" : `${c.rejected} rejected`,
        ].filter(Boolean);
        return [`Wrote questions in ${course}`, counts.join(", ")].filter(Boolean).join(" · ");
      },
      failed: "Writing questions failed",
    },
  ],
  [
    "remove_questions",
    {
      done: (c, course) =>
        `Removed ${c.count === null ? "questions" : many(c.count, "question")} from ${course}`,
      failed: "Removing questions failed",
    },
  ],
  [
    "progress",
    {
      done: (_, course) => `Checked the progress in ${course}`,
      failed: "Checking the progress failed",
    },
  ],
  [
    "answers_to_review",
    {
      done: (c, course) =>
        `Read answers to grade in ${course}${also(c.count, (n) => many(n, "answer"))}`,
      failed: "Reading answers to grade failed",
    },
  ],
  [
    "review_answers",
    {
      done: (c, course) => `Graded answers in ${course}${also(c.count, (n) => `${n} graded`)}`,
      failed: "Grading answers failed",
    },
  ],
]);
const UNKNOWN: Sentence = { done: () => "Used a tool", failed: "Using a tool failed" };

/** Keyed by the name of the error's type, which is all Core keeps of it. */
const ERRORS = new Map([
  ["SubjectNotFound", "subject not found"],
  ["InvalidSubjectName", "not a valid course name"],
  ["InvalidCitation", "not an address of Groundly"],
  ["UnknownMaterial", "no such file"],
  ["UnknownPath", "no such file or folder"],
  ["NotSearchable", "that file can't be searched now"],
  ["IndexNotBuilt", "the course isn't indexed yet"],
  ["IndexChanged", "the course's index changed meanwhile"],
  ["IndexRefused", "the search service couldn't open the index"],
  ["SourcesFileInvalid", "the course's list of folders is damaged"],
  ["StoreTooNew", "the course needs a newer Groundly"],
  ["ProgressUnreadable", "the progress can't be read"],
  ["InvalidTest", "not a valid test"],
  ["ValidationError", "wrong arguments"],
  ["MalformedId", "wrong arguments"],
  ["OutdatedId", "the ID is from an earlier version of the course"],
  ["CancelledError", "cancelled"],
  ["RagUnavailable", "the search service isn't available"],
  ["RagStartFailed", "the search service didn't start"],
  ["RagCrashed", "the search service stopped"],
  ["RagFailed", "the search service failed"],
  ["RagTimedOut", "the search service took too long"],
  ["MapChanged", "the map changed meanwhile"],
  ["TopicChanged", "the topic changed meanwhile"],
  ["MaterialChanged", "a file changed meanwhile"],
  ["PassageMismatch", "the index returned a different text"],
  ["UnknownTopic", "no such topic"],
  ["UnknownQuestions", "no such question"],
  ["ReviewRefused", "the review was refused"],
  ["NotFoundError", "no such tool"],
]);

/** The page's sentence for a call. */
export function callWords(call: AgentCall): string {
  const tool = TOOLS.get(call.tool ?? "") ?? UNKNOWN;
  if (call.error !== null) {
    return `${tool.failed} · ${ERRORS.get(call.error) ?? "unexpected error"}`;
  }
  return tool.done(call, call.subject ?? "a course");
}

/** Rounded before the unit is chosen, so never "60.0 s" or "1000 ms". */
export function duration(ms: number): string {
  if (Math.round(ms) < 1000) return `${Math.round(ms)} ms`;
  const tenths = Math.round(ms / 100);
  if (tenths < 600) return `${(tenths / 10).toFixed(1)} s`;
  const seconds = Math.round(ms / 1000);
  if (seconds < 3600) return `${Math.floor(seconds / 60)} min ${seconds % 60} s`;
  const minutes = Math.round(ms / 60_000);
  return `${Math.floor(minutes / 60)} h ${minutes % 60} min`;
}

/** A moment in this computer's time zone, which names its day unless it is today's. */
export function when(iso: string, now: Date = new Date()): string {
  const at = new Date(iso);
  const day = (d: Date) => Date.UTC(d.getFullYear(), d.getMonth(), d.getDate()) / 86_400_000;
  const time = at.toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" });
  const days = day(now) - day(at);
  if (days === 0) return time;
  if (days === 1) return `yesterday, ${time}`;
  // en-GB would write September as "Sept".
  return `${at.getDate()} ${at.toLocaleDateString("en-US", { month: "short" })}, ${time}`;
}

/** How long before `now` (milliseconds since 1970) a moment was; one ahead of it is just now. */
export function ago(iso: string, now: number): string {
  const minutes = Math.floor((now - Date.parse(iso)) / 60_000);
  if (minutes < 1) return "just now";
  if (minutes < 60) return `${minutes} minute${minutes === 1 ? "" : "s"} ago`;
  return when(iso, new Date(now));
}
