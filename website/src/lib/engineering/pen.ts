/** The drawing tools both engineering scenes share. pen(view) holds them for one paint. */
import { clamp, ease, mix } from "#lib/maths.ts";
import type { SceneView } from "#lib/scene.ts";

export const TAU = Math.PI * 2;
export const since = (t: number, from: number, length = 0.03) => ease((t - from) / length);
export const during = (t: number, from: number, to: number, length = 0.02) =>
  since(t, from, length) * (1 - since(t, to, length));

export type Point = [x: number, y: number];
export const plus = (p: Point, q: Point): Point => [p[0] + q[0], p[1] + q[1]];

/** A request's shape until the door turns it into a plain message. */
export const [ROUND, SQUARE, TRIANGLE, DIAMOND] = [0, 1, 2, 3];

export function pen({ c, W, H, small }: SceneView) {
  let fade = 1; // dims everything drawn after it is set
  c.lineCap = c.lineJoin = "round";

  const alpha = (a: number) => (c.globalAlpha = clamp(a) * fade);
  function dot(x: number, y: number, r: number, a = 1) {
    if (a < 0.02) return;
    alpha(a);
    c.beginPath();
    c.arc(x, y, r, 0, TAU);
    c.fill();
  }
  function word(
    text: string,
    x: number,
    y: number,
    size = 15,
    a = 1,
    weight = 560,
    align: CanvasTextAlign = "center",
  ) {
    if (a < 0.02) return;
    alpha(a);
    c.textAlign = align;
    c.font = `${weight} ${size}px Geist, system-ui, sans-serif`;
    c.fillText(text, x, y);
  }
  function box([x, y]: Point, w: number, h: number, a = 1, light = 0) {
    if (a < 0.02) return;
    alpha(0.09 * light * a);
    c.fillRect(x - w, y - h, 2 * w, 2 * h);
    const corners: Point[] = [
      [x - w, y - h],
      [x + w, y - h],
      [x + w, y + h],
      [x - w, y + h],
      [x - w, y - h],
    ];
    for (let i = 1; i < 5; i++) {
      const [p, q] = [corners[i - 1], corners[i]];
      const n = Math.round(Math.hypot(q[0] - p[0], q[1] - p[1]) / 6);
      for (let k = 0; k < n; k++) dot(mix(p[0], q[0], k / n), mix(p[1], q[1], k / n), 1.3, a);
    }
  }
  /* A named part, with the technology behind it on the second line. dim fades the box and never the
     words, which stay readable while a part sleeps. */
  function part(
    at: Point,
    w: number,
    h: number,
    name: string,
    tech: string,
    a = 1,
    light = 0.6,
    dim = 1,
  ) {
    box(at, w, h, a * dim, light);
    word(name, at[0], at[1] + (tech ? -3 : 5), small ? 13 : 16, a, 600);
    word(tech, at[0], at[1] + (small ? 13 : 17), small ? 11.5 : 13.5, a * 0.72, 450);
  }
  const along = (p: Point, q: Point, u: number): Point => {
    const e = ease(u);
    return small
      ? [mix(p[0], q[0], e), mix(p[1], q[1], u)]
      : [mix(p[0], q[0], u), mix(p[1], q[1], e)];
  };
  function wire(p: Point, q: Point, a: number, upTo = 1) {
    const n = Math.max(4, Math.hypot(q[0] - p[0], q[1] - p[1]) / 9);
    for (let i = 0; i <= n && i / n <= upTo; i++) dot(...along(p, q, i / n), 1.05, a);
  }
  /* A request, in its sender's shape. */
  function mail([x, y]: Point, shape = ROUND, a = 1, size = 1) {
    if (a < 0.02) return;
    alpha(a);
    const r = 7 * size;
    c.beginPath();
    if (shape === SQUARE) c.rect(x - r * 0.9, y - r * 0.9, 1.8 * r, 1.8 * r);
    else if (shape === TRIANGLE) {
      c.moveTo(x - r, y + r * 0.85);
      c.lineTo(x + r, y + r * 0.85);
      c.lineTo(x, y - r);
    } else if (shape === DIAMOND) {
      c.moveTo(x, y - r * 1.2);
      c.lineTo(x + r * 1.2, y);
      c.lineTo(x, y + r * 1.2);
      c.lineTo(x - r * 1.2, y);
    } else c.arc(x, y, r, 0, TAU);
    c.fill();
  }
  function key([x, y]: Point, a = 1, s = 1) {
    if (a < 0.02) return;
    alpha(a);
    c.lineWidth = 2.6 * s;
    c.beginPath();
    c.arc(x - 7 * s, y, 5.5 * s, 0, TAU);
    c.moveTo(x - 1.5 * s, y);
    c.lineTo(x + 13 * s, y);
    c.moveTo(x + 8 * s, y);
    c.lineTo(x + 8 * s, y + 5 * s);
    c.moveTo(x + 12.5 * s, y);
    c.lineTo(x + 12.5 * s, y + 6 * s);
    c.stroke();
  }
  function burst([x, y]: Point, u: number, reach: number) {
    if (u <= 0 || u >= 1) return;
    for (let i = 0; i < 16; i++) {
      const g = (i / 16) * TAU;
      dot(x + reach * u * Math.cos(g), y + reach * u * Math.sin(g), 2, 1 - u);
    }
  }
  /* Places are given along the flow, then across it. The flow runs down on phones. */
  const place = (flow: number, across: number): Point =>
    small ? [across * W, flow * H] : [flow * W, across * H];

  const fadeTo = (value: number) => (fade = value);
  return { alpha, fadeTo, dot, word, box, part, along, wire, mail, key, burst, place };
}
