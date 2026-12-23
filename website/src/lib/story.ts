import { clamp, ease, mix } from "#lib/maths.ts";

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

/** Where the dots have got to after ms more: they ease towards the scrolled place, never further than reach from it. All in px. */
export function chase(place: number, target: number, ms: number, reach: number): number {
  const next = mix(clamp(place, target - reach, target + reach), target, 1 - Math.exp(-ms / 100));
  return Math.abs(target - next) < 0.5 ? target : next;
}
