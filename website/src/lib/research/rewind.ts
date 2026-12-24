/** The rewind: one page travels through the pipeline, then goes back only as far as the swapped part. */
import { FILES, REBUILD, SPLITTER } from "#lib/research/results.ts";
import { clamp, ease, mix, seeded } from "#lib/maths.ts";
import type { Scene, SceneView } from "#lib/scene.ts";

const DOTS = 640;
const LINES = [0.6, 1, 0.86, 0.95, 0.7, 0.98, 0.8, 0.92, 0.55]; // how long each line of text is
const STAGES = ["Picture", "Text", "Passages", "Index", "Results"];
const KEPT = 2; // the first two stages survive the swap

const random = seeded(7);
const jitter = Array.from({ length: DOTS }, () => [random(), random(), random()]);

type Shape = (i: number) => [number, number];

const onLine = (i: number, row: number, width: number): [number, number] => [
  -0.8 + jitter[i][0] * 1.6 * width,
  -0.86 + row * 0.215 + (jitter[i][1] - 0.5) * 0.045,
];

/** Pulls the lines apart into passages, starting a new one at each cut. */
function split(i: number, cuts: number[], gaps: number[], width?: number): [number, number] {
  const row = i % 9;
  const passage = cuts.filter((cut) => row >= cut).length;
  const [x, y] = onLine(i, row, width ?? LINES[row]);
  return [x, y * 0.8 + gaps[passage]];
}

/* Where dot i sits in each shape, from -1 to 1 both ways. */
const picture: Shape = (i) => [-0.85 + jitter[i][0] * 1.7, -0.92 + jitter[i][1] * 1.84];
const text: Shape = (i) => onLine(i, i % 9, LINES[i % 9]);
const byStructure: Shape = (i) => split(i, [2, 5, 7], [-0.2, -0.07, 0.07, 0.2]);
const fixedSize: Shape = (i) => split(i, [3, 6], [-0.2, 0, 0.2], 0.94);
const index: Shape = (i) => [
  -0.62 + (i % 3) * 0.62 + (jitter[i][0] - 0.5) * 0.38,
  -0.86 + (Math.floor(i / 3) % 8) * 0.245 + (jitter[i][1] - 0.5) * 0.05,
];
const results: Shape = (i) => {
  const row = [0, 0, 0, 0, 1, 1, 1, 2, 2, 3, 3, 4][i % 12];
  const width = [1.7, 1.3, 1.02, 0.76, 0.5][row];
  return [-0.85 + jitter[i][0] * width, -0.8 + row * 0.4 + (jitter[i][1] - 0.5) * 0.17];
};

const before = [picture, text, byStructure, index, results];
const after = [picture, text, fixedSize, index, results];

/** Which stage the page has reached: out to the end, back to the text, and out again. */
function stageAt(t: number): number {
  const steps = (starts: number[], length: number) =>
    starts.reduce((sum, start) => sum + ease((t - start) / length), 0);
  if (t <= 0.49) return steps([0.09, 0.19, 0.29, 0.38], 0.075);
  if (t <= 0.59) return mix(4, 1, ease((t - 0.52) / 0.07));
  return 1 + steps([0.65, 0.72, 0.79], 0.06);
}

