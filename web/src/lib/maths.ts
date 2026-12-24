export function clamp(x: number, low = 0, high = 1): number {
  return Math.max(low, Math.min(high, x));
}

/** Clamps to 0..1, then eases in and out. */
export function ease(x: number): number {
  const f = clamp(x);
  return f * f * (3 - 2 * f);
}

export function mix(a: number, b: number, f: number): number {
  return a + (b - a) * f;
}

export function seeded(seed: number): () => number {
  return () => (seed = (seed * 16807) % 2147483647) / 2147483647;
}
