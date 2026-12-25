const round = (/** @type {unknown} */ value) =>
  typeof value === "number" ? Math.round(value * 1e4) / 1e4 : value;

/**
 * Runs one scene drawing on a stand-in canvas and sums up everything it asked for.
 *
 * @param {(view: { c: CanvasRenderingContext2D, W: number, H: number, small: boolean, t: number, ink: string, bg: string }) => void} draw
 * @param {number} W
 * @param {number} H
 * @param {number} t
 */
export function traceScene(draw, W, H, t) {
  /** @type {Record<string, [count: number, sum: number]>} */
  const calls = {};
  /** @type {unknown[]} */
  const texts = [];
  /** @type {unknown[][]} */
  const every = [];
  /** @type {Record<string | symbol, unknown>} */
  const state = { globalAlpha: 1 };
  let count = 0;
  const note = (/** @type {string} */ name, /** @type {unknown[]} */ args) => {
    const entry = (calls[name] ??= [0, 0]);
    entry[0]++;
    for (const value of args) if (typeof value === "number") entry[1] += Math.abs(value);
    if (name === "fillText") texts.push(args[0]);
    if (count++ % 200 === 0) every.push([name, ...args.map(round)]);
  };
  const c = new Proxy(state, {
    get: (_, key) =>
      key in state ? state[key] : (/** @type {unknown[]} */ ...args) => note(String(key), args),
    set: (_, key, value) => ((state[key] = value), note(`=${String(key)}`, [value]), true),
  });
  draw({ c: /** @type {any} */ (c), W, H, small: W < 700, t, ink: "#e7eaee", bg: "#0b0d10" });
  for (const entry of Object.values(calls)) entry[1] = Math.round(entry[1] * 1e4) / 1e4;
  return { W, H, t, calls, texts, every };
}
