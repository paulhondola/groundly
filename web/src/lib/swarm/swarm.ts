/* The renderer: dots on a 2D canvas that morph from one object to another. */
import { clamp, ease, mix, seeded } from "#lib/maths.ts";
import { colour } from "#lib/theme.ts";

import { buildDots, dotAt, TAU, type AgentId, type Dot, type SwarmObject } from "./dots.ts";

export type Frame = { x: number; y: number; w: number; h: number };
export type SwarmOptions = {
  object: SwarmObject;
  agent?: AgentId;
  count?: number;
  frame?: () => Frame;
  still?: boolean;
};
/** Every dot as it was last drawn: x, y, size and light for each in turn, in the window's px. t is the swarm's clock. */
export type Spots = { t: number; dots: ArrayLike<number> };
type Shape = { object: SwarmObject; dots: Dot[] };

const IDLE = 30; // ms between two pictures while nothing happens but the dots' own motion
const PACE = 1.3; // seconds a morph or an arrival takes

export class Swarm {
  private canvas: HTMLCanvasElement;
  private ctx: CanvasRenderingContext2D;
  private count: number;
  private frame: () => Frame;
  private still: boolean;
  private t = 2;
  private p = 1;
  private last = 0;
  private request = 0; // the pending frame, or 0
  private due = false; // whether the next frame draws however soon it comes
  private seen = true;
  private gone = false;
  private held = false;
  private paused: boolean;
  private cache = new Map<SwarmObject, Partial<Record<AgentId, Shape>>>();
  private delay: number[];
  private order: number[];
  private dot: HTMLCanvasElement;
  private from: Shape;
  private to: Shape;
  private spots: Float32Array; // as Spots, but in the canvas's px
  private drawn = false;
  private start?: Float32Array; // where the dots arrive from, as spots, while they do
  private a = 0; // how far the arrival is
  private sizes: ResizeObserver;
  private sight: IntersectionObserver;

  constructor(canvas: HTMLCanvasElement, options: SwarmOptions) {
    const {
      object,
      agent = "orb",
      count = 2600,
      frame = () => ({ x: 0.5, y: 0.5, w: 0.44, h: 0.37 }),
      still = matchMedia("(prefers-reduced-motion: reduce)").matches,
    } = options;
    this.canvas = canvas;
    this.ctx = canvas.getContext("2d")!;
    this.count = count;
    this.frame = frame;
    this.still = still;
    this.paused = still;
    this.delay = Array.from({ length: count }, (_, i) => (i * 0.6180339) % 1);
    this.order = Array.from({ length: count }, (_, i) => i).sort(
      (a, b) => ((a * 0.7548776) % 1) - ((b * 0.7548776) % 1),
    );
    this.spots = new Float32Array(count * 4);
    this.dot = document.createElement("canvas");
    this.dot.width = this.dot.height = 16;
    const d = this.dot.getContext("2d")!;
    d.fillStyle = colour("ink");
    d.arc(8, 8, 7, 0, TAU);
    d.fill();
    this.from = this.to = this.get(object, agent);
    this.sizes = new ResizeObserver(() => this.wake());
    this.sizes.observe(canvas);
    this.sight = new IntersectionObserver((entries) => {
      this.seen = entries[entries.length - 1].isIntersecting;
      if (this.seen) this.wake();
      else this.start = undefined; // or it would play later, over whatever is shown then
    });
    this.sight.observe(canvas);
  }

  show(object: SwarmObject, agent: AgentId = "orb"): void {
    this.held = false;
    this.from = this.p < 0.5 ? this.from : this.to;
    this.to = this.get(object, agent);
    this.p = this.still ? 1 : 0;
    this.wake();
  }

  /** Morphs under someone else's control, such as scrolling. */
  scrub(from: SwarmObject, to: SwarmObject, progress: number, agent: AgentId = "orb"): void {
    this.from = this.get(from, agent);
    this.to = this.get(to, agent);
    this.p = progress;
    this.held = true;
    this.wake();
  }

  /** Where the dots were last drawn, or undefined before the first picture. */
  where(): Spots | undefined {
    if (!this.drawn) return;
    const { left, top } = this.canvas.getBoundingClientRect();
    return { t: this.t, dots: this.spots.map((v, i) => v + [left, top, 0, 0][i % 4]) };
  }

  /** Lets the dots gather into whatever is being drawn, from the given places or from a scatter around it. */
  arrive(spots?: Spots): void {
    if (this.still) return;
    if (spots) {
      const { left, top } = this.canvas.getBoundingClientRect();
      this.start = Float32Array.from(spots.dots, (v, i) => v - [left, top, 0, 0][i % 4]);
      this.t = spots.t;
    } else this.start = this.scatter();
    this.a = 0;
    this.wake();
  }

  pause(on: boolean): void {
    this.paused = on;
    if (on) this.start = undefined;
    this.wake();
  }

  /** Follows the reduced motion setting. While it is on, a change of object happens at once. */
  calm(on: boolean): void {
    this.still = on;
    if (on) this.start = undefined;
    if (on && !this.held) this.p = 1;
    this.wake();
  }

