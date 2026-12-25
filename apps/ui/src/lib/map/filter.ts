import type { components } from "#lib/api/schema.js";

export type TopicNode = components["schemas"]["TopicNode"];

/** A matching big topic keeps all its subtopics; otherwise only the matching ones stay. */
export function filterTopics(topics: TopicNode[], query: string): TopicNode[] {
  const needle = query.trim().toLowerCase();
  if (!needle) return topics;
  const matches = (t: TopicNode) =>
    t.title.toLowerCase().includes(needle) || t.summary.toLowerCase().includes(needle);
  return topics.flatMap((topic) => {
    if (matches(topic)) return [topic];
    const subtopics = topic.subtopics.filter(matches);
    return subtopics.length > 0 ? [{ ...topic, subtopics }] : [];
  });
}
