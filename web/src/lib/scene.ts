/** A pinned scene: a canvas that stays in place while scrolling plays it. t runs from 0 to 1. */
export type SceneView = {
  c: CanvasRenderingContext2D;
  W: number;
  H: number;
  small: boolean; // W < 700
  t: number;
  ink: string; // the colour fill and stroke start with
  bg: string;
};

export type Scene = {
  beats: readonly (readonly [start: number, text: string])[]; // in order, the first at 0
  still: number; // the moment shown where the scene isn't pinned
  draw: (view: SceneView) => void;
};

/** The place in the list of the last line that has started. */
export function beatAt(beats: Scene["beats"], t: number): number {
  return beats.findLastIndex(([start]) => start <= t);
}