  draw(): void {
    const { canvas, ctx, from, to, p, spots, start } = this,
      W = canvas.clientWidth,
      H = canvas.clientHeight,
      dpr = Math.min(2, devicePixelRatio || 1);
    if (!W) return;
    if (canvas.width !== Math.floor(W * dpr) || canvas.height !== Math.floor(H * dpr)) {
      canvas.width = Math.floor(W * dpr);
      canvas.height = Math.floor(H * dpr);
    }
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, W, H);
    const f = this.frame(),
      size = ({ object }: Shape) => Math.min(H * f.h, (W * f.w) / (object.span || 1)),
      k = size(from) + (size(to) - size(from)) * p,
      base = Math.max(1.25, Math.min(2.5, k / 62)) * Math.sqrt(2600 / this.count) ** 0.5;
    for (let i = 0; i < this.count; i++) {
      const g = ease(p * 1.4 - this.delay[i] * 0.4);
      let q = g < 1 ? this.place(from, i) : this.place(to, i);
      if (g > 0 && g < 1) {
        const b = this.place(to, i),
          w = Math.sin(Math.PI * g) * 0.24,
          h = this.delay[i] * TAU + g * 3;
        q = q.map((v, j) => mix(v, b[j], g));
        q[0] += w * Math.cos(h);
        q[1] += w * Math.sin(h);
      }
      const s = 1 / (1 - 0.2 * q[2]),
        o = i * 4;
      let x = W * f.x + q[0] * k * s,
        y = H * f.y - q[1] * k * s,
        d = base * s * s * q[4],
        light = clamp(q[3], 0.02, 1);
      if (start) {
        const h = ease(this.a * 1.4 - this.delay[i] * 0.4),
          bend = 0.15 * Math.sin(Math.PI * h), // a curved path, and none for a dot already in place
          dx = x - start[o],
          dy = y - start[o + 1];
        x = start[o] + dx * h - dy * bend;
        y = start[o + 1] + dy * h + dx * bend;
        d = mix(start[o + 2], d, h);
        light = mix(start[o + 3], light, h);
      }
      spots[o] = x;
      spots[o + 1] = y;
      spots[o + 2] = d;
      spots[o + 3] = light;
      ctx.globalAlpha = light;
      ctx.drawImage(this.dot, x - d / 2, y - d / 2, d, d);
    }
    ctx.globalAlpha = 1;
    this.drawn = true;
  }

  destroy(): void {
    this.gone = true;
    cancelAnimationFrame(this.request);
    this.sizes.disconnect();
    this.sight.disconnect();
  }

  /** Faint dots spread evenly over a disc a little larger than the shape, so that they stay clear of a story's text. */
  private scatter(): Float32Array {
    const { clientWidth: W, clientHeight: H } = this.canvas,
      f = this.frame(),
      R = 1.25 * Math.min(H * f.h, W * f.w),
      next = seeded(7),
      dots = new Float32Array(this.count * 4);
    for (let o = 0; o < dots.length; o += 4) {
      const r = R * Math.sqrt(next()),
        turn = next() * TAU;
      dots.set([W * f.x + r * Math.cos(turn), H * f.y + r * Math.sin(turn), 1.5, 0.25], o);
    }
    return dots;
  }

  /** An object's dots, built once, in the order that spreads a morph evenly over them. */
  private get(object: SwarmObject, agent: AgentId): Shape {
    const who = object.agent ? agent : "orb";
    let shapes = this.cache.get(object);
    if (!shapes) this.cache.set(object, (shapes = {}));
    let shape = shapes[who];
    if (!shape) {
      const dots = buildDots(object, this.count, who);
      shape = shapes[who] = { object, dots: this.order.map((i) => dots[i]) };
    }
    return shape;
  }

  /** Where dot i is now, turned and tilted: x, y, z, light, size. */
  private place({ object, dots }: Shape, i: number): number[] {
    const q = dotAt(dots[i], this.t),
      y = object.spin ? this.t * 0.12 : 0.2 * Math.sin(this.t * 0.45) + (object.turn || 0),
      P = object.pitch,
      X = q[0] * Math.cos(y) + q[2] * Math.sin(y),
      Z = q[2] * Math.cos(y) - q[0] * Math.sin(y);
    return [
      X,
      q[1] * Math.cos(P) - Z * Math.sin(P),
      q[1] * Math.sin(P) + Z * Math.cos(P),
      q[3],
      q[4],
    ];
  }

  private wake(): void {
    this.due = true;
    this.next();
  }

  private next(): void {
    if (this.request || !this.seen || this.gone) return;
    this.request = requestAnimationFrame((now) => {
      this.request = 0;
      if (this.gone) return;
      // A skipped frame leaves the time alone, so that pausing redraws the picture last shown.
      if (!this.due && now - this.last < IDLE) return this.next();
      this.due = false;
      const dt = Math.min(0.05, (now - this.last) / 1000);
      this.last = now;
      if (!this.paused) this.t += dt;
      const morph = !this.held && this.p < 1;
      if (morph) {
        this.p = Math.min(1, this.p + dt / PACE);
        this.due = true;
      }
      this.draw();
      // After the drawing, so that the first picture is exactly where the dots start.
      if (this.start) {
        this.a += dt / PACE;
        if (this.a >= 1) this.start = undefined;
        this.due = true;
      }
      if (!this.paused || morph) this.next();
    });
  }
}
