import type { components } from "#lib/api/schema.js";

export type TopicProgress = components["schemas"]["TopicProgress"];

/** What a topic's mastery says on the map; null while there is nothing to say. */
export function masteryLabel(topic: TopicProgress): string | null {
  const subtopics = topic.subtopics.length;
  if (subtopics > 0) {
    return `${topic.subtopics_mastered ?? 0} of ${subtopics} ${subtopics === 1 ? "subtopic" : "subtopics"} mastered`;
  }
  if (topic.state === "not_started") return null;
  if (topic.state === "mastered") return "mastered";
  return topic.graded >= 10
    ? `${topic.recent_correct} of last 10 correct`
    : `${topic.graded} answered`;
}

/** The test lengths worth offering: a length only when the next shorter one leaves questions out. */
export function lengths(usable: number): number[] {
  const all = [5, 10, 20];
  return all.filter((n, i) => usable > 0 && (i === 0 || usable > all[i - 1]));
}
