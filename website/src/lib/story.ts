import { clamp, ease } from "#lib/maths.ts";

/** Which two objects a story is between, and how far the morph is. top and height are the story's, in px. */
export function storyAt(
  top: number,
  height: number,
  objects: number,
  steps: number,
  still = false,
): { index: number; progress: number } {
  // With one more object than steps, the first morph plays while the story scrolls into view.
  const at = clamp(objects - steps - top / (height / steps), 0, objects - 1),
    index = Math.min(objects - 2, Math.floor(at)),
    f = at - index;
  return { index, progress: still ? +(f > 0.5) : ease((f - 0.16) / 0.62) };
}