function draw({ c, W, H, small, t: scrolled }: SceneView): void {
  const t = Math.min(0.97, scrolled * 0.97);
  const swapping = t > 0.49;
  const swapped = t > 0.59;
  const at = stageAt(t);
  const stages = swapped ? after : before;

  const step = small ? W / 2.15 : W / 5;
  const halfW = Math.min(step * 0.385, H * 0.27);
  const halfH = Math.min(halfW * 1.4, H * 0.3);
  const radius = Math.max(1.05, halfW / 74);
  /* Narrow screens show about two stages and follow the page along. */
  const pan = small ? clamp(at + 0.5 - W / step / 2, 0, 5 - W / step) * step : 0;
  const x = (stage: number) => step * (stage + 0.5) - pan;
  const y = H / 2;

  const dot = (px: number, py: number, r: number, alpha: number) => {
    if (alpha < 0.02 || px < -4 || px > W + 4) return;
    c.globalAlpha = Math.min(1, alpha);
    c.beginPath();
    c.arc(px, py, r, 0, 2 * Math.PI);
    c.fill();
  };
  const word = (
    label: string,
    px: number,
    py: number,
    size: number,
    alpha: number,
    weight: number,
  ) => {
    /* A narrow screen moves past the stages: a word is gone before the canvas's edge can cut it. */
    alpha *= clamp((Math.min(px, W - px) - 44) / 12);
    if (alpha < 0.02) return;
    c.globalAlpha = alpha;
    c.textAlign = "center";
    c.font = `${weight} ${size}px Geist, system-ui, sans-serif`;
    c.fillText(label, px, py);
  };

  STAGES.forEach((name, stage) => {
    const live = Math.abs(at - stage) < 0.5;
    word(name, x(stage), y - halfH - 24, small ? 16 : 18, live ? 1 : 0.6, live ? 600 : 500);

    /* The copy left behind. Copies after the swapped part fade away. */
    let copy = clamp(at - stage);
    if (swapping && !swapped) copy = stage < KEPT ? 1 : 1 - ease((t - 0.51) / 0.06);
    for (let i = 0; i < DOTS; i++) {
      const [px, py] = stages[stage](i);
      dot(x(stage) + px * halfW, y + py * halfH, radius * 0.8, 0.4 * copy);
    }
    if (!swapped) return;
    const size = small ? 15 : 17;
    if (stage < KEPT) word("Kept", x(stage), y + halfH + 36, size, ease((t - 0.59) / 0.04), 600);
    else {
      const alpha = 0.8 * ease((t - 0.64 - (stage - KEPT) * 0.07) / 0.04);
      word("Runs again", x(stage), y + halfH + 36, size, alpha, 500);
    }
  });

  drawSwap();

  /* The page itself, moving from one stage to the next. */
  const from = Math.min(3, Math.floor(at));
  for (let i = 0; i < DOTS; i++) {
    const move = ease((at - from) * 1.5 - jitter[i][2] * 0.5);
    const [ax, ay] = stages[from](i);
    const [bx, by] = stages[from + 1](i);
    const lift = Math.sin(Math.PI * move) * (jitter[i][1] - 0.5) * halfW * 0.9;
    dot(
      mix(x(from) + ax * halfW, x(from + 1) + bx * halfW, move),
      mix(y + ay * halfH, y + by * halfH, move) + lift,
      radius,
      0.96,
    );
  }

  /** The old splitter drops out below while the new one comes in from above. */
  function drawSwap() {
    const shown = ease((t - 0.49) / 0.03) * (1 - ease((t - 0.69) / 0.04));
    const size = small ? 17 : 22;
    const px = (x(1) + x(2)) / 2;
    const move = ease((t - 0.52) / 0.05);
    const drop = Math.min(halfH + 34, H / 2 - size - 24); // keeps the name on the canvas
    const card = (name: string, lines: number[], py: number, alpha: number) => {
      if (alpha < 0.02) return;
      c.globalAlpha = alpha;
      c.lineWidth = 2;
      c.fillStyle = "#0b0d10";
      c.fillRect(px - size, py - size, 2 * size, 2 * size);
      c.fillStyle = "#e7eaee";
      c.strokeRect(px - size, py - size, 2 * size, 2 * size);
      lines.forEach((width, i) =>
        c.fillRect(px - size * 0.55, py + (i - 1) * size * 0.45 - 1, size * width, 2.4),
      );
      word(name, px, py + size + 20, small ? 14 : 15, alpha, 600);
    };
    if (shown <= 0.02) return;
    const leaving = shown * (1 - ease((t - 0.555) / 0.03));
    card("By structure", [1.1, 0.7, 0.9], y + mix(0, drop, move), leaving);
    card("Fixed size", [1.1, 1.1, 1.1], y + mix(-halfH - 34, 0, move), shown);
  }
}

/* Starts are in the same units as t inside draw. */
const beats = (
  [
    [0, "A lecture page starts as a picture."],
    [0.08, "An OCR engine reads it and turns it into text."],
    [0.18, "The text is split into passages."],
    [0.28, "Every passage goes into the index."],
    [0.37, "A question comes in, and the best passages rise to the top."],
    [0.49, "Now swap one part: split the text into equal sizes instead."],
    [0.59, "The reading is kept, so the page only goes back this far."],
    [0.68, "Splitting, indexing and searching run again. Nothing else does."],
    [
      0.86,
      `For ${FILES} files, that takes ${REBUILD.seconds} seconds instead of ${SPLITTER.seconds[1]}.`,
    ],
  ] as const
).map(([start, line]) => [start / 0.97, line] as const);

export const rewind: Scene = { beats, still: 0.98, draw };
