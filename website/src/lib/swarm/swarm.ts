/* The renderer: dots on a 2D canvas that morph from one object to another. */
import { clamp, ease, mix } from "#lib/maths.ts";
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
type Shape = { object: SwarmObject; dots: Dot[] };

const IDLE = 30; // ms between two pictures while nothing happens but the dots' own motion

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

  pause(on: boolean): void {
    this.paused = on;
    this.wake();
  }

  /** Follows the reduced motion setting. While it is on, a change of object happens at once. */
  calm(on: boolean): void {
    this.still = on;
    if (on && !this.held) this.p = 1;
    this.wake();
  }

  draw(): void {
    const { canvas, ctx, from, to, p } = this,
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
        d = base * s * s * q[4];
      ctx.globalAlpha = clamp(q[3], 0.02, 1);
      ctx.drawImage(this.dot, W * f.x + q[0] * k * s - d / 2, H * f.y - q[1] * k * s - d / 2, d, d);
    }
    ctx.globalAlpha = 1;
  }

  destroy(): void {
    this.gone = true;
    cancelAnimationFrame(this.request);
    this.sizes.disconnect();
    this.sight.disconnect();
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
        this.p = Math.min(1, this.p + dt / 1.3);
        this.due = true;
      }
      this.draw();
      if (!this.paused || morph) this.next();
    });
  }
}
