/** A pinned scene: a canvas that stays in place while scrolling plays it. t runs from 0 to 1. */
export type SceneView = {
  c: CanvasRenderingContext2D;
  W: number;
  H: number;
  small: boolean; // W < 700
  t: number;
};

export type Scene = {
  beats: readonly (readonly [start: number, text: string])[]; // in order, the first at 0
  still: number; // the moment shown with reduced motion
  draw: (view: SceneView) => void;
};

/** The last line that has started. */
export function lineAt(beats: Scene["beats"], t: number): string {
  return beats.findLast(([start]) => start <= t)![1];
}
