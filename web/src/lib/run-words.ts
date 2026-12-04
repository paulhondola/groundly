import type { RunSnapshot, TreeResponse } from "./api/client";
import { queryClient, queryKeys } from "./api/queries";
import { findTopicById } from "./views/tree-filter";

export const KIND_WORDS = {
  write: "Writing questions",
  grade: "Grading written answers",
  map: "Creating a topic map",
} as const;

/** A write names its topic when this page has the tree cached; otherwise its subject alone. */
export function scopeOf(item: RunSnapshot): string {
  if (item.kind !== "write") return item.subject;
  const tree = queryClient.getQueryData<TreeResponse>(queryKeys.tree(item.subject))?.tree;
  const topic = tree ? findTopicById(tree, item.topic_id) : null;
  return item.subject + " · " + (topic ? topic.title : "topic " + item.topic_id);
}
