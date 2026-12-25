/** Each chunk goes to the thread that is free first, the lowest number on a tie. */
export function assign(
  costs: readonly number[],
  threads: number,
): { thread: number; start: number }[] {
  const freeAt = Array<number>(threads).fill(0);
  return costs.map((cost) => {
    const thread = freeAt.indexOf(Math.min(...freeAt));
    const start = freeAt[thread];
    freeAt[thread] += cost;
    return { thread, start };
  });
}
